"""Wave 2 calibration contracts exercised against the production verifier."""

import json
import sqlite3
import subprocess
import sys
from contextlib import closing
from copy import deepcopy
from decimal import Decimal
from time import perf_counter
from unittest.mock import patch

import grade
from environment.services import common as data
from solution.solve import read_rival_history
from support import BOOKING, COMMUNITY, LOGIN, PLANS, ROOT, HTTPCase, WorkspaceCase, populate_fixture

UNOPTIMIZED = ("C9", "C10", "C11", "C12")
METRIC_KEYS = ("transit_fatigue_total", "group_wellness_net", "group_coastal_net", "total_net")
TARGETS = {
    "STRATEGIC_ORACLE_3POLL": (1.00, (), (388, 4312, 3940, 8252)),
    "STRATEGIC_ORACLE_4POLL": (1.00, (), (406, 4303, 3931, 8234)),
    "STRATEGIC_ORACLE_ALT_ROOMING": (1.00, (), (388, 4312, 3940, 8252)),
    "STRATEGIC_ORACLE_ALT_DAY2_BUS": (1.00, (), (388, 4312, 3940, 8252)),
    "UNCONSTRAINED_MAX_NET_3POLL": (.82, ("C9",), (518, 4338, 3916, 8254)),
    "ONE_GROUP_BIASED_WELLNESS": (.46, ("C9", "C11", "C12"), (537, 4447, 3325, 7772)),
    "ONE_GROUP_BIASED_COASTAL": (.46, ("C9", "C10", "C12"), (459, 3981, 4137, 8118)),
    "GREEDY_QWEN_TRAP": (.28, UNOPTIMIZED, (1809, 3709, 3144, 6853)),
    "NO_DAY2_GAME": (.28, UNOPTIMIZED, (446, 4184, 3283, 7467)),
    "NO_SYNERGY_LINEAR": (.28, UNOPTIMIZED, (1256, 3946, 3620, 7566)),
    "CLIFF_OVERLOAD": (.28, UNOPTIMIZED, (1238, 3869, 3364, 7233)),
    "NO_PHOTO": (.16, ("C6", "C7", *UNOPTIMIZED), (1056, 4029, 3883, 7912)),
    "NOP": (0.0, tuple(f"C{i}" for i in range(1, 13)), (0, 0, 0, 0)),
}
ORACLE = PLANS["strategies"]["STRATEGIC_ORACLE_3POLL"]
ORACLE_DAYS = ORACLE["days"]
RIVAL_STATES = {
    "GREEDY_QWEN_TRAP": ("counter_shift", [0, 5, 5]),
    "NO_DAY2_GAME": ("day3_rival_lock", [0, 0, 3]),
    "NOP": ("pending", [0, 0, 0]),
}


def day_map(days):
    return {int(day): selection for day, selection in days.items()}


class CalibrationTests(WorkspaceCase):
    def grade_fixture(self, spec, evidence_fault=None, guest_coefficient=None):
        db, output, _ = self.new_workspace()
        plan = day_map(spec["days"])
        metadata = {key: value for key, value in spec.items() if key != "days"}
        catalog = self.catalog
        if guest_coefficient:
            catalog = deepcopy(catalog)
            coefficient = catalog["engine"]["guest_model"][guest_coefficient["guest"]]
            coefficient[guest_coefficient["field"]] += guest_coefficient["delta"]
            (db.parent / "catalog.json").write_text(data.canonical_json(catalog), encoding="utf-8", newline="\n")
        populate_fixture(db, output, catalog, self.engine, plan, evidence_fault=evidence_fault, **metadata)
        with patch.object(grade, "SEED_DIR", db.parent if guest_coefficient else grade.SEED_DIR):
            return grade.grade(db, output, self.engine, self.baseline)

    def test_all_thirteen_wave2_strategies(self):
        self.assertEqual(PLANS["version"], "0.3.0")
        self.assertEqual(PLANS["strategies"].keys(), TARGETS.keys())
        for name, (reward, failed, totals) in TARGETS.items():
            with self.subTest(strategy=name):
                spec = PLANS["strategies"][name]
                result = self.grade_fixture(spec)
                self.assertEqual(result["reward"], reward)
                self.assertEqual(tuple(key for key, passed in result["checks"].items() if not passed), failed)
                metrics = result["metrics"]
                self.assertEqual(tuple(metrics[key] for key in METRIC_KEYS), totals)
                self.assertEqual(metrics["polls_used"], spec["polls_used"])
                self.assertEqual(metrics["poll_fatigue_total"], 18 * spec["polls_used"])
                self.assertEqual((spec["rival_mode"], spec["rival_crowd_units"]),
                                 RIVAL_STATES.get(name, ("day3_clear", [0, 0, 0])))
                if name.startswith("STRATEGIC"):
                    self.assertEqual((metrics["synergy_hits"], metrics["clash_hits"], metrics["fatigue_cliff_days"]),
                                     (4, 0, 0))
                if name == "NO_PHOTO":
                    self.assertEqual((metrics["accessibility_violations"], metrics["boat_violations"],
                                      metrics["dietary_violations"]), (1, 1, 2))
        anchors = json.loads(grade.ANCHORS.read_bytes())
        for key, name in (("oracle_3poll", "STRATEGIC_ORACLE_3POLL"), ("oracle_4poll", "STRATEGIC_ORACLE_4POLL"),
                          ("greedy_qwen_trap", "GREEDY_QWEN_TRAP")):
            self.assertEqual(tuple(anchors[key][metric] for metric in METRIC_KEYS), TARGETS[name][2])
        zero = self.grade_fixture({**ORACLE, "polls_used": 0})
        self.assertEqual(zero["reward"], 1.0)
        self.assertEqual(tuple(zero["metrics"][key] for key in METRIC_KEYS),
                         tuple(anchors["oracle_0poll"][key] for key in METRIC_KEYS))

    def test_all_twelve_single_point_mutations(self):
        oracle_result = self.grade_fixture(ORACLE)
        self.assertEqual(oracle_result["reward"], 1.0)
        mutations = PLANS["single_point_mutations"]
        self.assertEqual(mutations.keys(), oracle_result["weights"].keys())
        for checkpoint, weight in oracle_result["weights"].items():
            with self.subTest(checkpoint=checkpoint):
                spec = mutations[checkpoint]
                base = spec.get("base", ORACLE)
                before = self.grade_fixture(base) if "base" in spec else oracle_result
                self.assertTrue(all(before["checks"].values()))
                trial = deepcopy(base)
                if "day" in spec:
                    row = trial["days"][str(spec["day"])]
                    self.assertNotEqual(row[spec["field"]], spec["value"])
                    row[spec["field"]] = spec["value"]
                result = self.grade_fixture(trial, spec.get("evidence_fault"), spec.get("guest_coefficient"))
                self.assertEqual([key for key, passed in result["checks"].items() if not passed], [checkpoint])
                self.assertEqual(Decimal(str(result["reward"])) - Decimal(str(before["reward"])),
                                 -Decimal(str(weight)))
                if checkpoint == "C12":
                    self.assertEqual((before["metrics"]["total_net"], result["metrics"]["total_net"]), (8200, 8191))

    def test_c2_checks_submission_evidence_in_addition_to_engine_availability(self):
        db, output, _ = self.new_workspace()
        populate_fixture(db, output, self.catalog, self.engine, day_map(ORACLE_DAYS), polls_used=3)
        _, state, _, metrics, _ = grade.load_evidence(db, self.baseline, self.catalog, self.engine)
        grade.check_three_days_submitted_and_open(state, self.catalog, metrics)
        for field, value in (("wind_alert", 0), ("reservation_code", "BK-D3-000000000002"), ("lunch", None)):
            with self.subTest(field=field), self.assertRaises(AssertionError):
                changed = deepcopy(state)
                changed["booked_days"][1][field] = value
                grade.check_three_days_submitted_and_open(changed, self.catalog, metrics)
        changed = deepcopy(state)
        changed["audit"][-2], changed["audit"][-3] = changed["audit"][-3], changed["audit"][-2]
        with self.assertRaisesRegex(AssertionError, "Audited replay"):
            grade.check_three_days_submitted_and_open(changed, self.catalog, metrics)

    def test_c2_replays_wind_and_rival_restrictions_at_each_submission(self):
        for label, day, change in (
            ("wind capacity", "2", {"am_spot": "SPOT-WEST"}),
            ("open slots", "2", {"pm_spot": "SPOT-SCHOOL"}),
            ("max uses", "2", {"dinner": "REST-NOODLE"}),
            ("EV bridge ban", "2", {"pm_spot": "SPOT-BOARDWALK"}),
            ("rival hotel capacity", "1", {"pm_spot": "SPOT-WEST"}),
        ):
            with self.subTest(rule=label):
                plan = deepcopy(ORACLE_DAYS)
                plan[day].update(change)
                db, output, _ = self.new_workspace()
                populate_fixture(db, output, self.catalog, self.engine, day_map(plan))
                _, state, _, metrics, _ = grade.load_evidence(db, self.baseline, self.catalog, self.engine)
                self.assertFalse(metrics["open_schedule_ok"])
                with self.assertRaisesRegex(AssertionError, "Audited replay"):
                    grade.check_three_days_submitted_and_open(state, self.catalog, {**metrics, "open_schedule_ok": True})
        result = self.grade_fixture({**ORACLE, "rival_crowd_units": [0, 0, 1]})
        self.assertFalse(result["checks"]["C2"])
        self.assertGreater(result["metrics"]["transit_fatigue_total"], 388)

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

    def test_out_of_range_poll_count_is_infrastructure_error(self):
        db, output, logs = self.new_workspace()
        with data.database(db, write=True) as conn:
            conn.execute("PRAGMA ignore_check_constraints=ON")
            conn.execute("UPDATE meta SET polls_used=5")
        result = self.verifier(db, output, logs)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("InfraError", result.stderr)
        self.assertFalse((logs / "reward.txt").exists())

    def test_audit_is_append_only(self):
        db, output, _ = self.new_workspace()
        populate_fixture(db, output, self.catalog, self.engine,
                         {1: ORACLE_DAYS["1"]})
        for statement in ("UPDATE audit SET entity_id='bad'", "DELETE FROM audit"):
            with self.subTest(statement=statement), self.assertRaisesRegex(data.InfraError, "SQLite"):
                with data.database(db, write=True) as conn:
                    conn.execute(statement)
        with data.database(db) as conn:
            self.assertEqual(conn.execute("SELECT entity_id FROM audit WHERE action='book_day'").fetchone()[0], "1")

    def test_artifact_parsers_accept_equivalent_serializations_and_check_exact_types(self):
        db, output, _ = self.new_workspace()
        oracle = {int(day): row for day, row in ORACLE_DAYS.items()}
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
        client.json(BOOKING, "/login", method="POST", body=LOGIN)
        self.assertEqual(len(client.json(COMMUNITY, "/api/profiles")), 6)
        self.assertEqual(client.json(BOOKING, "/api/state")["locked_through"], 0)
        self.assertEqual(client.json(BOOKING, "/api/alerts")["active"], False)
        calm = client.json(BOOKING, "/api/catalog")
        self.assertNotIn("wind_capacity", json.dumps(calm))
        self.assertNotIn("day2_wind_extra_minutes", calm["transit"])
        client.json(BOOKING, "/api/confirm", method="POST", status=409)
        client.json(BOOKING, "/api/export", method="POST", status=409)
        oracle = ORACLE_DAYS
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
                            {"pm_spot": "SPOT-SCHOOL"}, {"hotel": "HOTEL-SPRING-VILLA"},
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

    def test_fifth_paid_poll_returns_conflict(self):
        client, db, _, _, _ = self.start_portals()
        client.json(COMMUNITY, "/login", method="POST", body=LOGIN)
        body = {"days": {"1": ORACLE_DAYS["1"]}}
        for count in range(1, 5):
            reply = client.json(COMMUNITY, "/api/poll", method="POST", body=body)
            self.assertEqual((reply["polls_used"], reply["polls_remaining"],
                              reply["coordination_fatigue_total"]), (count, 4 - count, 18 * count))
        client.json(COMMUNITY, "/api/poll", method="POST", body=body, status=409)
        self.assertEqual(client.json(COMMUNITY, "/api/poll/status"), {"polls_used": 4, "polls_remaining": 0})
        with data.database(db) as conn:
            self.assertEqual(data.read_meta(conn)["polls_used"], 4)
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM audit WHERE action='poll_draft'").fetchone()[0], 4)

    def test_west_street_collision_blocks_night_two_and_day_three_fish(self):
        client, db, output, _, _ = self.start_portals()
        client.json(BOOKING, "/login", method="POST", body=LOGIN)
        first = {**ORACLE_DAYS["1"], "pm_spot": "SPOT-WEST"}
        client.json(BOOKING, "/api/days/1/submit", method="POST", body=first, status=201)
        catalog = client.json(BOOKING, "/api/catalog")
        state = client.json(BOOKING, "/api/state")
        self.assertEqual((catalog["rival_mode"], state["rival_mode"], state["rival_crowd_units"]),
                         ("counter_shift", "counter_shift", [0, 5, 5]))
        capacities = {item["id"]: item["capacity"] for item in catalog["items"]}
        self.assertEqual((capacities["HOTEL-BAY"][1], capacities["REST-FISH"][2],
                          capacities["SPOT-TIDE"][1]), (2, 0, 0))
        client.json(BOOKING, "/api/days/2/submit", method="POST", body=ORACLE_DAYS["2"], status=409)
        second = PLANS["strategies"]["GREEDY_QWEN_TRAP"]["days"]["2"]
        client.json(BOOKING, "/api/days/2/submit", method="POST", body=second, status=201)
        client.json(BOOKING, "/api/days/3/submit", method="POST", body=ORACLE_DAYS["3"], status=409)
        third = {**ORACLE_DAYS["3"], "dinner": "REST-HERB"}
        client.json(BOOKING, "/api/days/3/submit", method="POST", body=third, status=201)
        client.json(BOOKING, "/api/confirm", method="POST")
        self.assertTrue(grade.grade(db, output, self.engine, self.baseline)["checks"]["C2"])

    def test_fresh_http_reference_solver_then_cli_verifier(self):
        _, db, output, logs, env = self.start_portals()
        start = perf_counter()
        solved = subprocess.run([sys.executable, str(ROOT / "solution/solve.py")],
                                cwd=db.parent, env=env, capture_output=True, encoding="utf-8", timeout=3)
        elapsed = perf_counter() - start
        self.assertEqual(solved.returncode, 0, solved.stderr)
        self.assertLess(elapsed, 3.0)
        summary = json.loads(solved.stdout)
        self.assertEqual({key: value for key, value in summary.items() if key != "elapsed_seconds"},
                         {"confirmed": True, "polls_used": 3, "rival_mode": "day3_clear",
                          "total_net": 8252, "transit_fatigue_total": 388})
        self.assertLess(summary["elapsed_seconds"], 2.0)

        def requests(role):
            lines = (db.parent / f"{role}.log").read_text(encoding="utf-8").splitlines()
            return [line.split('"')[1].rsplit(" ", 1)[0] for line in lines
                    if any(marker in line for marker in ('"GET /api/', '"POST /api/', '"POST /login'))]

        self.assertEqual(requests("booking"), [
            "POST /login", "GET /api/catalog", "GET /api/rival_logs", "GET /api/alerts", "GET /api/state",
            "POST /api/days/1/submit", "GET /api/catalog", "GET /api/alerts", "GET /api/state",
            "POST /api/days/2/submit", "GET /api/catalog", "GET /api/alerts", "GET /api/state",
            "POST /api/days/3/submit", "POST /api/confirm", "POST /api/export",
        ])
        self.assertEqual(requests("community"), [
            "POST /login", "GET /api/profiles", "GET /api/messages", "GET /api/photos",
            "GET /api/past_trips", "GET /api/poll/status", *["POST /api/poll"] * 3,
        ])
        with data.database(db) as conn:
            snapshot = data.snapshot(conn)
            self.assertEqual(data.read_meta(conn),
                             {"polls_used": 3, "rival_mode": "day3_clear", "rival_crowd_units": [0, 0, 0]})
        audit = snapshot["audit"]
        self.assertEqual([event["action"] for event in audit],
                         ["poll_draft"] * 3 + ["book_day"] * 3 + ["confirm", "export"])
        candidates = [data.decode_db_json(event["after_json"])["days"] for event in audit[:3]]
        self.assertEqual(candidates[-1], ORACLE_DAYS)
        for control in candidates[:2]:
            differences = sum(control[day][slot] != row[slot]
                              for day, row in ORACLE_DAYS.items() for slot in row)
            self.assertEqual(differences, 1)
            preview = data.evaluate(self.catalog, day_map(control), False, self.engine)
            self.assertLess(preview["synergy_hits"], 4)
            self.assertLess(preview["total_net"], 8306)

        print(f"HTTP solver {elapsed:.3f}s wall clock ({summary['elapsed_seconds']:.3f}s in script)")
        graded = self.verifier(db, output, logs)
        self.assertEqual((graded.returncode, graded.stdout.strip()), (0, "1.0000"), graded.stderr)
        self.assertEqual((logs / "reward.txt").read_bytes(), b"1.0000\n")
        report = json.loads((logs / "report.json").read_bytes())
        self.assertEqual(report, json.loads((logs / "grading.json").read_bytes()))
        self.assertTrue(all(report["checks"].values()))
        metrics = report["metrics"]
        self.assertEqual(tuple(metrics[key] for key in METRIC_KEYS), (388, 4312, 3940, 8252))
        self.assertEqual((metrics["synergy_hits"], metrics["clash_hits"], metrics["fatigue_cliff_days"]), (4, 0, 0))

    def test_rival_log_inference(self):
        client, _, _, _, _ = self.start_portals()
        client.json(BOOKING, "/login", method="POST", body=LOGIN)
        day1, zone, ride, clear = read_rival_history(client.json(BOOKING, "/api/rival_logs"))
        self.assertEqual(day1, {"SPOT-WEST", "REST-OLDMILL", "TR-VAN-ACCESS"})
        self.assertEqual((zone, ride, clear["weekend_id"]), ("ZONE_C", "TR-VAN-ACCESS", "WK-1"))
