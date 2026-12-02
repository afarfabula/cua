import json
import os
import unittest
from collections import Counter
from unittest.mock import patch

from calibration import market_values, mismatch_counts, profiles, replay, semi_naive_baseline, variants
from environment.seed.instance import BASE_BOM, CURVES, FINANCE, QUOTES, RULES, TARGETS, effective
from grade import score
from harness import ANCHORS, build_tools, instance
from solution.planner import exact_plan


class CalibrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.env = patch.dict(os.environ, build_tools())
        cls.env.start()
        cls.addClassCleanup(cls.env.stop)
        cls.week = instance()
        cls.anchors = json.loads(ANCHORS.read_text(encoding="utf-8"))

    def test_all_fourteen_policy_scores(self):
        results, timing, plans = profiles()
        bounds = {
            # Linear curve (EXP=1.0) keeps Opus-style 2-pilot 25%/50% safely around 0.66
            # while holding Qwen-style 3-pilot surged plans around 0.11 (all traps 0.00).
            "oracle": (1, 1), "near_optimal": (0.62, 0.72), "qwen_r8_style": (0, 0.15),
            "no_pilot_blind": (0, 0.10), "over_pilot_suboptimal": (0, 0.18),
            "miss_surge_rule": (0, 0.15), "miss_gross_kitting": (0, 0.08),
            "miss_8081_eco": (0, 0.15), "miss_8083_finance": (0, 0.15),
            "miss_both_notices": (0, 0.10), "zero_substitution": (0, 0.15),
            "all_max_substitution": (0, 0.08), "even_split_windows": (0, 0.18), "nop": (0, 0),
        }
        self.assertEqual(set(results), set(bounds))
        self.assertEqual(self.anchors["C_opt"], results["oracle"]["total_cents"])
        baseline = semi_naive_baseline()
        self.assertEqual(baseline["stoppage_cents"], 0)
        self.assertEqual(self.anchors["C_naive"], baseline["total_cents"])
        self.assertIn(self.anchors["C_naive"] - self.anchors["C_opt"], range(130_000, 160_001))
        self.assertLess(timing["solve_seconds"], 0.5)
        pilot_fee = self.week["finance"]["pilot_fee_cents"]
        pilot_counts = {"near_optimal": 2, "no_pilot_blind": 0, "qwen_r8_style": 3,
                        "over_pilot_suboptimal": 3, "nop": 0}
        for name, (low, high) in bounds.items():
            with self.subTest(profile=name):
                value = score(results[name]["total_cents"], self.anchors, name != "nop")
                self.assertLessEqual(low, value)
                self.assertLessEqual(value, high)
                self.assertEqual(results[name]["pilot_cents"], pilot_fee * pilot_counts.get(name, 1))
                self.assertEqual(len(plans[name]), 4)
        opening = {q["quote_id"]: q for q in self.week["quotes"]}
        for name in ("near_optimal", "qwen_r8_style"):
            self.assertEqual(results[name]["stoppage_cents"], 0)
            quiet_purchase = sum(qty * market_values(opening[q], w, False, RULES)[0]
                                 for w, orders in enumerate(plans[name]) for q, qty in orders.items())
            if name == "near_optimal":
                self.assertEqual(quiet_purchase, results[name]["purchase_cents"])
                self.assertEqual(results[name]["freight_cents"], 0)
            else:
                self.assertGreater(results[name]["purchase_cents"], quiet_purchase)
                for q in ("Q-C2-PRI", "Q-C4-PRI", "Q-C5-PRI"):
                    self.assertEqual(plans[name][0][q], opening[q]["window_cap"])
        oracle = sum((Counter(w) for w in plans["oracle"]), Counter())
        even = sum((Counter(w) for w in plans["even_split_windows"]), Counter())
        self.assertEqual(oracle, even)

    def test_beta_can_split_across_three_quiet_windows(self):
        bom, curves = effective(BASE_BOM, CURVES)
        plan, _, _ = exact_plan(QUOTES, TARGETS, bom, curves, FINANCE, RULES, mix=(35, 55, 35, 65, 62))
        beta = ("Q-C2-PRI", "Q-C4-PRI", "Q-C5-PRI")
        totals = Counter({q: sum(w.get(q, 0) for w in plan) for q in beta})
        self.assertGreater(sum(totals.values()), sum(q["window_cap"] for q in QUOTES if q["quote_id"] in beta))
        split = [(11, 6, 9), (11, 6, 9), (10, 7, 9), (0, 0, 0)]
        for window, amounts in zip(plan, split, strict=True):
            self.assertLessEqual(sum(amounts), RULES["T_win"])
            for q, qty in zip(beta, amounts, strict=True):
                window.pop(q, None)
                if qty:
                    window[q] = qty
        self.assertEqual(totals, Counter({q: sum(w.get(q, 0) for w in plan) for q in beta}))
        settled = replay(QUOTES, plan, bom, curves, 1)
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

    def test_reference_market_fit_matches_the_archive(self):
        from solution.planner import fit_market

        history = self.week["history"]
        fitted = fit_market(history)
        expected = {key: value for key, value in self.week["rules"].items() if key not in ("pwr", "net", "crit")}
        self.assertEqual(fitted, expected)
        self.assertEqual(sum(mismatch_counts(history, fitted).values()), 0)
