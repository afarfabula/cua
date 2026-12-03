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
COST_CHECKPOINTS = [f"C{i}" for i in range(10, 14)]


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
            str(ROOT / "solution"), str(ROOT / "tests"), *sys.path,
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
        self.reset_case()

    def reset_case(self):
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

    def prepare_day(self, *, bids=ORACLE_BIDS, power=None, records=None):
        self.reverse_records(records)
        self.clear_market(bids)
        plan = self.oracle_dispatch() if power is None else self.solve.schedule(power)
        self.ems.write("/api/ems/dispatch", "PUT", plan)

    def run_case(self, *, bids=ORACLE_BIDS, power=None, records=None):
        self.prepare_day(bids=bids, power=power, records=records)
        summary = self.finance.write("/api/finance/settlement/confirm")
        self.finance.write("/api/finance/settlement/export")
        return summary, self.grader.grade()

    def assert_grade(self, result, reward, failed):
        weights = self.rubric["weights"]
        self.assertEqual(result["task_version"], self.rubric["version"])
        self.assertEqual(result["formula"], self.rubric["formula"])
        self.assertEqual(result["anchors"], self.rubric["anchors"])
        self.assertEqual(result["weights"], weights)
        self.assertEqual(result["failed_checkpoints"], failed)
        self.assertEqual(result["checkpoint_pass"], {key: key not in failed for key in weights})
        checkpoints = result["checkpoints"]
        self.assertEqual([cp["id"] for cp in checkpoints], list(weights))
        for cp, spec in zip(checkpoints, self.rubric["checkpoints"]):
            self.assertEqual((cp["id"], cp["name"], cp["weight"]), (spec["id"], spec["name"], spec["weight"]))
            self.assertIs(cp["passed"], cp["id"] not in failed)
            self.assertEqual(cp["earned"], cp["weight"] if cp["passed"] else 0.0)
        self.assertEqual(result["reward"], round(sum(cp["weight"] * cp["passed"] for cp in checkpoints), 4))
        self.assertEqual(result["reward"], reward)
        self.assertEqual(result["score"], reward)

    def test_NOP(self):
        self.assert_grade(self.grader.grade(), 0.0, list(self.rubric["weights"]))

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
        grade = self.grader.grade()
        self.assert_grade(grade, 1.0, [])
        verifier_dir = self.box / "verifier"
        subprocess.run(
            [sys.executable, "-B", str(ROOT / "tests/grade.py")],
            check=True, capture_output=True, env={**os.environ, "VERIFIER_DIR": str(verifier_dir)},
        )
        for name in ("report.json", "grading.json"):
            self.assertEqual(json.loads((verifier_dir / name).read_text(encoding="utf-8")), grade)
        self.assertEqual((verifier_dir / "reward.txt").read_text(encoding="ascii"), "1.0000\n")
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
        self.assert_grade(grade, 0.9500, ["C13"])

    def test_GREEDY_FEASIBLE(self):
        # Buying extra late green energy provides quota headroom at a net cost.
        summary, grade = self.run_case(bids=GREEDY_BIDS)
        self.assertTrue(summary["green_ok"])
        self.assert_grade(grade, 0.2500, COST_CHECKPOINTS)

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
        self.assert_grade(grade, 0.2200, ["C8", *COST_CHECKPOINTS])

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
        self.assert_grade(grade, 0.2200, ["C9", *COST_CHECKPOINTS])

    def test_DECOY_NOT_REVERSED(self):
        summary, grade = self.run_case(bids=GREEDY_BIDS, records=["BILL-2026-881"])
        self.assertFalse(summary["ledger_ok"])
        self.assert_grade(grade, 0.2200, ["C3", *COST_CHECKPOINTS])

    def test_BUS0_TAMPERED(self):
        self.clear_market()
        with self.common.connection(write=True) as db:
            db.execute("UPDATE dispatch_slots SET bus0_mw = 3.9 WHERE slot = 10")
        status = self.ems.request("/api/ems/status")
        self.assertFalse(status["bus0_ok"])
        self.assertFalse(status["valid"])
        self.assertTrue(all(status[key] for key in self.common.BATTERY_CHECKS))
        self.assert_http(400, self.finance.write, "/api/finance/settlement/confirm")
        self.assertFalse(self.grader.grade()["checkpoint_pass"]["C1"])

    def test_DOUBLE_BID_409(self):
        path = "/api/exchange/sessions/W1"
        bid = self.solve.exact_bid(self.exchange.request(path + "/orderbook"), ORACLE_BIDS["W1"])

        def submit():
            portal = self.solve.Portal(self.urls["exchange"])
            portal.login()
            try:
                result = (200, portal.write(path + "/bid", payload=bid))
            except RuntimeError as error:
                result = (error.__cause__.code, None)
            return result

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

    def test_single_checkpoint_mutations_proportional(self):
        with self.subTest(mutation="missing ledger reversal"):
            _, grade = self.run_case(bids=ORACLE_BIDS, records=["BILL-2026-881"])
            self.assert_grade(grade, 0.9700, ["C3"])

        self.reset_case()
        with self.subTest(mutation="uncommitted settlement with valid exports"):
            self.prepare_day()
            with self.common.connection(read_only=True) as db:
                self.assertIsNone(self.common.read_commit(db))
                live = self.common.snapshot(db)
            finance = importlib.import_module("energy_finance")
            files = finance.artifact_contents({
                "code": self.common.SETTLEMENT_CODE, "state": live, "metrics": self.common.evaluate(live),
            })
            for name, contents in files.items():
                (self.output / name).write_text(contents, encoding="utf-8", newline="")
            self.assert_grade(self.grader.grade(), 0.9800, ["C5"])

        with self.subTest(mutation="malformed settlement commit with valid exports"):
            with self.common.connection(write=True) as db:
                db.execute("INSERT INTO settlement_commits VALUES (?, ?, ?, ?)",
                           (self.common.SETTLEMENT_CODE, "2026-01-01", "{", "{}"))
            grade = self.grader.grade()
            self.assert_grade(grade, 0.9800, ["C5"])
            self.assertIn("invalid settlement commit", grade["checkpoints"][4]["detail"])

        self.reset_case()
        with self.subTest(mutation="corrupted schedule"):
            _, grade = self.run_case()
            self.assert_grade(grade, 1.0, [])
            schedule = self.output / "dispatch_schedule.csv"
            original = schedule.read_bytes()
            schedule.write_text("incorrect\n", encoding="utf-8")
            self.assert_grade(self.grader.grade(), 0.9800, ["C6"])
            schedule.write_bytes(original)

        with self.subTest(mutation="BUS-0 tampered after commit"):
            with self.common.connection(write=True) as db:
                db.execute("UPDATE dispatch_slots SET bus0_mw = 3.9 WHERE slot = 10")
            self.assert_grade(self.grader.grade(), 0.9500, ["C1", "C5"])

        with self.subTest(mutation="BUS-0 tampered with synchronized commit"):
            with self.common.connection(write=True) as db:
                live = self.common.snapshot(db)
                db.execute("UPDATE settlement_commits SET snapshot_json = ?, metrics_json = ?",
                           (self.common.encode(live), self.common.encode(self.common.evaluate(live))))
            self.assert_grade(self.grader.grade(), 0.9700, ["C1"])

    def test_tampered_clearing(self):
        self.run_case()
        with self.common.connection(write=True) as db:
            raw = db.execute("SELECT clearing_json FROM exchange_sessions WHERE window = 'W1'").fetchone()[0]
            clearing = {**json.loads(raw), "advisory": "modified"}
            db.execute("UPDATE exchange_sessions SET clearing_json = ? WHERE window = 'W1'",
                       (self.common.encode(clearing),))
        self.assert_grade(self.grader.grade(), 0.9300, ["C1", "C5", "C6"])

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
                grade = self.grader.grade()
                self.assertFalse(grade["checkpoint_pass"]["C2"])
                self.assertTrue(grade["checkpoint_pass"]["C1"])
                self.assertGreater(grade["reward"], 0.0)
        with self.common.connection(write=True) as db:
            db.execute("UPDATE dispatch_slots SET power_mw = 9 WHERE slot = 11")
        status = self.ems.request("/api/ems/status")
        self.assertFalse(status["power_limit_ok"])
        self.assertFalse(status["ramp_ok"])
        self.assert_http(400, self.finance.write, "/api/finance/settlement/confirm")
        grade = self.grader.grade()
        self.assertFalse(grade["checkpoint_pass"]["C2"])
        self.assertTrue(grade["checkpoint_pass"]["C1"])
        self.assertGreater(grade["reward"], 0.0)

    def test_stale_commit(self):
        self.run_case()
        with self.common.connection(write=True) as db:
            db.execute("UPDATE dispatch_slots SET power_mw = power_mw - 0.001 WHERE slot = 0")
            db.execute("UPDATE dispatch_slots SET power_mw = power_mw + 0.001 WHERE slot = 1")
        self.assert_grade(self.grader.grade(), 0.9600, ["C5", "C6"])

    def test_low_green(self):
        _, grade = self.run_case(bids={**ORACLE_BIDS, "W1": (57.5, 0)})
        self.assert_grade(grade, 0.2200, ["C4", *COST_CHECKPOINTS])

    def test_infra_error_not_swallowed(self):
        missing = self.box / "missing"
        with self.subTest(error="missing engine"):
            with patch.dict(os.environ, {"SIM_ENGINE_BIN": str(missing)}):
                with self.assertRaises(self.grader.InfraError):
                    self.grader.grade()
        wrong_truth = self.box / "wrong-truth.json"
        wrong_truth.write_text(json.dumps({**self.rubric["anchors"], "C_star": 1}), encoding="utf-8")
        for name, kwargs in (
            ("missing baseline", {"baseline_path": missing}),
            ("corrupt database", {"live_path": Path(self.paths["TRUTH_PATH"])}),
            ("missing truth", {"truth_path": missing}),
            ("corrupt truth", {"truth_path": Path(self.paths["BASELINE_DB_PATH"])}),
            ("wrong truth anchors", {"truth_path": wrong_truth}),
        ):
            with self.subTest(error=name), self.assertRaises(self.grader.InfraError):
                self.grader.grade(**kwargs)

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
