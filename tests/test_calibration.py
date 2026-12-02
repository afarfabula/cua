import json
import os
import unittest
from collections import Counter
from unittest.mock import patch

from calibration import mismatch_counts, profiles, variants
from harness import ANCHORS, build_tools, instance
from grade import score
from solution.planner import fit


class CalibrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.env = patch.dict(os.environ, build_tools())
        cls.env.start()
        cls.addClassCleanup(cls.env.stop)
        cls.week = instance()
        cls.anchors = json.loads(ANCHORS.read_text(encoding="utf-8"))

    def test_all_twelve_policy_scores(self):
        results, timing, plans = profiles(self.week["history"])
        bounds = {
            "oracle": (1, 1), "near_optimal": (0.75, 0.88), "miss_surge_rule": (0, 0.18),
            "miss_thermal_pair": (0, 0.18), "miss_gross_kitting": (0, 0.08), "miss_8081_eco": (0, 0.20),
            "miss_8083_finance": (0, 0.20), "miss_both_notices": (0, 0.12), "zero_substitution": (0, 0.20),
            "all_max_substitution": (0, 0.10), "even_split_windows": (0, 0.22), "nop": (0, 0),
        }
        self.assertEqual(set(results), set(bounds))
        self.assertEqual(self.anchors["C_opt"], results["oracle"]["total_cents"])
        self.assertEqual(self.anchors["C_naive"], results["zero_substitution"]["total_cents"])
        self.assertLess(timing["engine_wall_seconds"], 0.5)
        self.assertLess(timing["solve_seconds"], 3.0)
        self.assertTrue(all(plans["oracle"]))
        for name, (low, high) in bounds.items():
            with self.subTest(profile=name):
                value = score(results[name]["total_cents"], self.anchors, name != "nop")
                self.assertLessEqual(low, value)
                self.assertLessEqual(value, high)
        oracle = sum((Counter(w) for w in plans["oracle"]), Counter())
        even = sum((Counter(w) for w in plans["even_split_windows"]), Counter())
        self.assertEqual(oracle, even)

    def test_archive_identifies_rules_and_rejects_perturbations(self):
        history = self.week["history"]
        self.assertEqual([w["week"] for w in history], [f"WK-{i}" for i in range(5, 0, -1)])
        self.assertEqual(fit(history), self.week["rules"])
        opening = {q["quote_id"]: q for q in self.week["quotes"]}
        for week in history:
            self.assertTrue(all(a != b for a, b in zip(self.week["targets"], week["targets"], strict=True)))
            for quote in week["opening_quotes"]:
                now = opening[quote["quote_id"]]
                self.assertNotEqual(now["unit_price_cny"], quote["unit_price_cny"])
                self.assertNotEqual(now["window_cap"], quote["window_cap"])
        self.assertEqual(len({tuple(w["targets"]) for w in history}), 5)
        for name, rules, market_min, lots_min in variants():
            with self.subTest(model=name):
                observed = mismatch_counts(history, rules)
                if name == "true":
                    self.assertEqual(list(observed.values()), [(0, 0)] * 5)
                else:
                    market, lots = map(sum, zip(*observed.values()))
                    self.assertGreaterEqual(market, market_min)
                    self.assertGreaterEqual(lots, lots_min)
