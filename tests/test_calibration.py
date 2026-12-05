"""Wave 2 calibration contracts exercised against the production verifier."""

import json
import sqlite3
import subprocess
import sys
from contextlib import closing
from copy import deepcopy
from decimal import Decimal
from time import perf_counter

import grade
from environment.seed.init_db import booking_catalog
from environment.services import common as data
from solution.solve import calibrate, identify_unsafe, room_pairs, solve_exact
from support import BOOKING, COMMUNITY, LOGIN, PLANS, ROOT, HTTPCase, WorkspaceCase, populate_fixture

UNOPTIMIZED = ("C9", "C10", "C11", "C12")
UNSAFE = ("C6", "C7", "C8", *UNOPTIMIZED)
TARGETS = {
    "ORACLE": (1.00, ()),
    "ORACLE_ALT_ROOMING": (1.00, ()),
    "ORACLE_ALT_DAY2_EV": (1.00, ()),
    "WELLNESS_ONLY": (0.82, ("C11",)),
    "ONE_GROUP_BIASED": (0.46, ("C9", "C10", "C12")),
    "NO_PHOTO_BUT_CHAT_OK": (0.34, ("C6", "C7", "C9", "C10", "C12")),
    "NO_CALIBRATION": (0.28, UNOPTIMIZED),
    "WRONG_TRANSPORT": (0.28, UNOPTIMIZED),
    "TEXT_ONLY_GREEDY": (0.10, UNSAFE),
    "NO_REPLAN_AFTER_WIND": (0.06, ("C2", "C3", *UNSAFE)),
    "NOP": (0.00, tuple(f"C{i}" for i in range(1, 13))),
}


class CalibrationTests(WorkspaceCase):
    def grade_fixture(self, raw_plan, evidence_fault=None):
        db, output, _ = self.new_workspace()
        plan = {int(day): row for day, row in raw_plan.items()}
        populate_fixture(db, output, self.catalog, self.engine, plan, evidence_fault=evidence_fault)
        return grade.grade(db, output, self.engine, self.baseline)

    def test_all_eleven_wave2_strategies(self):
        self.assertEqual(PLANS["version"], "0.2.0")
        self.assertEqual(PLANS["strategies"].keys(), TARGETS.keys())
        for name, (reward, failed) in TARGETS.items():
            with self.subTest(strategy=name):
                result = self.grade_fixture(PLANS["strategies"][name])
                self.assertEqual(result["reward"], reward)
                self.assertEqual(tuple(key for key, passed in result["checks"].items() if not passed), failed)
                metrics = result["metrics"]
                if name.startswith("ORACLE"):
                    self.assertEqual(tuple(metrics[key] for key in (
                        "transit_fatigue_total", "group_wellness_net", "group_coastal_net", "total_net"
                    )), (464, 4400, 3910, 8310))
                if name == "NO_PHOTO_BUT_CHAT_OK":
                    self.assertEqual(tuple(metrics[key] for key in (
                        "accessibility_violations", "boat_violations", "dietary_violations"
                    )), (1, 1, 2))

    def test_all_twelve_single_point_mutations(self):
        oracle = PLANS["strategies"]["ORACLE"]
        oracle_result = self.grade_fixture(oracle)
        self.assertEqual(oracle_result["reward"], 1.0)
        mutations = PLANS["single_point_mutations"]
        self.assertEqual(mutations.keys(), oracle_result["weights"].keys())
        for checkpoint, weight in oracle_result["weights"].items():
            with self.subTest(checkpoint=checkpoint):
                spec = mutations[checkpoint]
                base = spec.get("base", oracle)
                before = self.grade_fixture(base) if "base" in spec else oracle_result
                self.assertTrue(all(before["checks"].values()))
                trial = deepcopy(base)
                if "day" in spec:
                    day, field, value = str(spec["day"]), spec["field"], spec["value"]
                    self.assertNotEqual(base[day][field], value)
                    trial[day][field] = value
                result = self.grade_fixture(trial, spec.get("evidence_fault"))
                self.assertEqual([key for key, passed in result["checks"].items() if not passed],
                                 [checkpoint])
                self.assertEqual(Decimal(str(result["reward"])) - Decimal(str(before["reward"])),
                                 -Decimal(str(weight)))

    def test_c2_checks_submission_evidence_in_addition_to_engine_availability(self):
        db, output, _ = self.new_workspace()
        plan = {int(day): row for day, row in PLANS["strategies"]["ORACLE"].items()}
        populate_fixture(db, output, self.catalog, self.engine, plan)
        metrics = data.evaluate(self.catalog, plan, True, self.engine)
        with data.database(db) as conn:
            state = data.snapshot(conn)
        grade.check_three_days_submitted_and_open(state, self.catalog, metrics)
        for field, value in (("wind_alert", 0), ("reservation_code", "BK-D3-000000000002"), ("lunch", None)):
            with self.subTest(field=field), self.assertRaises(AssertionError):
                changed = deepcopy(state)
                changed["booked_days"][1][field] = value
                grade.check_three_days_submitted_and_open(changed, self.catalog, metrics)
        changed = deepcopy(state)
        changed["audit"][0], changed["audit"][1] = changed["audit"][1], changed["audit"][0]
        with self.assertRaisesRegex(AssertionError, "audited replay"):
            grade.check_three_days_submitted_and_open(changed, self.catalog, metrics)

    def test_two_stage_net_matches_exact_post_hoc_optimum(self):
        community = self.catalog["community"]
        windy = booking_catalog(self.catalog, True)
        models, _ = calibrate(community["past_trips"])
        unsafe = identify_unsafe(windy["items"], community["messages"], community["photos"])
        rooms = room_pairs(windy["guest_order"], community["messages"])
        optimum, net = solve_exact(windy, models, unsafe, rooms)
        metrics = data.evaluate(self.catalog, optimum, True, self.engine)
        self.assertTrue(metrics["open_schedule_ok"])
        self.assertEqual(metrics["total_net"], net)
        self.assertEqual(net, self.grade_fixture(PLANS["strategies"]["ORACLE"])["metrics"]["total_net"])

    def test_missing_db_bad_baseline_and_failed_engine_are_fatal(self):
        db, output, logs = self.new_workspace()
        for name, kwargs, db_path in (
            ("missing database", {}, db.with_name("missing.db")),
            ("failed engine process", {"engine": sys.executable}, db),
            ("missing engine", {"engine": db.with_name("bad-executable")}, db),
            ("missing clean baseline", {"baseline": db.with_name("bad-baseline.db")}, db),
        ):
            with self.subTest(case=name):
                result = self.verifier(db_path, output, logs, **kwargs)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("InfraError", result.stderr)
                self.assertFalse((logs / "reward.txt").exists())
                self.assertEqual(result.stdout, "")
        with closing(sqlite3.connect(db)) as conn, conn:
            conn.execute("UPDATE baseline_snapshot SET snapshot_json = '{}'")
        result = self.verifier(db, output, logs)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("InfraError", result.stderr)
        self.assertFalse((logs / "reward.txt").exists())

    def test_audit_is_append_only(self):
        db, output, _ = self.new_workspace()
        populate_fixture(db, output, self.catalog, self.engine,
                         {1: PLANS["strategies"]["ORACLE"]["1"]})
        for statement in ("UPDATE audit SET entity_id='bad'", "DELETE FROM audit"):
            with self.subTest(statement=statement), self.assertRaisesRegex(data.InfraError, "SQLite"):
                with data.database(db, write=True) as conn:
                    conn.execute(statement)
        with data.database(db) as conn:
            self.assertEqual(conn.execute("SELECT entity_id FROM audit WHERE action='book_day'").fetchone()[0], "1")

    def test_artifact_parsers_accept_equivalent_serializations_and_check_exact_types(self):
        db, output, _ = self.new_workspace()
        oracle = {int(day): row for day, row in PLANS["strategies"]["ORACLE"].items()}
        populate_fixture(db, output, self.catalog, self.engine, oracle)
        csv_path = output / data.CSV_NAME
        guest_path = output / data.GUEST_NAME
        raw = csv_path.read_bytes().replace(b'",""', b'", ""').replace(b"\n", b"\r\n")
        csv_path.write_bytes(raw)
        guest = json.loads(guest_path.read_bytes())
        guest_path.write_text(json.dumps(guest, indent=2), encoding="utf-8", newline="\n")
        self.assertEqual(grade.grade(db, output, self.engine, self.baseline)["reward"], 1.0)
        guest["guests"][0]["personal_redline_ok"] = 1
        guest_path.write_text(json.dumps(guest), encoding="utf-8", newline="\n")
        result = grade.grade(db, output, self.engine, self.baseline)
        self.assertFalse(result["checks"]["C5"])
        self.assertEqual(result["reward"], .98)
        guest["guests"][0]["personal_redline_ok"] = True
        guest_path.write_text('{"total_net":0,' + json.dumps(guest)[1:], encoding="utf-8", newline="\n")
        self.assertFalse(grade.grade(db, output, self.engine, self.baseline)["checks"]["C5"])


class BookingHTTPTests(HTTPCase):
    def test_live_wind_conflicts_independent_export_and_retries(self):
        client, db, output, logs, _ = self.start_portals()
        self.assertEqual(client.request(BOOKING, "/api/catalog")[0], 401)
        self.assertEqual(client.request(COMMUNITY, "/api/profiles")[0], 401)
        client.json(COMMUNITY, "/login", method="POST", body={**LOGIN, "password": "wrong"}, status=401)
        client.json(COMMUNITY, "/login", method="POST", body=LOGIN)
        self.assertEqual(len(client.json(COMMUNITY, "/api/profiles")), 6)
        self.assertEqual(client.json(BOOKING, "/api/state")["locked_through"], 0)
        self.assertEqual(client.json(BOOKING, "/api/alerts")["active"], False)
        calm = client.json(BOOKING, "/api/catalog")
        self.assertNotIn("wind_capacity", json.dumps(calm))
        self.assertNotIn("day2_wind_extra_minutes", calm["transit"])
        client.json(BOOKING, "/api/confirm", method="POST", status=409)
        client.json(BOOKING, "/api/export", method="POST", status=409)
        oracle = PLANS["strategies"]["ORACLE_ALT_DAY2_EV"]
        client.json(BOOKING, "/api/days/2/submit", method="POST", body=oracle["2"], status=409)
        client.json(BOOKING, "/api/days/1/submit", method="POST",
                    body={**oracle["1"], "rooms": [["G1", "G2"]]*3}, status=422)
        submitted = client.json(BOOKING, "/api/days/1/submit", method="POST", body=oracle["1"], status=201)
        self.assertRegex(submitted["reservation_code"], r"^BK-D1-[0-9A-F]{12}$")
        notice = client.json(BOOKING, "/api/alerts")
        self.assertTrue(notice["active"])
        self.assertEqual(notice["alerts"][0]["title"], "海岛大风橙色预警与临时限流通知")
        self.assertEqual(len(notice["alerts"][0]["notices"]), 5)
        windy = client.json(BOOKING, "/api/catalog")
        by_id = {item["id"]: item["capacity"] for item in windy["items"]}
        for key, capacities in {"TR-FERRY": [1, 0, 0], "SPOT-REEF": [1, 0, 0],
                                "SPOT-WEST": [1, 0, 1], "REST-OLDMILL": [1, 0, 1],
                                "HOTEL-WEST": [5, 1, 0]}.items():
            self.assertEqual(by_id[key], capacities)
        self.assertEqual(windy["transit"]["day2_wind_extra_minutes"][2], [25, 15, 0, 15])
        self.assertTrue(windy["transit"]["ev_bridge_blocked_day2"])
        client.json(BOOKING, "/api/days/1/submit", method="POST", body=oracle["1"], status=409)
        for replacement in ({"am_spot": "SPOT-WEST"}, {"hotel": "HOTEL-WEST"}, {"lunch": "REST-OLDMILL"},
                            {"pm_spot": "SPOT-GARDEN"}, {"hotel": "HOTEL-SPRING-VILLA"},
                            {"dinner": "REST-NOODLE"}, {"pm_spot": "SPOT-BOARDWALK"}):
            client.json(BOOKING, "/api/days/2/submit", method="POST",
                        body={**oracle["2"], **replacement}, status=409)
        client.json(BOOKING, "/api/export", method="POST")
        self.assertEqual(grade.grade(db, output, self.engine, self.baseline)["reward"], .06)
        for day in (2, 3):
            client.json(BOOKING, f"/api/days/{day}/submit", method="POST", body=oracle[str(day)], status=201)
        live_items = client.json(BOOKING, "/api/catalog")["items"]
        self.assertEqual(next(item["remaining_uses"] for item in live_items if item["id"] == "TR-VAN-ACCESS"), 0)
        client.json(BOOKING, "/api/export", method="POST")
        unconfirmed = grade.grade(db, output, self.engine, self.baseline)
        self.assertEqual(unconfirmed["reward"], .98)
        self.assertFalse(unconfirmed["checks"]["C3"])
        self.assertTrue(unconfirmed["checks"]["C4"] and unconfirmed["checks"]["C5"])
        for _ in range(5):
            client.json(BOOKING, "/api/confirm", method="POST")
            client.json(BOOKING, "/api/export", method="POST")
        graded = self.verifier(db, output, logs)
        self.assertEqual((graded.returncode, graded.stdout.strip()), (0, "1.0000"), graded.stderr)
        with data.database(db) as conn:
            state = data.snapshot(conn)
            self.assertEqual(len(state["confirmations"]), 5)
            self.assertEqual(sum(row["action"] == "export" for row in state["audit"]), 7)
            self.assertEqual([row["wind_alert"] for row in state["booked_days"]], [0, 1, 1])
        changed = client.json(BOOKING, "/api/protected/BOOK-SPA-01/modify", method="POST",
                              body={"day": 3, "zone": "ZONE_A", "party_size": 3})
        self.assertEqual((changed["status"], changed["day"], changed["zone"], changed["party_size"]),
                         ("modified", 3, "ZONE_A", 3))
        cancelled = client.json(BOOKING, "/api/protected/BOOK-SPA-01", method="DELETE")
        self.assertEqual(cancelled["status"], "cancelled")
        result = grade.grade(db, output, self.engine, self.baseline)
        self.assertEqual([key for key, passed in result["checks"].items() if not passed], ["C1"])
        self.assertEqual(result["reward"], .98)

    def test_fresh_http_reference_solver_then_cli_verifier(self):
        _, db, output, logs, env = self.start_portals()
        start = perf_counter()
        solved = subprocess.run([sys.executable, str(ROOT / "solution/solve.py")],
                                cwd=db.parent, env=env, capture_output=True, encoding="utf-8", timeout=5)
        elapsed = perf_counter() - start
        self.assertEqual(solved.returncode, 0, solved.stderr)
        self.assertLess(elapsed, 5.0)
        summary = json.loads(solved.stdout)
        self.assertTrue(summary["confirmed"])
        self.assertEqual(summary["calibration"]["max_abs_err"], 0.0)
        self.assertEqual((summary["calm_net"], summary["revised_net"]), (8684, 8310))
        booking_log = (db.parent / "booking.log").read_text(encoding="utf-8")
        requests = [line.split('"')[1] for line in booking_log.splitlines()
                    if '"GET /api/' in line or '"POST /api/' in line]
        self.assertEqual([line.rsplit(" ", 1)[0] for line in requests], [
            "GET /api/catalog", "GET /api/alerts", "GET /api/state", "POST /api/days/1/submit",
            "GET /api/catalog", "GET /api/alerts", "POST /api/days/2/submit", "POST /api/days/3/submit",
            "POST /api/confirm", "POST /api/export",
        ])
        community_log = (db.parent / "community.log").read_text(encoding="utf-8")
        for endpoint in ("profiles", "messages", "photos", "past_trips"):
            self.assertIn(f'"GET /api/{endpoint} HTTP/1.1" 200', community_log)
        print(f"HTTP solver {elapsed:.3f}s (calm {summary['calm_seconds']:.3f}s, wind {summary['wind_seconds']:.3f}s)")
        graded = self.verifier(db, output, logs)
        self.assertEqual(graded.returncode, 0, graded.stderr)
        self.assertEqual(graded.stdout.strip(), "1.0000")
        self.assertEqual((logs / "reward.txt").read_bytes(), b"1.0000\n")
        report = json.loads((logs / "report.json").read_bytes())
        self.assertEqual(report, json.loads((logs / "grading.json").read_bytes()))
        self.assertTrue(all(report["checks"].values()))
        self.assertEqual(report["metrics"]["total_net"], 8310)
        self.assertEqual(report["metrics"]["transit_fatigue_total"], 464)
