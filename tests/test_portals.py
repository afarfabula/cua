import io
import json
import sqlite3
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from unittest.mock import patch

from environment.seed.instance import BASE_BOM, CURVES, LINE_MODULES, RULES, TARGETS, effective
from solution.dashboard import decode
from solution.planner import infer_thermal

import grade
from harness import (
    CONFIRM, ECO, EXPORT, HISTORY, LOCK, NOTICE, PILOT, PILOT_RUNS, PNG, SESSION, SETTLEMENT, STATE, VOID, live, script,
)

PILOT_RATIOS = {f"C{i}": 50 for i in range(1, 6)}


def clocks(root):
    with closing(sqlite3.connect(root / "smt.db")) as db:
        return db.execute("SELECT session_started_at,phase1_started_at,phase2_started_at,phase3_started_at "
                          "FROM session_state").fetchone()


def wait_for(timestamp):
    time.sleep(max(0, timestamp - time.time() + 0.03))


class PortalTests(unittest.TestCase):
    def assert_clock(self, clock):
        self.assertIs(type(clock["global_remaining_sec"]), int)
        self.assertGreaterEqual(clock["global_remaining_sec"], 0)
        self.assertIs(type(clock["phase"]), int)
        self.assertIn(clock["phase"], range(4))
        remaining = clock["phase_remaining_sec"]
        if remaining is not None:
            self.assertIs(type(remaining), int)
            self.assertGreaterEqual(remaining, 0)
        self.assertIsInstance(clock["warning"], str)
        self.assertTrue(clock["warning"])

    def test_health_has_no_side_effects_and_first_public_request_starts_clock(self):
        for portal, endpoint in ((1, "/"), (2, "/openapi.json"), (3, SESSION), (3, "/not-a-route")):
            with self.subTest(portal=portal, endpoint=endpoint), live() as (client, root):
                for i in range(1, 4):
                    status, health, _ = client.call(i, "/health")
                    self.assertEqual(status, 200)
                    self.assert_clock(health["clock"])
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
            for portal, path, payload in ((1, PNG, None), (1, ECO, None), (1, PILOT, {"ratios": PILOT_RATIOS}),
                                          (3, NOTICE, None),
                                          (3, SETTLEMENT, None), (3, CONFIRM, {}), (3, EXPORT, {}),
                                          (2, VOID, {"quote_id": "Q-C1-LEGACY"}),
                                          (2, LOCK, {"window": 1, "orders": []})):
                self.assertEqual(client.call(portal, path, payload)[0], 410)
            for path in (STATE, HISTORY):
                status, view, _ = client.call(2, path)
                self.assertEqual(status, 200)
                self.assertTrue(view["window"]["closed"])
            self.assertTrue(client.call(1, SESSION)[1]["window"]["closed"])
            self.assertEqual(client.call(1, PILOT_RUNS)[0], 200)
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
            self.assertEqual(client.call(1, PILOT, {"ratios": PILOT_RATIOS})[0], 410)
            self.assertEqual(client.call(1, PILOT_RUNS)[0], 200)
            self.assertEqual(client.call(2, STATE)[0], 200)

    def test_phase_one_shared_quota_and_visual_decode(self):
        with live() as (client, _):
            client.login(2)
            self.assertEqual(client.call(1, "/")[0], 200)
            status, original, headers = client.call(1, PNG)
            self.assertEqual(status, 200)
            self.assertEqual(json.loads(headers["X-SMT-Window"])["remaining_queries"], 14)
            self.assert_clock(json.loads(headers["X-SMT-Clock"]))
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

    def test_paid_pilot_validation_quota_and_read_only_history(self):
        with live() as (client, root):
            self.assertEqual(client.call(1, PILOT_RUNS)[0], 401)
            self.assertEqual(client.call(1, PILOT, {"ratios": PILOT_RATIOS})[0], 401)
            client.login()
            status, before, _ = client.call(1, PILOT_RUNS)
            self.assertEqual(status, 200)
            self.assertEqual((before["pilot_runs"], before["pilots_used"], before["total_pilot_cents"]), ([], 0, 0))
            self.assertIsNone(clocks(root)[1])
            status, rejected, _ = client.call(1, PILOT, {"ratios": {**PILOT_RATIOS, "C0": 50}})
            self.assertEqual(status, 400)
            self.assert_clock(rejected["clock"])
            self.assertEqual(client.call(1, PILOT_RUNS)[1]["pilots_used"], 0)

            pilots = []
            recipes = [
                ({"C0": 0, **PILOT_RATIOS},
                 ["电源区(MOD-PWR)焊点空洞率偏高", "通信区(MOD-NET)焊点润湿偏弱"]),
                (dict.fromkeys(("C0", *PILOT_RATIOS), 0), ["三条产线 AOI 抽检外观正常"]),
                ({"C0": 0, **PILOT_RATIOS, "C1": 0}, ["通信区(MOD-NET)焊点润湿偏弱"]),
            ]
            for expected, (ratios, notes) in enumerate(recipes, 1):
                status, result, _ = client.call(1, PILOT, {"ratios": ratios})
                self.assertEqual(status, 200)
                self.assert_clock(result["clock"])
                self.assertIsNotNone(clocks(root)[1])
                paid = result["pilot"]
                self.assertEqual(paid["pilot_id"], expected)
                self.assertEqual(paid["ratios"], ratios)
                self.assertEqual((paid["fee_cents"], paid["fee_cny"]), (18000, 180.0))
                self.assertEqual((result["pilots_used"], result["pilots_remaining"], result["total_pilot_cents"]),
                                 (expected, 3 - expected, 18000 * expected))
                self.assertEqual(set(paid), {"pilot_id", "ratios", "fee_cents", "fee_cny",
                                             "measured_line_yields", "aoi_observations"})
                wire = json.dumps(result)
                for spoiler in ("nominal_line_yields", "measured_factor", "THERMAL_DERATE"):
                    self.assertNotIn(spoiler, wire)
                self.assertEqual(set(paid["measured_line_yields"]), {"SMT-1", "SMT-2", "SMT-3"})
                self.assertEqual(paid["aoi_observations"], notes)
                pilots.append(paid)

            bom, curves = effective(BASE_BOM, CURVES)
            self.assertEqual(infer_thermal(pilots[0], bom, curves),
                             {key: RULES[key] for key in ("pwr", "net")})
            readings = {**pilots[0]["measured_line_yields"], "SMT-2": 1.0}
            with self.assertRaises(ValueError):
                infer_thermal({**pilots[0], "measured_line_yields": readings}, bom, curves)

            self.assertEqual(client.call(1, PILOT, {"ratios": PILOT_RATIOS})[0], 410)
            for _ in range(2):
                status, history, _ = client.call(1, PILOT_RUNS)
                self.assertEqual(status, 200)
                self.assert_clock(history["clock"])
                self.assertEqual((history["pilot_runs"], history["pilots_used"], history["pilots_remaining"],
                                  history["total_pilot_cents"]), (pilots, 3, 0, 54000))
            self.assertEqual(client.call(1, ECO)[1]["window"]["remaining_queries"], 14)

    def test_portal_json_has_top_level_clock(self):
        with live() as (client, _):
            for portal, path in ((1, ECO), (2, STATE), (3, NOTICE)):
                with self.subTest(portal=portal, path=path):
                    status, response, _ = client.call(portal, path)
                    self.assertEqual(status, 401)
                    self.assert_clock(response["clock"])
            self.assert_clock(client.login()[1]["clock"])
            for portal, path in ((1, ECO), (2, STATE), (2, HISTORY), (3, NOTICE), (3, SETTLEMENT),
                                 (1, SESSION), (2, SESSION), (3, SESSION)):
                with self.subTest(portal=portal, path=path):
                    status, response, _ = client.call(portal, path)
                    self.assertEqual(status, 200)
                    self.assert_clock(response["clock"])

    def test_phase_two_expiration_does_not_close_history_or_state(self):
        with live(PHASE2_TTL_SEC="1") as (client, root):
            client.login(3)
            self.assertIsNone(clocks(root)[2])
            self.assertEqual(client.call(2, "/")[0], 200)
            self.assertEqual(client.call(2, STATE)[0], 200)
            _, archive, _ = client.call(2, HISTORY)
            self.assertEqual([week["week"] for week in archive["weeks"]], ["WK-3", "WK-2", "WK-1"])
            self.assertIsNone(clocks(root)[2])
            status, voided, _ = client.call(2, VOID, {"quote_id": "Q-C1-LEGACY"})
            self.assertEqual(status, 200)
            self.assertIsNotNone(clocks(root)[2])
            wait_for(voided["window"]["deadline_at"])
            self.assertEqual(client.call(2, VOID, {"quote_id": "Q-C4-LEGACY"})[0], 410)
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
            nop = script("tests/grade.py")
            self.assertEqual(nop["reward"], 0.0)
            self.assertEqual(nop["checkpoint_pass"], {f"C{i}": False for i in range(1, 11)})
            solved = script("solution/solve.py", dict(zip(
                ("SMT_BOM_URL", "SMT_PROCUREMENT_URL", "SMT_FINANCE_URL"), client.urls, strict=True)))
            self.assertLess(solved["solve_seconds"], 3)
            report = script("tests/grade.py")
            self.assertEqual(report["reward"], 1.0)
            self.assertEqual(report["score"], report["reward"])
            self.assertTrue(all(report["checkpoint_pass"].values()))
            self.assertEqual(report["failed_checkpoints"], [])
            self.assertEqual(report["total_cents"], solved["total_cents"])
            self.assertEqual((root / "verifier" / "reward.txt").read_bytes(), b"1.0000\n")
            for name in ("report.json", "grading.json"):
                self.assertEqual(report, json.loads((root / "verifier" / name).read_text(encoding="utf-8")))
            plan_file = root / "output" / "purchase_plan.json"
            cost_file = root / "output" / "cost_summary.json"
            plan = json.loads(plan_file.read_text(encoding="utf-8"))
            cost = json.loads(cost_file.read_text(encoding="utf-8"))
            self.assertEqual((plan["schema_version"], cost["schema_version"]), ("2.0", "2.0"))
            self.assertEqual(plan["pilot_runs"], [{"pilot_id": 1, "ratios": {"C0": 0, **PILOT_RATIOS},
                                                   "fee_cny": 180.0}])
            self.assertEqual(cost["pilot_cents"], 18000)
            self.assertEqual(cost["total_cents"], report["total_cents"])
            self.assertEqual(cost["total_cny"], cost["total_cents"] / 100)

            invalid_order = json.loads(plan_file.read_text(encoding="utf-8"))
            next(order for window in invalid_order["windows"] for order in window["orders"])["qty"] = True
            for path, modified, checkpoint in (
                (plan_file, json.dumps(invalid_order), "C5"),
                (plan_file, json.dumps({**plan, "pilot_runs": []}), "C5"),
                (plan_file, '{"schema_version":"2.0",' + json.dumps(plan)[1:], "C5"),
                (cost_file, json.dumps({**cost, "pilot_cents": 0}), "C6"),
                (cost_file, json.dumps({**cost, "total_cny": cost["total_cny"] + 0.01}), "C6"),
                (cost_file, json.dumps({**cost, "total_cny": float("nan")}), "C6"),
            ):
                with self.subTest(export=path.name, checkpoint=checkpoint):
                    original = path.read_bytes()
                    try:
                        path.write_text(modified + "\n", encoding="utf-8", newline="\n")
                        tampered = script("tests/grade.py")
                        self.assertEqual(tampered["reward"], 0.98)
                        self.assertEqual(tampered["failed_checkpoints"], [checkpoint])
                        self.assertEqual(tampered["checkpoint_pass"], {**report["checkpoint_pass"], checkpoint: False})
                    finally:
                        path.write_bytes(original)

            with closing(sqlite3.connect(root / "smt.db")) as db, db:
                db.execute("UPDATE session_state SET exports=0")
                db.execute("DELETE FROM actions WHERE kind='export'")
                for _ in range(2):
                    db.execute("INSERT INTO actions(kind,payload) SELECT kind,payload FROM actions "
                               "WHERE kind='confirm' ORDER BY id DESC LIMIT 1")
                db.execute("UPDATE session_state SET confirms=(SELECT COUNT(*) FROM actions WHERE kind='confirm')")
            self.assertEqual(script("tests/grade.py"), report)

            with closing(sqlite3.connect(root / "smt.db")) as db, db:
                db.execute("UPDATE session_state SET confirmed=NULL, confirms=0")
                db.execute("DELETE FROM actions WHERE kind='confirm'")
            unconfirmed = script("tests/grade.py")
            self.assertEqual(unconfirmed["reward"], 0.98)
            self.assertEqual(unconfirmed["failed_checkpoints"], ["C4"])
            self.assertEqual(unconfirmed["checkpoint_pass"], {**report["checkpoint_pass"], "C4": False})

    def test_grader_propagates_infrastructure_errors(self):
        with live() as (_, root):
            corrupt = root / "corrupt.json"
            corrupt.write_text("{\n", encoding="utf-8", newline="\n")
            for setting, path in (
                ("SMT_TRUTH", root / "missing.json"),
                ("SMT_TRUTH", corrupt),
                ("SMT_BASELINE", root / "missing.db"),
                ("SMT_DB", corrupt),
                ("SMT_ENGINE", root / "missing-engine"),
            ):
                with self.subTest(setting=setting, path=path.name), patch.dict("os.environ", {setting: str(path)}):
                    with self.assertRaises(grade.InfraError):
                        grade.grade()
                    with self.assertRaises(grade.InfraError):
                        grade.main()
            self.assertFalse((root / "verifier").exists())
