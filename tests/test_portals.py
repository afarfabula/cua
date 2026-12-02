import io
import json
import sqlite3
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing

from environment.seed.instance import BASE_BOM, CURVES, LINE_MODULES, TARGETS
from solution.dashboard import decode

from harness import (
    CONFIRM, ECO, EXPORT, HISTORY, LOCK, NOTICE, PNG, SESSION, SETTLEMENT, STATE, VOID, live, script,
)


def clocks(root):
    with closing(sqlite3.connect(root / "smt.db")) as db:
        return db.execute("SELECT session_started_at,phase1_started_at,phase2_started_at,phase3_started_at "
                          "FROM session_state").fetchone()


def wait_for(timestamp):
    time.sleep(max(0, timestamp - time.time() + 0.03))


class PortalTests(unittest.TestCase):
    def test_health_has_no_side_effects_and_first_public_request_starts_clock(self):
        for portal, endpoint in ((1, "/"), (2, "/openapi.json"), (3, SESSION), (3, "/not-a-route")):
            with self.subTest(portal=portal, endpoint=endpoint), live() as (client, root):
                for i in range(1, 4):
                    self.assertEqual(client.call(i, "/health")[0], 200)
                self.assertEqual(clocks(root), (None,) * 4)
                start = time.time()
                client.call(portal, endpoint)
                shared = clocks(root)
                self.assertTrue(start <= shared[0] <= time.time())
                self.assertEqual(shared[1:], (None,) * 3)
                self.assertEqual(client.login(3)[0], 200)
                self.assertEqual(clocks(root), shared)
                self.assertTrue(client.call(2, SESSION)[1]["authenticated"])

    def test_global_expiration_preserves_read_only_routes(self):
        with live(SESSION_TTL_SEC="1") as (client, _):
            _, pre, _ = client.call(3, SESSION)
            self.assertFalse(pre["authenticated"])
            self.assertEqual(client.login()[0], 200)
            wait_for(pre["window"]["global_deadline_at"])
            for portal, path, payload in ((1, PNG, None), (1, ECO, None), (3, NOTICE, None),
                                          (3, SETTLEMENT, None), (3, CONFIRM, {}), (3, EXPORT, {}),
                                          (2, VOID, {"quote_id": "Q-C1-LEGACY"}),
                                          (2, LOCK, {"window": 1, "orders": []})):
                self.assertEqual(client.call(portal, path, payload)[0], 410)
            for path in (STATE, HISTORY):
                status, view, _ = client.call(2, path)
                self.assertEqual(status, 200)
                self.assertTrue(view["window"]["closed"])
            self.assertTrue(client.call(1, SESSION)[1]["window"]["closed"])
            self.assertEqual(client.login(2)[0], 200)
            self.assertEqual(client.call(3, "/health")[0], 200)

    def test_phase_one_expiration_and_phase_two_can_still_start(self):
        with live(PHASE1_TTL_SEC="1") as (client, root):
            self.assertEqual(client.call(1, PNG)[0], 401)
            self.assertIsNone(clocks(root)[1])
            client.login()
            self.assertEqual(client.call(1, "/")[0], 200)
            phase = client.call(2, SESSION)[1]["phases"][0]
            self.assertIsNotNone(phase["started_at"])
            wait_for(phase["deadline_at"])
            self.assertEqual(client.call(1, ECO)[0], 410)
            self.assertEqual(client.call(1, PNG)[0], 410)
            self.assertEqual(client.call(2, STATE)[0], 200)

    def test_phase_one_shared_quota_and_visual_decode(self):
        with live() as (client, _):
            client.login(2)
            self.assertEqual(client.call(1, "/")[0], 200)
            status, original, headers = client.call(1, PNG)
            self.assertEqual(status, 200)
            self.assertEqual(json.loads(headers["X-SMT-Window"])["remaining_queries"], 14)
            self.assertEqual(decode(io.BytesIO(original)), {
                "base_bom": BASE_BOM, "targets": TARGETS, "curves": CURVES, "line_modules": LINE_MODULES})
            self.assertEqual(client.call(1, ECO)[1]["window"]["remaining_queries"], 13)
            client.complete_windows()
            for remaining in range(12, -1, -1):
                endpoint = PNG if remaining % 2 else ECO
                status, data, headers = client.call(1, endpoint)
                self.assertEqual(status, 200)
                if endpoint == PNG:
                    self.assertEqual(original, data)
                    self.assertEqual(json.loads(headers["X-SMT-Window"])["remaining_queries"], remaining)
                else:
                    self.assertEqual(data["window"]["remaining_queries"], remaining)
            self.assertEqual(client.call(1, PNG)[0], 410)
            self.assertEqual(client.call(1, ECO)[0], 410)

    def test_phase_two_expiration_does_not_close_history_or_state(self):
        with live(PHASE2_TTL_SEC="1") as (client, root):
            client.login(3)
            self.assertIsNone(clocks(root)[2])
            _, archive, _ = client.call(2, HISTORY)
            self.assertEqual(len(archive["weeks"]), 5)
            wait_for(archive["window"]["deadline_at"])
            self.assertEqual(client.call(2, VOID, {"quote_id": "Q-C1-LEGACY"})[0], 410)
            self.assertEqual(client.call(2, LOCK, {"window": 1, "orders": []})[0], 410)
            for path in (STATE, HISTORY):
                status, data, _ = client.call(2, path)
                self.assertEqual(status, 200)
                self.assertTrue(data["window"]["closed"])
            self.assertEqual(client.call(3, NOTICE)[0], 200)

    def test_three_strikes_lock_protected_component_and_bad_cleanup(self):
        with live() as (client, _):
            client.login()
            first = client.call(2, LOCK, {"window": 1, "orders": []})
            self.assertEqual((first[0], first[1]["window"]["strikes"]), (422, 1))
            second = client.call(2, VOID, {"quote_id": "Q-C0-PRI"})
            self.assertEqual((second[0], second[1]["window"]["strikes"]), (422, 2))
            client.clear_quotes()
            third = client.call(2, LOCK, {"window": 1, "orders": [{"quote_id": "Q-C0-ALT", "qty": 1}]})
            self.assertEqual((third[0], third[1]["window"]["strikes"]), (410, 3))
            self.assertEqual(client.call(2, LOCK, {"window": 1, "orders": []})[0], 410)
            self.assertEqual(client.call(2, VOID, {"quote_id": "Q-C1-LEGACY"})[0], 410)
            self.assertEqual(client.call(2, STATE)[1]["current_window"], 1)

    def test_wrong_window_quantities_and_unknown_or_voided_quotes(self):
        for kind in ("quantities", "unknown", "voids"):
            with self.subTest(kind=kind), live() as (client, _):
                client.login(2)
                client.clear_quotes()
                if kind == "quantities":
                    invalid = [(LOCK, {"window": 2, "orders": []})]
                    invalid.extend((LOCK, {"window": 1, "orders": [{"quote_id": "Q-C0-PRI", "qty": qty}]})
                                   for qty in (1.5, -1))
                elif kind == "unknown":
                    invalid = [(LOCK, {"window": 1, "orders": [{"quote_id": q, "qty": qty}]})
                               for q, qty in (("Q-C0-PRI", 1000), ("UNKNOWN", 1), ("Q-C1-LEGACY", 1))]
                else:
                    invalid = [(VOID, {"quote_id": q}) for q in ("UNKNOWN", "Q-C1-LEGACY", "Q-C1-LEGACY")]
                for expected, (route, data) in enumerate(invalid, 1):
                    status, response, _ = client.call(2, route, data)
                    self.assertEqual(status, 422 if expected < 3 else 410)
                    self.assertEqual(response["window"]["strikes"], expected)

    def test_phase_three_notice_does_not_start_countdown(self):
        with live(PHASE3_TTL_SEC="1") as (client, root):
            client.login()
            self.assertEqual(client.call(3, NOTICE)[0], 200)
            self.assertFalse(client.call(3, SETTLEMENT)[1]["ready"])
            self.assertEqual(client.call(3, CONFIRM, {})[0], 409)
            self.assertEqual(client.call(3, EXPORT, {})[0], 409)
            self.assertIsNone(clocks(root)[3])
            client.complete_windows()
            self.assertEqual(client.call(3, NOTICE)[0], 200)
            self.assertEqual(client.call(3, "/")[0], 200)
            self.assertIsNone(clocks(root)[3])
            _, ready, _ = client.call(3, SETTLEMENT)
            wait_for(ready["window"]["deadline_at"])
            for endpoint, data in ((SETTLEMENT, None), (CONFIRM, {}), (EXPORT, {})):
                self.assertEqual(client.call(3, endpoint, data)[0], 410)
            self.assertEqual(client.call(3, NOTICE)[0], 200)

    def test_phase_three_independent_quotas(self):
        with live() as (client, root):
            client.login()
            client.complete_windows()
            self.assertIsNone(clocks(root)[3])
            self.assertEqual(client.call(3, EXPORT, {})[0], 409)
            self.assertIsNotNone(clocks(root)[3])
            for remaining in (1, 0):
                status, result, _ = client.call(3, CONFIRM, {})
                self.assertEqual((status, result["window"]["remaining_confirms"]), (200, remaining))
            self.assertEqual(client.call(3, CONFIRM, {})[0], 410)
            for remaining in (2, 1, 0):
                status, result, _ = client.call(3, EXPORT, {})
                self.assertEqual((status, result["window"]["remaining_exports"]), (200, remaining))
            self.assertEqual(client.call(3, EXPORT, {})[0], 410)
            self.assertEqual(client.call(3, SETTLEMENT)[0], 200)

    def test_concurrent_lock_commits_a_window_once(self):
        with live() as (client, _):
            client.login()
            client.clear_quotes()
            payload = {"window": 1, "orders": [{"quote_id": "Q-C0-PRI", "qty": 1}]}
            with ThreadPoolExecutor(max_workers=2) as pool:
                replies = list(pool.map(lambda _: client.call(2, LOCK, payload)[0], range(2)))
            self.assertEqual(sorted(replies), [200, 422])
            state = client.call(2, STATE)[1]
            self.assertEqual(state["current_window"], 2)
            self.assertEqual(len(state["locked_windows"]), 1)
            self.assertEqual(state["window"]["strikes"], 1)

    def test_live_solver_replays_and_grades_then_detects_export_tampering(self):
        with live() as (client, root):
            self.assertEqual(script("tests/grade.py")["score"], 0)
            solved = script("solution/solve.py", dict(zip(
                ("SMT_BOM_URL", "SMT_PROCUREMENT_URL", "SMT_FINANCE_URL"), client.urls, strict=True)))
            self.assertLess(solved["solve_seconds"], 3)
            report = script("tests/grade.py")
            self.assertEqual(report["score"], 1.0)
            self.assertTrue(all(report["hard_gates"].values()))
            self.assertEqual(report["total_cents"], solved["total_cents"])
            self.assertEqual(float((root / "verifier" / "reward.txt").read_text()), 1.0)
            self.assertEqual(report, json.loads((root / "verifier" / "grading.json").read_text(encoding="utf-8")))
            plan_file = root / "output" / "purchase_plan.json"
            data = json.loads(plan_file.read_text(encoding="utf-8"))
            data["windows"][0]["orders"][0]["qty"] = True
            plan_file.write_text(json.dumps(data), encoding="utf-8")
            tampered = script("tests/grade.py")
            self.assertEqual(tampered["score"], 0)
            self.assertFalse(tampered["hard_gates"]["G4"])
            self.assertTrue(tampered["hard_gates"]["G5"])
