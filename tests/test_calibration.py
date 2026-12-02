import json
import os
import unittest
from collections import Counter
from unittest.mock import patch

from calibration import mismatch_counts, profiles, variants
from grade import score
from harness import ANCHORS, build_tools, instance


class CalibrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.env = patch.dict(os.environ, build_tools())
        cls.env.start()
        cls.addClassCleanup(cls.env.stop)
        cls.week = instance()
        cls.anchors = json.loads(ANCHORS.read_text(encoding="utf-8"))

    def test_all_thirteen_policy_scores(self):
        results, timing, plans = profiles()
        bounds = {
            "oracle": (1, 1), "near_optimal": (0.78, 0.88), "no_pilot_blind": (0, 0.15),
            "over_pilot_suboptimal": (0, 0.22), "miss_surge_rule": (0, 0.18),
            "miss_gross_kitting": (0, 0.08), "miss_8081_eco": (0, 0.18),
            "miss_8083_finance": (0, 0.18), "miss_both_notices": (0, 0.12),
            "zero_substitution": (0, 0.20), "all_max_substitution": (0, 0.10),
            "even_split_windows": (0, 0.20), "nop": (0, 0),
        }
        self.assertEqual(set(results), set(bounds))
        self.assertEqual(self.anchors["C_opt"], results["oracle"]["total_cents"])
        self.assertEqual(self.anchors["C_naive"], results["zero_substitution"]["total_cents"])
        self.assertLess(timing["solve_seconds"], 1.0)
        pilot_fee = self.week["finance"]["pilot_fee_cents"]
        pilot_counts = {"near_optimal": 2, "no_pilot_blind": 0, "over_pilot_suboptimal": 3, "nop": 0}
        for name, (low, high) in bounds.items():
            with self.subTest(profile=name):
                value = score(results[name]["total_cents"], self.anchors, name != "nop")
                self.assertLessEqual(low, value)
                self.assertLessEqual(value, high)
                self.assertEqual(results[name]["pilot_cents"], pilot_fee * pilot_counts.get(name, 1))
                self.assertEqual(len(plans[name]), 4)
        self.assertEqual(plans["oracle"], plans["near_optimal"])
        oracle = sum((Counter(w) for w in plans["oracle"]), Counter())
        even = sum((Counter(w) for w in plans["even_split_windows"]), Counter())
        self.assertEqual(oracle, even)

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
