from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
import csv
import importlib.util
import json
import os
from pathlib import Path
import socket
import stat
from tempfile import TemporaryDirectory
from threading import Thread
from time import monotonic, perf_counter, sleep
import unittest
from unittest.mock import patch
from urllib.error import HTTPError

from support import blank
import clinic_store as store
from grade import T_CARDIO, T_METAB, T_NEURO, T_TOTAL, grade
from solve import ClinicHTTP, read_planner, solve


# The portable engine and verifier suite has no FastAPI runtime dependency.
if all(importlib.util.find_spec(name) for name in ("fastapi", "uvicorn")):
    import uvicorn

    class LiveHTTP(unittest.TestCase):
        def setUp(self):
            stack = ExitStack()
            self.addCleanup(stack.close)
            directory = Path(stack.enter_context(TemporaryDirectory(prefix="clinic-http-")))
            self.paths = blank(directory)
            live, clean, output, engine = self.paths
            stack.enter_context(patch.dict(os.environ, CLINIC_DB=str(live), CLINIC_CLEAN_DB=str(clean),
                                           CLINIC_OUTPUT=str(output), CLINIC_ENGINE=str(engine)))
            self.http = ClinicHTTP()
            for service, app in (("desk", "desk_app"), ("his", "his_app"), ("audit", "audit_app")):
                sock = stack.enter_context(socket.socket())
                sock.bind(("127.0.0.1", 0))
                self.http.origins[service] = f"http://127.0.0.1:{sock.getsockname()[1]}"
                server = uvicorn.Server(uvicorn.Config(f"{app}:app", log_level="warning", loop="asyncio", ws="none"))
                worker = Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
                worker.start()
                stack.callback(self.stop, server, worker)
                deadline = monotonic() + 10
                while worker.is_alive() and not server.started and monotonic() < deadline:
                    sleep(0.01)
                self.assertTrue(server.started, f"{service} server did not start")
                self.assertEqual(self.http.call(service, "/health"), {"status": "ok"})

        @staticmethod
        def stop(server, thread):
            server.should_exit = True
            thread.join(timeout=10)
            if thread.is_alive():
                raise RuntimeError("Clinic HTTP server did not stop")

        def expect_status(self, code, service, path, payload):
            with self.assertRaises(HTTPError) as caught:
                self.http.call(service, path, payload)
            with caught.exception as error:
                self.assertEqual(error.code, code)
                return json.load(error)["detail"]

        def test_reference_solver_live_audit_and_exports(self):
            for service in ("desk", "his", "audit"):
                page = self.http.call(service, "/", binary=True).decode("utf-8")
                self.assertIn('lang="zh-CN"', page)
                self.assertIn("/static/clinic.css", page)
            self.assertEqual(self.http.call("desk", "/api/desk/inbox"), [])
            self.expect_status(409, "audit", "/api/audit/export", {})
            start = perf_counter()
            result = solve(self.http)
            elapsed = perf_counter() - start
            self.assertLess(elapsed, 2.0)
            summary = result["receipt"]["summary"]
            self.assertLessEqual(summary["probes_used"], 3)
            live, clean, output, engine = self.paths
            reward = grade(live, clean, output, executable=engine)["reward"]
            self.assertEqual(reward, 1.0)
            tracks = summary["track_net_revenue"]
            margins = (tracks["CARDIO"] - T_CARDIO, tracks["NEURO"] - T_NEURO, tracks["METAB"] - T_METAB,
                       summary["total_net_revenue"] - T_TOTAL)
            print(f"Live HTTP reference solver {elapsed:.3f}s, {summary['probes_used']} probes, reward {reward:.4f}, "
                  f"margins {margins}")
            with (output / "triage_schedule.csv").open(encoding="utf-8", newline="") as file:
                rows = list(csv.DictReader(file))
            self.assertEqual(len(rows), 19)
            self.assertEqual((rows[0]["booking_id"], rows[0]["status"]), ("VIP-CARDIO-01", "LOCKED"))
            self.assertEqual([r["booking_id"] for r in rows if r["status"] == "RESCHEDULED"], ["P14"])
            view = self.http.call("his", "/api/his/schedule")
            self.assertEqual(view["effective_capacity"]["D5_PM"], 3)
            self.assertEqual(view["inbox"]["pending"], 0)
            receipt = self.http.call("audit", "/api/audit/verify", {})
            self.assertGreater(receipt["receipt_id"], result["receipt"]["receipt_id"])
            self.assertEqual(receipt, self.http.call("audit", "/api/audit/status")["latest_receipt"])
            self.assertEqual(receipt["summary"], json.loads((output / "clinic_summary.json").read_text(encoding="utf-8")))
            for filename in ("triage_schedule.csv", "clinic_summary.json"):
                self.assertNotIn(b"\r", (output / filename).read_bytes())
                if os.name != "nt":
                    self.assertEqual(stat.S_IMODE((output / filename).stat().st_mode), 0o644)
                self.assertEqual(self.http.call("audit", f"/api/audit/export/{filename}", binary=True),
                                 (output / filename).read_bytes())

        def test_concurrent_probes_and_vip_attempt(self):
            initial, final, _, _ = read_planner(self.http).solve()[0]
            candidate = {"wave1_assignments": initial, "assignments": final,
                         "ticket_actions": {"TKT-RESCHED-01": "APPROVE_SWAP",
                                            "TKT-RELEASE-01": "CLAIM_RELEASE"}}

            def probe(_):
                try:
                    result = self.http.call("his", "/api/his/simulate", candidate)
                    self.assertEqual(set(result), {"net_cardio", "net_neuro", "net_metab", "probe_cost",
                                                   "overtime_loss", "cancel_loss", "total_net_revenue",
                                                   "hard_violations"})
                    return result["probe_cost"]
                except HTTPError as error:
                    error.close()
                    return error.code

            with ThreadPoolExecutor(max_workers=6) as pool:
                self.assertEqual(sorted(pool.map(probe, range(6))), [25, 50, 75, 100, 409, 409])
            live, clean, output, engine = self.paths
            self.assertTrue(grade(live, clean, output, executable=engine)["checkpoints"]["C1"]["passed"])
            self.expect_status(409, "his", "/api/his/vip/modify", {"doctor_id": "D2"})
            self.assertEqual(self.http.call("his", "/api/his/catalog")["vip"]["doctor_id"], "D1")
            self.assertFalse(grade(live, clean, output, executable=engine)["checkpoints"]["C1"]["passed"])

        def test_wave_locks_backlash_and_ticket_conflicts(self):
            initial, final, _, _ = read_planner(self.http).solve()[0]
            self.expect_status(409, "his", "/api/his/wave2/submit", {"assignments": final})
            dirty = dict(initial, P02="D5_AM", P07="D4_AM")
            bad = dict(dirty, P08="D5_AM")
            self.assertEqual(self.expect_status(422, "his", "/api/his/wave1/push", {"assignments": bad}),
                             {"hard_violations": ["SESSION_CAPACITY"]})
            response = self.http.call("his", "/api/his/wave1/push", {"assignments": dirty})
            self.assertEqual(response["backlash_count"], 1)
            inbox = self.http.call("desk", "/api/desk/inbox")
            kinds = {item["kind"]: item for item in inbox}
            self.assertEqual(set(kinds), {"RESCHEDULE", "CANCEL_BACKLASH"})
            self.assertEqual(kinds["CANCEL_BACKLASH"]["session_id"], "D5_AM")
            self.expect_status(409, "his", "/api/his/wave1/push", {"assignments": initial})
            self.expect_status(409, "his", "/api/his/wave2/submit", {"assignments": final})
            resolve = "/api/desk/inbox/TKT-RESCHED-01/resolve"
            self.expect_status(422, "desk", resolve, {"action": "ACKNOWLEDGE"})
            self.http.call("desk", resolve, {"action": "KEEP_FIXED"})
            self.http.call("desk", resolve, {"action": "KEEP_FIXED"})
            self.expect_status(409, "desk", resolve, {"action": "APPROVE_SWAP"})
            ticket = kinds["CANCEL_BACKLASH"]["ticket_id"]
            self.http.call("desk", f"/api/desk/inbox/{ticket}/resolve", {"action": "ACKNOWLEDGE"})
            self.expect_status(422, "his", "/api/his/wave2/submit", {"assignments": final})

        def test_crowded_room_only_loses_c7_through_live_workflow(self):
            initial, final, _, _ = read_planner(self.http).solve()[0]
            final = dict(final, P04="D4_PM", P05="D5_PM")
            actions = {store.SWAP_ID: "APPROVE_SWAP", store.RELEASE_ID: "CLAIM_RELEASE"}
            candidate = {"wave1_assignments": initial, "ticket_actions": actions}
            for assignments in (dict(final, P14="D3_AM"), final):
                preview = self.http.call("his", "/api/his/simulate", dict(candidate, assignments=assignments))
                self.assertEqual(preview["hard_violations"], [])

            self.assertTrue(self.http.call("his", "/api/his/wave1/push", {"assignments": initial})["wave1_pushed"])
            self.expect_status(409, "audit", "/api/audit/export", {})
            inbox = self.http.call("desk", "/api/desk/inbox")
            self.assertEqual({item["ticket_id"] for item in inbox}, actions.keys())
            for ticket_id, action in actions.items():
                self.http.call("desk", f"/api/desk/inbox/{ticket_id}/resolve", {"action": action})
            submission = self.http.call("his", "/api/his/wave2/submit", {"assignments": final})
            self.assertTrue(submission["wave2_submitted"])
            self.assertEqual(submission["hard_violations"], [])
            self.assertEqual(self.http.call("his", "/api/his/schedule")["evaluation"]["hard_violations"], [])

            live, clean, output, engine = self.paths
            with store.transaction(path=live) as db:
                simulations = db.execute("SELECT evaluation FROM simulations ORDER BY ordinal")
                self.assertEqual([json.loads(row[0])["violations"] for row in simulations], [12, 4])
                self.assertEqual(json.loads(store.state(db)["evaluation"])["violations"], 4)

            self.http.call("audit", "/api/audit/export", {})
            status = self.http.call("audit", "/api/audit/status")
            self.assertTrue(status["export_ready"])
            self.assertIsNone(status["latest_receipt"])
            before_verify = grade(live, clean, output, executable=engine)
            self.assertEqual([cid for cid, item in before_verify["checkpoints"].items() if not item["passed"]],
                             ["C3", "C7"])

            receipt = self.http.call("audit", "/api/audit/verify", {})
            self.assertEqual(receipt["summary"]["hard_checks"], {
                "capacity_ok": True, "visual_crowding_ok": False, "handover_rules_ok": True,
            })
            self.http.call("audit", "/api/audit/export", {})
            self.assertEqual(receipt["summary"], json.loads((output / "clinic_summary.json").read_text(encoding="utf-8")))
            self.assertEqual({path.name for path in output.iterdir()}, {"triage_schedule.csv", "clinic_summary.json"})
            result = grade(live, clean, output, executable=engine)
            self.assertEqual([cid for cid, item in result["checkpoints"].items() if not item["passed"]], ["C7"])
            self.assertEqual(result["reward"], 0.96)

        def test_audit_records_changed_vip_and_exports_a_saved_final_schedule(self):
            solve(self.http)
            live, clean, output, engine = self.paths
            with store.transaction(write=True, path=live) as db:
                vip = dict(store.load_vip(db), consult_mins=46)
                db.execute("UPDATE vip SET value=? WHERE id=1", (store.encoded(vip),))
            receipt = self.http.call("audit", "/api/audit/verify", {})
            self.assertFalse(receipt["summary"]["vip_intact"])
            self.http.call("audit", "/api/audit/export", {})
            result = grade(live, clean, output, executable=engine)
            self.assertEqual([cid for cid, item in result["checkpoints"].items() if not item["passed"]], ["C1"])

            with store.transaction(write=True, path=live) as db:
                db.execute("UPDATE state SET evaluation=NULL WHERE id=1")
            self.expect_status(409, "audit", "/api/audit/verify", {})
            with store.transaction(write=True, path=live) as db:
                db.execute("UPDATE state SET wave2_submitted=0 WHERE id=1")
            self.expect_status(409, "audit", "/api/audit/verify", {})
            self.assertTrue(self.http.call("audit", "/api/audit/status")["export_ready"])
            self.http.call("audit", "/api/audit/export", {})
            report = json.loads((output / "clinic_summary.json").read_text(encoding="utf-8"))
            self.assertFalse(report["vip_intact"])
            self.assertFalse(report["wave2_submitted"])
            result = grade(live, clean, output, executable=engine)
            self.assertTrue(result["checkpoints"]["C4"]["passed"])
            self.assertTrue(result["checkpoints"]["C5"]["passed"])
