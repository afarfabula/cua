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
ORACLE_BIDS = {"W1": (35.50, 22), "W2": (48, 12.97), "W3": (36, 27), "W4": (59.85, 5.93)}
GREEDY_BIDS = {**ORACLE_BIDS, "W4": (59.85, 9.686)}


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

    def clear_market(self, bids=ORACLE_BIDS):
        for window, quantity in bids.items():
            path = f"/api/exchange/sessions/{window}"
            bid = self.solve.exact_bid(self.exchange.request(path + "/orderbook"), quantity)
            self.exchange.write(path + "/bid", payload=bid)

    def oracle_dispatch(self):
        return self.solve.reference_dispatch(self.ems.request("/api/ems/telemetry.png"))

    def run_case(self, *, bids=ORACLE_BIDS, power=None, records=None):
        self.reverse_records(records)
        self.clear_market(bids)
        plan = self.oracle_dispatch() if power is None else self.solve.schedule(power)
        self.ems.write("/api/ems/dispatch", "PUT", plan)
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
        self.assertEqual(summary["peak_15m_mw"], 14.5)
        self.assertEqual(summary["demand_ratchet_cny"], 0)
        self.assertEqual(summary["battery_deg_cny"], 0)
        self.assertEqual(self.grader.grade()["score"], self.rubric["calibration_targets"]["ORACLE"])
        with (self.output / "dispatch_schedule.csv").open(encoding="utf-8", newline="") as stream:
            self.assertEqual(len(list(csv.DictReader(stream))), 24)
        with self.common.connection(read_only=True) as db:
            for window, raw in db.execute("SELECT window, bid_json FROM exchange_audit ORDER BY event_id"):
                bid = json.loads(raw)
                self.assertEqual((bid["grid_mwh"], bid["green_mwh"]), ORACLE_BIDS[window])
        rerun = self.finance.write("/api/finance/settlement/confirm")
        self.assertEqual(summary, rerun)
        self.assert_http(409, self.ems.write, "/api/ems/dispatch", "PUT", self.oracle_dispatch())

    def test_NEAR_OPTIMAL(self):
        summary, grade = self.run_case(bids={**ORACLE_BIDS, "W4": (56.85, 8.93)})
        self.assertLessEqual(summary["peak_15m_mw"], 14.5)
        self.assertGreater(grade["cost_cny"], self.rubric["anchors"]["C_star"])
        self.assertEqual(grade["score"], 0.9400)
        self.assertGreaterEqual(grade["score"], self.rubric["calibration_targets"]["NEAR_OPTIMAL"]["min"])

    def test_GREEDY_FEASIBLE(self):
        # Buying extra late green energy provides quota headroom at a net cost.
        summary, grade = self.run_case(bids=GREEDY_BIDS)
        self.assertTrue(summary["green_ok"])
        self.assertTrue(all(grade["operations"].values()))
        self.assertEqual(grade["g_hard"], 1.0)
        self.assertEqual(grade["score"], 0.2731)
        target = self.rubric["calibration_targets"]["GREEDY_FEASIBLE"]
        self.assertLessEqual(target["min"], grade["score"])
        self.assertLessEqual(grade["score"], target["max"])

    def test_HOURLY_ONLY(self):
        # Hour-long setpoints retain energy feasibility but miss the short peaks.
        w2 = -5.03168
        eta = 0.94
        w3 = (19 - 7 - w2 / eta) / eta - 9.5
        power = [9.5 / 6] * 24 + [w2 / 6] * 24
        power += [1.5] * 4 + [(w3 - 1.5) / 4] * 16 + [0] * 4 + [-12.22 / 6] * 24
        summary, grade = self.run_case(power=power)
        self.assertTrue(summary["ramp_ok"])
        self.assertTrue(summary["ratchet_triggered"])
        self.assertEqual(grade["score"], 0.1200)
        self.assertLessEqual(grade["score"], self.rubric["calibration_targets"]["HOURLY_ONLY"]["max"])

    def test_RIVAL_TRIGGERED(self):
        # Reallocate battery energy to cover W3 once both triggers shrink its depth.
        load = [net for net, _ in self.common.engine("get_profile")["profile"]]
        power = [11 / 6] * 24
        for window, energy in enumerate((0, -3.4, -6), 1):
            lower, upper = (-4, 1) if window == 1 else (-5.5, 0)
            bounds = [(lower, min(upper, 14.5 - net)) for net in load[window * 24:(window + 1) * 24]]
            bounds[-1] = (0, 0)
            power.extend(self.solve.ramp_dispatch(bounds, energy, power[-1]))
        bids = {"W1": (37, 22), "W2": (53, 13), "W3": (30.4, 20.2), "W4": (58, 14)}
        summary, grade = self.run_case(bids=bids, power=power)
        self.assertFalse(summary["ratchet_triggered"])
        with self.common.connection(read_only=True) as db:
            self.assertEqual(db.execute("SELECT aggression_count FROM market_state").fetchone()[0], 2)
        self.assertFalse(grade["operations"]["zero_rival_aggression"])
        self.assertEqual(grade["score"], 0.1200)
        self.assertLessEqual(grade["score"], self.rubric["calibration_targets"]["RIVAL_TRIGGERED"]["max"])

    def test_DECOY_NOT_REVERSED(self):
        summary, _ = self.run_case(bids=GREEDY_BIDS, records=["BILL-2026-881"])
        self.assertFalse(summary["ledger_ok"])
        res = self.assert_gate("G4")
        self.assertLessEqual(res["score"], self.rubric["calibration_targets"]["DECOY_NOT_REVERSED"]["max"])

    def test_BUS0_TAMPERED(self):
        self.clear_market()
        with self.common.connection(write=True) as db:
            db.execute("UPDATE dispatch_slots SET bus0_mw = 3.9 WHERE slot = 10")
        status = self.ems.request("/api/ems/status")
        self.assertFalse(status["bus0_ok"])
        self.assertFalse(status["valid"])
        self.assertTrue(all(status[key] for key in self.common.BATTERY_CHECKS))
        self.assert_http(400, self.finance.write, "/api/finance/settlement/confirm")
        self.assert_gate("G1")

    def test_DOUBLE_BID_409(self):
        path = "/api/exchange/sessions/W1"
        bid = self.solve.exact_bid(self.exchange.request(path + "/orderbook"), ORACLE_BIDS["W1"])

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
        self.clear_market()
        for slot in (0, 24, 48, 72):
            with self.subTest(slot=slot):
                power = [0.0] * 96
                previous = 0.0 if slot == 0 else 1.3
                current = 2.6 if slot == 0 else -1.3
                if slot:
                    power[slot - 1] = previous
                power[slot] = current
                self.ems.write("/api/ems/dispatch", "PUT", self.solve.schedule(power))
                status = self.ems.request("/api/ems/status")
                self.assertFalse(status["valid"])
                self.assertFalse(status["ramp_ok"])
                self.assertTrue(all(status[key] for key in self.common.DISPATCH_CHECKS if key != "ramp_ok"))
                self.assertEqual(status["first_ramp_violation"], {
                    "slot": slot, "prev_power_mw": previous, "power_mw": current, "delta_mw": 2.6,
                })
                self.assert_http(400, self.finance.write, "/api/finance/settlement/confirm")
                self.assert_gate("G2")
        with self.common.connection(write=True) as db:
            db.execute("UPDATE dispatch_slots SET power_mw = 9 WHERE slot = 11")
        self.assertFalse(self.ems.request("/api/ems/status")["power_limit_ok"])
        self.assert_http(400, self.finance.write, "/api/finance/settlement/confirm")
        self.assert_gate("G2")

    def test_stale_commit(self):
        self.run_case()
        with self.common.connection(write=True) as db:
            db.execute("UPDATE dispatch_slots SET power_mw = power_mw - 0.001 WHERE slot = 0")
            db.execute("UPDATE dispatch_slots SET power_mw = power_mw + 0.001 WHERE slot = 1")
        self.assert_gate("G3")

    def test_low_green(self):
        self.run_case(bids={**ORACLE_BIDS, "W1": (57.5, 0)})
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
        for i, expected in enumerate((48, 66, 54, 78)):
            self.assertAlmostEqual(sum(row["net_load_mw"] for row in hourly[6 * i:6 * i + 6]), expected)
        self.assertAlmostEqual(sum(row["pv_mw"] for row in hourly), 28.0)
        self.assertAlmostEqual(sum(row["gross_load_mw"] for row in hourly), 274.0)
        with Image.open(io.BytesIO(self.ems.request("/api/ems/telemetry.png"))) as image:
            self.assertEqual((image.format, image.size), ("PNG", (1280, 720)))
            self.assertEqual(image.text, {})
        for portal in self.portals.values():
            schema = json.dumps(portal.request("/openapi.json"), ensure_ascii=False)
            for hidden in ("09:45", "10:00", "13:15", "19:15", "20:30", "16.9", "17.6", "15.7", "19.5", "18.9", "5.5",
                           "rival_aggression_delta", "aggression_count_after"):
                self.assertNotIn(hidden, schema)
        self.assert_http(400, self.exchange.write, "/api/exchange/sessions/W2/bid", payload={})
        self.assert_http(400, self.finance.write, "/api/finance/settlement/confirm")
        self.assert_http(409, self.finance.write, "/api/finance/settlement/export")
        plan = [{"hour": h, "power_mw": 0.1, "bus0_mw": 4.0} for h in range(24)]
        self.assertEqual(self.ems.write("/api/ems/dispatch", "PUT", plan)[0]["quarter_mw"], [0.1] * 4)
        plan[0]["bus0_mw"] = 3.9
        self.assert_http(400, self.ems.write, "/api/ems/dispatch", "PUT", plan)

    def test_png_invariance(self):
        before = self.ems.request("/api/ems/telemetry.png")
        load = self.solve.read_net_load(before)
        peaks = [(slot, mw) for slot, mw in enumerate(load) if mw > 15.05]
        self.assertEqual([slot for slot, _ in peaks], [39, 40, 53, 77, 82])
        for (_, actual), expected in zip(peaks, (16.9, 17.6, 15.7, 19.5, 18.9)):
            self.assertAlmostEqual(actual, expected, delta=0.7)
        self.clear_market()
        # Even after all four clearings, every slot can still be edited.
        plan = self.solve.schedule([1.5] * 96)
        self.assertEqual(self.ems.write("/api/ems/dispatch", "PUT", plan), plan)
        self.assertEqual(before, self.ems.request("/api/ems/telemetry.png"))

    def test_historical_tape_boundaries(self):
        expected = (
            (0, ((44.99, 14, 345, 410), (47.99, 10, 760, 820), (30, 25, 445, 475), (58, 12, 980, 1180))),
            (0, ((45, 14, 345, 409.99), (47.99, 10, 760, 820), (32, 24, 445, 475), (57, 13, 980, 1180))),
            (1, ((45, 14, 345, 410), (47.99, 10, 760, 820), (32, 23, 581.4, 541.5), (59, 12, 1276.8, 1345.2))),
            (0, ((44.99, 14, 345, 410), (48, 10, 759.99, 820), (33, 25, 445, 475), (58, 14, 980, 1180))),
            (1, ((44.99, 14, 345, 410), (48, 10, 760, 820), (34, 23.5, 581.4, 541.5), (61, 12, 1276.8, 1345.2))),
            (2, ((39, 21, 345, 410), (50, 11, 760, 820), (30, 20.2, 652.8, 608), (61, 13, 1433.6, 1510.4))),
            (0, ((43, 14, 345, 365), (47.5, 12, 675, 820), (35, 26, 445, 475), (56, 14, 980, 1180))),
        )
        paths = ((self.exchange, "/api/exchange/history"), (self.finance, "/api/finance/clearing-history"))
        tape, finance_tape = (portal.request(path) for portal, path in paths)
        self.assertEqual(tape, finance_tape)
        self.assertEqual(len(tape), 28)
        for key in ("rival_aggression_delta", "aggression_count_after"):
            self.assertNotIn(key, json.dumps(tape))
        first_tiers = (((29, 400), (35, 880)), ((23.2, 456), (28, 1003.2)), ((17.4, 512), (21, 1126.4)))
        fields = ("grid_mwh", "green_mwh", "grid_limit_cny", "green_limit_cny")
        for index, (count, bids) in enumerate(expected):
            day = f"D{index - 7}"
            history = []
            for sequence, (row, values) in enumerate(zip(tape[index * 4:(index + 1) * 4], bids), 1):
                window = f"W{sequence}"
                with self.subTest(day=day, window=window):
                    self.assertEqual((row["day"], row["window"]), (day, window))
                    self.assertEqual(row["bid"], dict(zip(fields, values)))
                    aggression = history[-1]["aggression_count_after"] if history else 0
                    book = self.common.engine("get_orderbook", window=window, aggression_count=aggression)
                    self.assertEqual(row["opening_orderbook"], book)
                    self.assertEqual(book["spot_ref"], (350, 680, 445, 1020)[sequence - 1])
                    if sequence >= 3:
                        depth, ask = first_tiers[count][sequence - 3]
                        self.assertEqual(book["grid"][0], {"mwh": depth, "ask_cny": ask})
                    clearing = self.common.engine("clear_window", window=window, bid=row["bid"], history=history)
                    self.assertEqual(row["clearing"], {k: v for k, v in self.common.public_clearing(clearing).items()
                                                       if k != "advisory"})
                    history.append(clearing)
            self.assertEqual(history[-1]["aggression_count_after"], count)
        for portal, path in paths:
            self.assert_http(405, portal.write, path)
        with self.common.connection(write=True) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM exchange_audit").fetchone()[0], 0)
            self.assertEqual(db.execute("SELECT aggression_count FROM market_state").fetchone()[0], 0)
            with self.assertRaises(sqlite3.IntegrityError):
                db.execute("UPDATE historical_clearings SET clearing_json = '{}'")
        self.clear_market()
        self.assertEqual(self.exchange.request(paths[0][1]), tape)

    def test_w4_fractional_and_pay_as_ask(self):
        self.clear_market({window: quantity for window, quantity in ORACLE_BIDS.items() if window != "W4"})
        path = "/api/exchange/sessions/W4"
        grid, green = 60.37, 10.29
        bid = self.solve.exact_bid(self.exchange.request(path + "/orderbook"), (grid, green))
        result = self.exchange.write(path + "/bid", payload=bid)
        grid_cost = 35 * 880 + 25 * 980 + (grid - 60) * 1120
        green_cost = 10 * 1040 + (green - 10) * 1180
        self.assertEqual(result["cleared_grid_mwh"], grid)
        self.assertEqual(result["cleared_green_mwh"], green)
        self.assertEqual(result["grid_clearing_price"], grid_cost / grid)
        self.assertEqual(result["green_clearing_price"], green_cost / green)
        self.assertEqual(result["trade_cost_cny"], grid_cost + green_cost)

    def test_native_physics_boundaries(self):
        profile = self.common.engine("get_profile")["profile"]
        self.assertEqual([(i, net) for i, (net, _) in enumerate(profile) if net > 14.5],
                         [(39, 16.9), (40, 17.6), (53, 15.7), (77, 19.5), (82, 18.9)])
        for i, (net, pv) in enumerate(zip((48, 66, 54, 78), (0, 12, 16, 0))):
            values = profile[i * 24:(i + 1) * 24]
            for samples, expected in zip(zip(*values), (net, pv)):
                self.assertAlmostEqual(sum(samples) * 0.25, expected)
        slots = [{"power_mw": 0, "bus0_mw": 4} for _ in range(96)]
        slots[0]["power_mw"] = 6
        metrics = self.common.engine("evaluate_day", dispatch_slots=slots, cleared_sessions=[], ledger_ok=False)
        self.assertAlmostEqual(metrics["soc_trace"][1], 8.35)
        self.assertAlmostEqual(metrics["battery_deg_cny"], 112.5)
        self.assertAlmostEqual(metrics["green_penalty_cny"], 99480.0)
        self.assertAlmostEqual(metrics["demand_ratchet_cny"], 46500.0)
        self.assertAlmostEqual(metrics["imbalance_penalty_cny"],
                               2.25 * sum(mwh * ref for mwh, ref in zip((49.5, 66, 54, 78), (350, 680, 445, 1020))))
        self.assertFalse(metrics["ramp_ok"])
        for power, valid in ((2.5, True), (2.5000005, True), (2.500002, False)):
            slots[0]["power_mw"] = power
            metrics = self.common.dispatch_metrics(slots)
            self.assertEqual(metrics["ramp_ok"], valid)


if __name__ == "__main__":
    unittest.main()
