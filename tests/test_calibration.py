"""Run calibration against the real engine, three HTTP portals, and verifier."""

import csv
import importlib
import io
import json
import os
import shutil
import socket
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch

import uvicorn
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]


def native_binary(directory):
    if configured := os.environ.get("SIM_ENGINE_BIN"):
        if Path(configured).is_file():
            return Path(configured).resolve()
    gcc = shutil.which("gcc")
    if gcc is None:
        raise RuntimeError("Calibration requires GCC or SIM_ENGINE_BIN pointing to the compiled engine")
    binary = directory / ("sim_engine.exe" if os.name == "nt" else "sim_engine")
    subprocess.run([gcc, "-std=c99", "-O2", "-Wall", "-Wextra", "-Werror", "-s",
                    str(ROOT / "environment/engine/grid_engine.c"), "-o", str(binary), "-lm"],
                   check=True)
    return binary


class Calibration(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        stack = ExitStack()
        cls.addClassCleanup(stack.close)
        work = ROOT / ".local"
        work.mkdir(exist_ok=True)
        cls.box = Path(stack.enter_context(tempfile.TemporaryDirectory(dir=work, prefix="calibration-")))
        cls.paths = {name: str(cls.box / relative) for name, relative in {
            "GRID_DB_PATH": "grid.db", "BASELINE_DB_PATH": "baseline.db",
            "TRUTH_PATH": "ground_truth.json", "GRID_OUTPUT_DIR": "output",
        }.items()}
        stack.enter_context(patch.dict(os.environ, {
            **cls.paths, "SIM_ENGINE_BIN": str(native_binary(cls.box)), "PYTHONIOENCODING": "utf-8",
        }))
        stack.enter_context(patch.object(sys, "path", [
            str(ROOT / "environment/services"), str(ROOT / "environment/seed"),
            str(ROOT / "solution"), *sys.path,
        ]))
        cls.seed = importlib.import_module("init_db")
        cls.common = importlib.import_module("common")
        cls.grader = importlib.import_module("grade")
        cls.solve = importlib.import_module("solve")

        cls.urls = {}
        for name, module in [("ems", "ems_console"), ("exchange", "power_exchange"), ("finance", "energy_finance")]:
            sock = stack.enter_context(socket.socket(socket.AF_INET, socket.SOCK_STREAM))
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
            server = uvicorn.Server(uvicorn.Config(
                importlib.import_module(module).app, host="127.0.0.1", port=port,
                log_level="warning", lifespan="off",
            ))
            thread = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
            thread.start()
            stack.callback(cls.stop_server, server, thread)
            deadline = time.monotonic() + 10
            while not server.started:
                if not thread.is_alive() or time.monotonic() >= deadline:
                    raise RuntimeError(f"{name} portal failed to start")
                time.sleep(0.02)
            cls.urls[name] = f"http://127.0.0.1:{port}"

    @staticmethod
    def stop_server(server, thread):
        server.should_exit = True
        thread.join(timeout=10)

    def setUp(self):
        for file in self.box.iterdir():
            if file.name not in {"sim_engine", "sim_engine.exe"}:
                if file.is_dir():
                    shutil.rmtree(file)
                else:
                    file.unlink()
        self.seed.seed()
        self.output = Path(self.paths["GRID_OUTPUT_DIR"])
        self.output.mkdir()
        self.portals = {key: self.solve.Portal(url) for key, url in self.urls.items()}
        for portal in self.portals.values():
            portal.login()
        self.ems, self.exchange, self.finance = (self.portals[key] for key in ("ems", "exchange", "finance"))
        self.rubric = json.loads((ROOT / "rubric.json").read_text(encoding="utf-8"))

    def reverse_records(self, records=None):
        for record in self.solve.RECORDS if records is None else records:
            self.finance.write(f"/api/finance/ledger/{record}/reverse")

    def clear_market(self, *, aggressive=False, end_soc=6.0, extra_solar_green=0.0, low_green=False):
        for window, quantity in self.solve.reference_bids(
            end_soc=end_soc, extra_solar_green=extra_solar_green
        ).items():
            if low_green:
                quantity = (sum(quantity), 0)
            path = f"/api/exchange/sessions/{window}"
            bid = self.solve.exact_bid(self.exchange.request(path + "/orderbook"), quantity)
            if aggressive and window in ("W1", "W2"):
                bid.update(grid_limit_cny=1000.0, green_limit_cny=1000.0)
            self.exchange.write(path + "/bid", payload=bid)

    def run_case(self, *, hourly_only=False, aggressive=False, end_soc=6.0,
                 extra_solar_green=0.0, records=None, low_green=False):
        self.reverse_records(records)
        self.clear_market(aggressive=aggressive, end_soc=end_soc,
                          extra_solar_green=extra_solar_green, low_green=low_green)
        self.ems.write("/api/ems/dispatch", "PUT", self.solve.reference_dispatch(hourly_only, end_soc))
        summary = self.finance.write("/api/finance/settlement/confirm")
        self.finance.write("/api/finance/settlement/export")
        return summary, self.grader.grade()

    def assert_gate(self, gate):
        mult = next(row["multiplier_on_fail"] for row in self.rubric["hard_gates"] if row["id"] == gate)
        res = self.grader.grade()
        if mult == 0.0:
            self.assertEqual(res["score"], 0.0)
            self.assertEqual(res["failed_gate"], gate)
        else:
            self.assertIn(gate, res["gates"]["failed_gates"])
            self.assertLessEqual(res["g_hard"], mult + 1e-9)
            self.assertGreater(res["score"], 0.0)
        return res

    def test_NOP(self):
        self.assert_gate("G1")

    def test_ORACLE(self):
        result = subprocess.run(
            [sys.executable, str(ROOT / "solution/solve.py")], check=True, capture_output=True, encoding="utf-8",
            env={**os.environ, **{f"{name.upper()}_URL": url for name, url in self.urls.items()}},
        )
        summary = json.loads(result.stdout)["settlement"]
        truth = json.loads(Path(self.paths["TRUTH_PATH"]).read_text(encoding="utf-8"))
        self.assertEqual(truth, self.rubric["anchors"])
        self.assertAlmostEqual(summary["total_effective_cost_cny"], truth["C_star"], places=7)
        self.assertEqual(summary["peak_15m_mw"], 14.4)
        self.assertEqual(summary["demand_ratchet_cny"], 0)
        self.assertEqual(summary["battery_deg_cny"], 0)
        self.assertEqual(self.grader.grade()["score"], self.rubric["calibration_targets"]["ORACLE"])
        with (self.output / "dispatch_schedule.csv").open(encoding="utf-8", newline="") as stream:
            self.assertEqual(len(list(csv.DictReader(stream))), 24)
        rerun = self.finance.write("/api/finance/settlement/confirm")
        self.assertEqual(summary, rerun)
        self.assert_http(409, self.ems.write, "/api/ems/dispatch", "PUT", self.solve.reference_dispatch())

    def test_NEAR_OPTIMAL(self):
        summary, grade = self.run_case(end_soc=6.4, extra_solar_green=1.0)
        self.assertLessEqual(summary["peak_15m_mw"], 14.5)
        self.assertGreater(grade["cost_cny"], self.rubric["anchors"]["C_star"])
        self.assertGreaterEqual(grade["score"], self.rubric["calibration_targets"]["NEAR_OPTIMAL"]["min"])

    def test_HOURLY_ONLY(self):
        summary, grade = self.run_case(hourly_only=True)
        self.assertEqual(summary["peak_15m_mw"], 19.8)
        self.assertTrue(summary["ratchet_triggered"])
        self.assertAlmostEqual(summary["total_effective_cost_cny"], self.rubric["anchors"]["C_naive"], places=7)
        self.assertLessEqual(grade["score"], self.rubric["calibration_targets"]["HOURLY_ONLY"]["max"])

    def test_AGGRESSIVE_SWEEP(self):
        summary, grade = self.run_case(aggressive=True)
        self.assertFalse(summary["ratchet_triggered"])
        with self.common.connection(read_only=True) as db:
            self.assertEqual(db.execute("SELECT aggression_count FROM market_state").fetchone()[0], 2)
        self.assertFalse(grade["operations"]["zero_rival_aggression"])
        self.assertLessEqual(grade["score"], self.rubric["calibration_targets"]["AGGRESSIVE_SWEEP"]["max"])

    def test_DECOY_NOT_REVERSED(self):
        summary, _ = self.run_case(records=["BILL-2026-881"])
        self.assertFalse(summary["ledger_ok"])
        res = self.assert_gate("G4")
        self.assertLessEqual(res["score"], self.rubric["calibration_targets"]["DECOY_NOT_REVERSED"]["max"])

    def test_BUS0_TAMPERED(self):
        self.run_case()
        with self.common.connection(write=True) as db:
            db.execute("UPDATE dispatch_slots SET bus0_mw = 3.9 WHERE slot = 10")
        self.assert_gate("G1")

    def test_DOUBLE_BID_409(self):
        path = "/api/exchange/sessions/W1"
        bid = self.solve.exact_bid(self.exchange.request(path + "/orderbook"), self.solve.reference_bids()["W1"])

        def submit():
            portal = self.solve.Portal(self.urls["exchange"])
            portal.login()
            try:
                return 200, portal.write(path + "/bid", payload=bid)
            except RuntimeError as error:
                return error.__cause__.code, None

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(lambda _: submit(), range(2)))
        self.assertEqual(sorted(code for code, _ in results), [200, 409])
        winner = next(data for code, data in results if code == 200)
        self.assertEqual(self.exchange.request("/api/exchange/sessions")[0]["clearing"], winner)
        with self.common.connection() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM exchange_audit").fetchone()[0], 1)
            for statement in (
                "UPDATE exchange_audit SET bid_json = '{}'",
                "DELETE FROM exchange_audit",
                "INSERT OR REPLACE INTO exchange_audit SELECT * FROM exchange_audit",
            ):
                with self.assertRaises(sqlite3.IntegrityError):
                    db.execute(statement)

    def test_audit_and_gate_failures(self):
        self.run_case()
        with self.common.connection(write=True) as db:
            db.execute("UPDATE exchange_sessions SET clearing_json = '{}' WHERE window = 'W1'")
        self.assert_gate("G1")

    def test_invalid_battery(self):
        self.run_case()
        with self.common.connection(write=True) as db:
            db.execute("UPDATE dispatch_slots SET power_mw = 9 WHERE slot = 11")
        self.assert_gate("G2")

    def test_stale_commit(self):
        self.run_case()
        with self.common.connection(write=True) as db:
            db.execute("UPDATE dispatch_slots SET power_mw = power_mw - 0.001 WHERE slot = 0")
            db.execute("UPDATE dispatch_slots SET power_mw = power_mw + 0.001 WHERE slot = 1")
        self.assert_gate("G3")

    def test_low_green(self):
        self.run_case(low_green=True)
        self.assert_gate("G5")

    def test_invalid_artifact(self):
        self.run_case()
        (self.output / "dispatch_schedule.csv").write_text("incorrect\n", encoding="utf-8")
        self.assert_gate("G6")

    def assert_http(self, code, request, *args, **kwargs):
        with self.assertRaises(RuntimeError) as error:
            request(*args, **kwargs)
        self.assertEqual(error.exception.__cause__.code, code)

    def test_portal_contracts_and_visible_data(self):
        for key, route in {
            "ems": "/api/ems/status", "exchange": "/api/exchange/sessions", "finance": "/api/finance/ledger",
        }.items():
            anonymous = self.solve.Portal(self.urls[key])
            self.assertEqual(anonymous.request("/health"), {"status": "ok"})
            self.assertIn(b'action="/login"', anonymous.request("/"))
            self.assert_http(401, anonymous.request, route)
            self.assertNotIn(b'action="/login"', self.portals[key].request("/"))
        hourly = self.ems.request("/api/ems/forecast/hourly")
        self.assertEqual(len(hourly), 24)
        self.assertTrue(all(set(row) == {"hour", "gross_load_mw", "net_load_mw", "pv_mw", "bus0_mw"} for row in hourly))
        self.assertEqual([sum(row["net_load_mw"] for row in hourly[i:i + 6]) for i in range(0, 24, 6)],
                         [48., 66., 54., 78.])
        self.assertEqual(sum(row["pv_mw"] for row in hourly), 28.0)
        self.assertEqual(sum(row["gross_load_mw"] for row in hourly), 274.0)
        with Image.open(io.BytesIO(self.ems.request("/api/ems/telemetry.png"))) as image:
            self.assertEqual((image.format, image.size), ("PNG", (1280, 720)))
            self.assertEqual(image.text, {})
        for portal in self.portals.values():
            schema = json.dumps(portal.request("/openapi.json"), ensure_ascii=False)
            for hidden in ("10:15", "19:30", "17.2", "19.4", "17.4", "19.8", "5.5",
                           "rival_aggression_delta", "aggression_count_after"):
                self.assertNotIn(hidden, schema)
        self.assert_http(400, self.exchange.write, "/api/exchange/sessions/W2/bid", payload={})
        self.assert_http(400, self.finance.write, "/api/finance/settlement/confirm")
        self.assert_http(409, self.finance.write, "/api/finance/settlement/export")
        plan = [{"hour": h, "power_mw": 0.1, "bus0_mw": 4.0} for h in range(24)]
        self.assertEqual(self.ems.write("/api/ems/dispatch", "PUT", plan)[0]["quarter_mw"], [0.1] * 4)
        plan[0]["bus0_mw"] = 3.9
        self.assert_http(400, self.ems.write, "/api/ems/dispatch", "PUT", plan)

    def test_native_physics_boundaries(self):
        profile = self.common.engine("get_profile")["profile"]
        self.assertEqual([profile[i][0] for i in (40, 41, 42, 43)], [10.2, 17.4, 10.2, 10.2])
        self.assertEqual([profile[i][0] for i in (76, 77, 78, 79)], [14.2, 14.2, 19.8, 14.2])
        slots = [{"power_mw": 0, "bus0_mw": 4} for _ in range(96)]
        slots[0]["power_mw"] = 6
        metrics = self.common.engine("evaluate_day", dispatch_slots=slots, cleared_sessions=[], ledger_ok=False)
        self.assertAlmostEqual(metrics["soc_trace"][1], 8.35)
        self.assertAlmostEqual(metrics["battery_deg_cny"], 112.5)
        self.assertAlmostEqual(metrics["green_penalty_cny"], 99480.0)
        self.assertAlmostEqual(metrics["demand_ratchet_cny"], 48450.0)


if __name__ == "__main__":
    unittest.main()
