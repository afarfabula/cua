import json
import os
import unittest
from collections import Counter
from unittest.mock import patch

from calibration import (
    eligible_quotes, market_values, mismatch_counts, profiles, replay, requirements, semi_naive_baseline, variants,
)
from environment.seed.instance import BASE_BOM, CURVES, FINANCE, QUOTES, RULES, SUPPLIERS, TARGETS, effective
from environment.services.engine import pilot
from grade import score_cost_profile
from harness import ANCHORS, build_tools, instance
from solution.planner import exact_plan, fit_market, infer_thermal, observed_volumes, yields


class CalibrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.env = patch.dict(os.environ, build_tools())
        cls.env.start()
        cls.addClassCleanup(cls.env.stop)
        cls.week = instance()
        cls.anchors = json.loads(ANCHORS.read_text(encoding="utf-8"))

    def test_all_sixteen_policy_scores(self):
        results, timing, plans = profiles()
        bounds = {
            "oracle": (1.0, 1.0), "opus_r8_style": (0.85, 1.0), "opus_r10_style": (0.85, 0.85),
            "qwen_r8_style": (0.12, 0.15), "qwen_r10_style": (0.12, 0.15),
            "no_pilot_blind": (0.12, 0.15), "over_pilot_suboptimal": (0.12, 0.15),
            "miss_surge_rule": (0.12, 0.15), "miss_gross_kitting": (0.12, 0.15),
            "miss_8081_eco": (0.12, 0.15), "miss_8083_finance": (0.12, 0.15),
            "miss_both_notices": (0.12, 0.15), "zero_substitution": (0.12, 0.15),
            "all_max_substitution": (0.12, 0.15), "even_split_windows": (0.12, 0.15), "nop": (0.0, 0.0),
        }
        self.assertEqual(set(results), set(bounds))
        self.assertEqual(self.anchors["C_opt"], results["oracle"]["total_cents"])
        baseline = semi_naive_baseline()
        self.assertEqual(baseline["stoppage_cents"], 0)
        self.assertEqual(self.anchors["C_naive"], baseline["total_cents"])
        self.assertGreater(self.anchors["C_naive"], self.anchors["C_opt"])
        self.assertEqual(self.anchors["FLOOR"], 0)
        self.assertLessEqual(1.0, self.anchors["EXP"])
        self.assertLessEqual(self.anchors["EXP"], 1.5)
        self.assertLess(timing["solve_seconds"], 2.0)
        pilot_fee = self.week["finance"]["pilot_fee_cents"]
        pilot_counts = {"opus_r8_style": 2, "opus_r10_style": 3, "qwen_r8_style": 3, "qwen_r10_style": 3,
                        "miss_surge_rule": 2, "no_pilot_blind": 0, "over_pilot_suboptimal": 3, "nop": 0}
        for name, (low, high) in bounds.items():
            with self.subTest(profile=name):
                completed = name != "nop"
                value = score_cost_profile(
                    results[name]["total_cents"], stoppage_cents=results[name]["stoppage_cents"],
                    completed=completed, c1_ok=completed, c2_ok=completed, c4_ok=completed,
                    c5_ok=completed, c6_ok=completed,
                )
                self.assertLessEqual(low, value)
                self.assertLessEqual(value, high)
                self.assertEqual(results[name]["pilot_cents"], pilot_fee * pilot_counts.get(name, 1))
                self.assertEqual(len(plans[name]), 4)
        opening = {q["quote_id"]: q for q in self.week["quotes"]}
        recipes = {name: sum((Counter(w) for w in orders), Counter()) for name, orders in plans.items()}
        for name, ratios in {"opus_r8_style": (0, 50, 0, 50, 50), "opus_r10_style": (0, 50, 0, 50, 50),
                             "qwen_r8_style": (50, 50, 50, 22, 0), "qwen_r10_style": (0, 0, 0, 0, 50)}.items():
            with self.subTest(recipe=name):
                cost = results[name]
                self.assertEqual(cost["stoppage_cents"], 0)
                gross = [line["gross"] for line in cost["lines"]]
                for c, (total, ratio) in enumerate(zip(requirements(self.week["bom"], gross)[1:], ratios, strict=True), 1):
                    self.assertEqual(recipes[name][f"Q-C{c}-ALT"], round(total * ratio / 100))
                volumes = [observed_volumes([{**opening[q], "qty": qty} for q, qty in orders.items()])
                           for orders in plans[name]]
                quiet_purchase = sum(qty * market_values(opening[q], w, False, RULES)[0]
                                     for w, orders in enumerate(plans[name]) for q, qty in orders.items())
                if name.startswith("opus"):
                    self.assertTrue(all(qty <= RULES["T_win"] for window in volumes for qty in window))
                    self.assertTrue(all(window[0] == 0 for window in volumes[2:]))
                    self.assertEqual(quiet_purchase, cost["purchase_cents"])
                    self.assertEqual(cost["freight_cents"], 0)
                else:
                    self.assertGreater(max(volumes[0]), RULES["T_win"])
                    self.assertGreater(cost["purchase_cents"], quiet_purchase)
                    for q, total in recipes[name].items():
                        self.assertEqual(plans[name][0][q], min(total, opening[q]["window_cap"]))
        self.assertEqual(recipes["opus_r8_style"], recipes["miss_surge_rule"])
        self.assertGreater(results["miss_surge_rule"]["freight_cents"], 0)
        self.assertEqual(recipes["oracle"], recipes["even_split_windows"])

    def test_cost_tiers_are_inclusive_and_additive(self):
        for limit, at_limit, above_limit in (
            (900000, 0.40, 0.15), (865000, 0.65, 0.40), (840000, 0.85, 0.65), (805000, 1.0, 0.85),
        ):
            with self.subTest(limit=limit):
                self.assertEqual(score_cost_profile(limit), at_limit)
                self.assertEqual(score_cost_profile(limit + 1), above_limit)
        self.assertEqual(score_cost_profile(805000, stoppage_cents=1), 0.97)

    def test_w1_cap_pack_incurs_freight_even_with_adaptive_followup(self):
        bom, curves = effective(BASE_BOM, CURVES)
        quotes = [q for q in eligible_quotes() if q["quote_id"] not in {"Q-C1-ALT", "Q-C3-ALT"}]
        w1 = {q["quote_id"]: q["window_cap"] for q in quotes}
        self.assertEqual(sum(w1[q["quote_id"]] for q in quotes if q["supplier_id"] == "SUP-ALPHA"), 68)
        w2 = {"Q-C1-PRI": 8, "Q-C2-PRI": 9, "Q-C2-ALT": 5, "Q-C3-PRI": 8, "Q-C5-PRI": 9, "Q-C5-ALT": 9}
        # Delay Beta's remaining C4 order to W3 to avoid its W2 freight.
        plan = [w1, w2, {"Q-C4-PRI": 3}, {}]
        settled = replay(quotes, plan, bom, curves, 0)
        self.assertEqual(settled["stoppage_cents"], 0)
        self.assertEqual(settled["freight_cents"], 2 * FINANCE["charter_cents"] + 16 * FINANCE["freight_unit_cents"])
        with patch.dict(RULES, slip_days=2):
            self.assertEqual(replay(quotes, plan, bom, curves, 0)["freight_cents"], 0)

    def test_beta_can_split_across_two_or_three_quiet_windows(self):
        bom, curves = effective(BASE_BOM, CURVES)
        plan, _, _ = exact_plan(QUOTES, TARGETS, bom, curves, FINANCE, RULES,
                                mix=(35, 55, 35, 65, 62), allow_surge=False)
        beta = ("Q-C2-PRI", "Q-C4-PRI", "Q-C5-PRI")
        totals = Counter({q: sum(w.get(q, 0) for w in plan) for q in beta})
        self.assertGreater(sum(totals.values()), sum(q["window_cap"] for q in QUOTES if q["quote_id"] in beta))
        for count in (2, 3):
            with self.subTest(windows=count):
                split = [{q: n for q, n in window.items() if q not in beta} for window in plan]
                for w in range(count):
                    amounts = {q: qty // count + int(w < qty % count) for q, qty in totals.items()}
                    self.assertLessEqual(sum(amounts.values()), RULES["T_win"])
                    split[w].update(amounts)
                settled = replay(QUOTES, split, bom, curves, 1)
                self.assertEqual((settled["stoppage_cents"], settled["freight_cents"]), (0, 0))

    def test_archive_rejects_market_rule_perturbations(self):
        history = self.week["history"]
        self.assertEqual([w["week"] for w in history], ["WK-3", "WK-2", "WK-1"])
        opening = {q["quote_id"]: q for q in self.week["quotes"]}
        for week in history:
            self.assertTrue(all(a != b for a, b in zip(self.week["targets"], week["targets"], strict=True)))
            self.assertEqual([entry["window"] for entry in week["windows"]], [1, 2, 3])
            for quote in week["opening_quotes"]:
                now = opening[quote["quote_id"]]
                self.assertNotEqual(now["unit_price_cny"], quote["unit_price_cny"])
                self.assertNotEqual(now["window_cap"], quote["window_cap"])
        self.assertEqual(len({tuple(w["targets"]) for w in history}), 3)
        for name, rules in variants():
            for week, mismatches in mismatch_counts(history, rules).items():
                with self.subTest(model=name, week=week):
                    if name == "true":
                        self.assertEqual(mismatches, 0)
                    else:
                        self.assertGreaterEqual(mismatches, 4)

    def test_archive_rejects_rank_and_share_surge_rules(self):
        mismatches = Counter()
        for week in self.week["history"]:
            opening_caps = {q["quote_id"]: q["window_cap"] for q in week["opening_quotes"]}
            for transition in week["windows"]:
                volumes = dict(zip(SUPPLIERS, observed_volumes(transition["orders"]), strict=True))
                ranked = sorted(volumes, key=volumes.__getitem__, reverse=True)
                total = sum(volumes.values())
                surged = {q["supplier_id"] for q in transition["next_quotes"]
                          if q["window_cap"] < opening_caps[q["quote_id"]]}
                predictions = {
                    "true": {supplier for supplier, qty in volumes.items() if qty > RULES["T_win"]},
                    "top_1": set(ranked[:1]),
                    "top_2": set(ranked[:2]),
                }
                for percentage in (25, 30, 40, 50):
                    predictions[f"share > {percentage}%"] = {
                        supplier for supplier, qty in volumes.items() if 100 * qty > percentage * total
                    }
                for name, predicted in predictions.items():
                    mismatches[name] += len(surged ^ predicted)

        self.assertEqual(mismatches.pop("true"), 0)
        for name, count in mismatches.items():
            with self.subTest(model=name):
                self.assertGreaterEqual(count, 4)

    def test_reference_market_fit_matches_the_archive(self):
        history = self.week["history"]
        fitted = fit_market(history)
        expected = {key: value for key, value in self.week["rules"].items() if key not in ("pwr", "net", "crit")}
        self.assertEqual(fitted, expected)
        self.assertEqual(sum(mismatch_counts(history, fitted).values()), 0)

    def test_one_pilot_plan_and_lower_ratio_readings(self):
        bom, curves = effective(BASE_BOM, CURVES)
        full = dict.fromkeys((f"C{c}" for c in range(1, 6)), 50)
        inferred = infer_thermal({"ratios": full, **pilot(full, bom, curves, RULES)}, bom, curves)
        modeled = fit_market(self.week["history"]) | inferred
        orders, counts, cost = exact_plan(QUOTES, TARGETS, bom, curves, FINANCE, modeled)
        self.assertEqual(cost, self.anchors["C_opt"])
        self.assertEqual(replay(QUOTES, orders, bom, curves, 1)["total_cents"], cost)
        self.assertEqual((counts[1][1], counts[3][1]), (0, 0))
        for ratio in (25, 1, 0):
            ratios = {**full, "C1": ratio, "C3": ratio}
            measured = pilot(ratios, bom, curves, RULES)["measured_line_yields"]
            counts = [(100 - ratios.get(f"C{c}", 0), ratios.get(f"C{c}", 0)) for c in range(6)]
            predicted = yields(counts, bom, curves, modeled)
            with self.subTest(ratio=ratio):
                for line, value in enumerate(predicted, 1):
                    self.assertAlmostEqual(measured[f"SMT-{line}"], value, places=11)
