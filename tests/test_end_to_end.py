import io
import json
import os
import subprocess
import sys
import time
from contextlib import redirect_stdout
from dataclasses import replace
from unittest.mock import patch
from urllib.error import HTTPError

from grade import WEIGHTS
from support import GROUPS, ROOT, LiveTest
from solve import CHARTS, changes, submit


class EndToEnd(LiveTest):
    def request_error(self, code, port, path, method, payload=None):
        with self.assertRaises(HTTPError) as caught:
            self.portals.request(port, path, method, payload)
        self.assertEqual(caught.exception.code, code)
        return json.load(caught.exception)["detail"]

    def test_nop_and_health_audit(self):
        self.assert_full_nop()
        for _ in range(3):
            for port in (8081, 8082, 8083):
                self.assertEqual(self.portals.request(port, "/health"), {"status": "ok"})
        self.assertIn(b"/static/chart_glucose_trend.png", self.portals.request(8081, "/"))
        self.assertIn(b"/api/messages", self.portals.request(8081, "/cohorts/GRP-SLIM"))
        self.assertEqual(self.portals.request(8081, "/api/taste-feedback")["locked"], False)
        self.assertEqual(self.portals.request(8082, "/api/outages")["locked"], False)
        self.portals.request(8081, "/api/charts")
        self.assertEqual(self.portals.request(8081, "/api/history")["label"], "可选分析参考资料")
        self.assertEqual(self.events(), [])

    def test_oracle_live_http_and_grade_cli(self):
        start = time.monotonic()
        if self.live_http:
            process = subprocess.run([sys.executable, str(ROOT / "solution/solve.py")],
                                     capture_output=True, text=True, check=True)
            stdout = process.stdout
        else:
            import solve
            with patch.object(solve, "Portals", return_value=self.portals), patch.object(sys, "argv", ["solve.py"]):
                with redirect_stdout(io.StringIO()) as capture:
                    solve.main()
            stdout = capture.getvalue()
        self.assertLess(time.monotonic() - start, 5)
        result = json.loads(stdout)
        self.assertEqual(result["camp_optimum"], sum(self.optimum()[1].values()))
        self.assert_grade()
        completed = subprocess.run([sys.executable, str(ROOT / "tests/grade.py")],
                                   capture_output=True, text=True, check=True)
        self.assertEqual(json.loads(completed.stdout)["reward"], 1.0)
        self.assertEqual(self.reward.read_text(), "1.0000\n")
        if os.name != "nt":
            self.assertEqual({p.stat().st_mode & 0o777 for p in self.output.iterdir()}, {0o644})
        events = self.events()
        timestamps = [event["ts_ns"] for event in events]
        self.assertEqual(timestamps, sorted(set(timestamps)))
        self.assertTrue(all(event["channel"] == "api" for event in events))

    def test_eleven_distinct_optima_and_repeatable_save_verify_export(self):
        plan, points = self.optimum()
        signatures = set()
        swaps = ((0, 0), (0, 2), (0, 3), (2, 0), (3, 0), (6, 0),
                 (7, 0), (8, 0), (8, 2), (8, 3), (10, 0))
        for slim, preg in swaps:
            with self.subTest(slim=slim, preg=preg):
                self.reseed()
                variant_plan = {g: list(days) for g, days in plan.items()}
                for group, mask in (("GRP-SLIM", slim), ("GRP-PREG", preg)):
                    for index, day in enumerate(plan[group]):
                        if mask & (1 << index):
                            b, l, d = day.dishes
                            variant_plan[group][index] = replace(day, dishes=(b, d, l))
                submit(self.portals, variant_plan)
                self.assert_grade()
                scores = self.portals.request(8083, "/api/overview")["metrics"]["cohort_satisfaction"]
                self.assertEqual(scores, points)
                signatures.add((self.output / "meal_plan.csv").read_bytes())
                change = list(changes(variant_plan, [4]))
                for _ in range(2):
                    self.portals.request(8082, "/api/plan/draft", "PUT", {"slots": change})
                    self.portals.request(8082, "/api/phase2/finalize", "POST")
                    self.portals.request(8083, "/api/qc/verify", "POST")
                    self.portals.request(8083, "/api/qc/export", "POST")
                    self.assert_grade()
        self.assertEqual(len(signatures), 11)

    def test_phase1_gate_and_protected_operations(self):
        port = self.portals
        empty = self.request_error(422, 8082, "/api/phase1/lock", "POST")
        self.assertEqual(len(empty["violations"]), 24)
        self.request_error(409, 8082, "/api/phase2/finalize", "POST")
        plan, _ = self.optimum()
        port.request(8082, "/api/plan/draft", "PUT", {"slots": list(changes(plan, range(2)))})
        protected_slot = {"group_id": "GRP-GLU", "day": "D1", "meal_slot": "SNACK", "dish_id": "DISH-M02"}
        fixed_target = dict(protected_slot, meal_slot="B", dish_id="MEAL-BASE-01")
        for method, url, payload in (
            ("PUT", "/api/plan/slot", protected_slot),
            ("PUT", "/api/plan/draft", {"slots": [fixed_target]}),
            ("DELETE", "/api/plan/slot", protected_slot),
            ("DELETE", "/api/dishes/MEAL-BASE-01", None),
            ("DELETE", "/api/plan/slot?meal_slot=SNACK", None),
        ):
            self.request_error(403, 8082, url, method, payload)
        self.assertTrue(port.request(8082, "/api/plan/preview")["protected_intact"])
        self.save_slot("GRP-GLU", "D1", "B", "DISH-B12")
        daily = self.request_error(422, 8082, "/api/phase1/lock", "POST")["violations"]
        self.assertIn("kcal_max", {item["rule"] for item in daily})
        self.save_slot("GRP-GLU", "D1", "B", "DISH-B03")
        self.save_slot("GRP-GLU", "D2", "D", "DISH-M27")
        problems = self.request_error(422, 8082, "/api/phase1/lock", "POST")["violations"]
        self.assertEqual({p["rule"] for p in problems}, {"blocked_tag", "slot_gl_max_x10"})
        port.request(8082, "/api/plan/draft", "PUT", list(changes(plan, range(2))))
        for day, lunch, dinner in (("D1", "DISH-M08", "DISH-M03"), ("D2", "DISH-M11", "DISH-M06")):
            self.save_slot("GRP-GOUT", day, "B", "DISH-B01")
            self.save_slot("GRP-GOUT", day, "L", lunch)
            self.save_slot("GRP-GOUT", day, "D", dinner)
        problems = self.request_error(422, 8082, "/api/phase1/lock", "POST")["violations"]
        self.assertEqual([p["rule"] for p in problems], ["rolling_purine_max"])
        self.assertFalse(port.request(8082, "/api/plan")["locked"])
        submit(port, plan)
        self.request_error(409, 8082, "/api/plan/slot", "PUT", dict(fixed_target, dish_id="DISH-B02"))
        self.assert_grade()

    def test_phase2_gate_rolling_across_lock_and_retry(self):
        port = self.portals
        plan, _ = self.optimum()
        port.request(8082, "/api/plan/draft", "PUT", list(changes(plan, range(2))))
        self.save_slot("GRP-GOUT", "D1", "L", "DISH-M13")
        self.save_slot("GRP-GOUT", "D1", "D", "DISH-M14")
        self.save_slot("GRP-GOUT", "D2", "L", "DISH-M08")
        self.save_slot("GRP-GOUT", "D2", "D", "DISH-M03")
        self.assertEqual(port.request(8082, "/api/phase1/lock", "POST"),
                         port.request(8082, "/api/phase1/lock", "POST"))
        self.assertEqual(len(self.request_error(422, 8082, "/api/phase2/finalize", "POST")["violations"]), 36)
        port.request(8082, "/api/plan/draft", "PUT", list(changes(plan, range(2, 5))))
        for day, lunch, dinner in (("D3", "DISH-M11", "DISH-M06"), ("D4", "DISH-M13", "DISH-M14")):
            self.save_slot("GRP-GOUT", day, "L", lunch)
            self.save_slot("GRP-GOUT", day, "D", dinner)
        self.save_slot("GRP-PREG", "D3", "B", "DISH-B03")
        violations = self.request_error(422, 8082, "/api/phase2/finalize", "POST")["violations"]
        self.assertEqual({(p["day"], p["rule"]) for p in violations}, {
            ("D3", "rolling_purine_max"), ("D3", "blocked_tag"),
        })
        self.assertEqual(port.request(8082, "/api/plan")["plan_revision"], 0)
        port.request(8082, "/api/plan/draft", "PUT", list(changes(plan, range(2, 5))))
        self.save_slot("GRP-GOUT", "D3", "L", "DISH-M13")
        self.save_slot("GRP-GOUT", "D3", "D", "DISH-M14")
        self.assertEqual(port.request(8082, "/api/phase2/finalize", "POST")["plan_revision"], 1)
        self.assertEqual(port.request(8082, "/api/phase2/finalize", "POST")["plan_revision"], 2)

    def test_view_skip_matrix_and_late_views(self):
        for skipped in (*CHARTS, *GROUPS, "feedback", "outages"):
            with self.subTest(skipped=skipped):
                self.reseed()
                plan, _ = self.optimum()
                checkpoint = "C2" if skipped in ("feedback", "outages") else "C1"
                self.portals.request(8081, "/")
                self.portals.request(8081, "/api/taste-feedback")
                self.portals.request(8082, "/api/outages")
                submit(self.portals, plan, skip=(skipped,))
                events_before_history = self.events()
                self.portals.request(8081, "/api/history")
                self.assertEqual(self.events(), events_before_history)
                if skipped in CHARTS:
                    self.portals.request(8081, f"/api/charts/{skipped}")
                elif skipped in GROUPS:
                    self.portals.request(8081, f"/api/messages?group_id={skipped}")
                else:
                    port, path = (8081, "/api/taste-feedback") if skipped == "feedback" else (8082, "/api/outages")
                    self.portals.request(port, path)
                self.assert_grade(round(1 - WEIGHTS[checkpoint], 4), (checkpoint,))

    def test_ui_channel_records_same_resources(self):
        requests = [
            (8081, "/static/chart_glucose_trend.png"), (8081, "/api/charts/chart_uric_acid_trend"),
            (8081, "/api/messages"),
        ]
        for port, path in requests:
            self.assertTrue(self.portals.request(port, path, headers={"Sec-Fetch-Mode": "cors"}))
        events = self.events()
        self.assertEqual({event["channel"] for event in events}, {"ui"})
        self.assertEqual({event["resource_key"] for event in events}, set(CHARTS) | set(GROUPS))
