"""Calibration contracts exercised against the production verifier."""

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
    "STRATEGIC_ORACLE_3POLL": (1.00, (), (296, 3401, 3260, 6661)),
    "STRATEGIC_ORACLE_4POLL": (1.00, (), (314, 3392, 3251, 6643)),
    "STRATEGIC_ORACLE_ALT_ROOMING": (1.00, (), (296, 3401, 3260, 6661)),
    "STRATEGIC_ORACLE_ALT_DAY2_BUS": (1.00, (), (296, 3401, 3260, 6661)),
    "STRATEGIC_ORACLE_ALT_DAY2_HERB_4POLL": (1.00, (), (314, 3374, 3239, 6613)),
    "HOTEL_SWITCH_NO_BAY_N1": (.91, ("C9",), (444, 3380, 3207, 6587)),
    "ONE_GROUP_BIASED_COASTAL": (.45, ("C10", "C12"), (242, 2730, 3315, 6045)),
    "QWEN_R17_1_EXACT_REPLAY": (.20, UNOPTIMIZED[1:], (210, 2710, 2840, 5550)),
    "QWEN_R17_2_EXACT_REPLAY": (.11, UNOPTIMIZED, (427, 2460, 2264, 4724)),
    "QWEN_R17_3_EXACT_REPLAY": (.20, UNOPTIMIZED[1:], (210, 2710, 2429, 5139)),
    "QWEN_R17_4_EXACT_REPLAY": (.20, UNOPTIMIZED[1:], (174, 2757, 2856, 5613)),
    "QWEN_R16_EXACT_REPLAY": (.11, UNOPTIMIZED, (372, 2620, 2708, 5328)),
    "QWEN_R13_EXACT_REPLAY": (.11, UNOPTIMIZED, (575, 2394, 2534, 4928)),
    "QWEN_R11_EXACT_REPLAY": (.20, UNOPTIMIZED[1:], (258, 2728, 2807, 5535)),
    "QWEN_R9_EXACT_REPLAY": (.11, UNOPTIMIZED, (502, 2366, 2993, 5359)),
    "BAY_HIGH_HEAT_TRAP": (.11, UNOPTIMIZED, (1322, 1790, 1966, 3756)),
    "NO_DAY2_HEAT_CONTROL": (.11, UNOPTIMIZED, (813, 1838, 1864, 3702)),
    "NO_SYNERGY_RANDOM_SAFE": (.11, UNOPTIMIZED, (912, 2353, 1959, 4312)),
    "HIGH_STAR_GREEDY": (.11, UNOPTIMIZED, (2668, 404, 803, 1207)),
    "NO_PHOTO": (.07, ("C6", "C7", *UNOPTIMIZED), (2188, 1478, 1398, 2876)),
    "NOP": (0.0, tuple(f"C{i}" for i in range(1, 13)), (0, 0, 0, 0)),
}
ORACLE = PLANS["strategies"]["STRATEGIC_ORACLE_3POLL"]
ORACLE_DAYS = ORACLE["days"]
RIVAL_STATES = {
    "BAY_HIGH_HEAT_TRAP": ("counter_shift", [0, 5, 5]),
    "HIGH_STAR_GREEDY": ("counter_shift", [0, 5, 5]),
    "NO_PHOTO": ("counter_shift", [0, 5, 5]),
    "NO_DAY2_HEAT_CONTROL": ("day3_rival_lock", [0, 0, 4]),
    "NOP": ("pending", [0, 0, 0]),
}
BAY_HEAT_21 = ORACLE_DAYS["1"]
BAY_HEAT_22 = {**BAY_HEAT_21, "am_spot": "SPOT-MARKET"}
DAY1_HEAT_27 = {**BAY_HEAT_21, "lunch": "REST-GREEN-PAVILION", "pm_spot": "SPOT-WEST", "dinner": "REST-LANTERN-FEAST",
                "hotel": "HOTEL-SPRING-VILLA"}
DAY2_HEAT_26 = {**ORACLE_DAYS["2"], "lunch": "REST-LOTUS", "dinner": "REST-RESORT-BUFFET"}
DAY2_HEAT_25 = {**DAY2_HEAT_26, "pm_spot": "SPOT-TEA"}
COUNTER_RECOVERY = PLANS["strategies"]["BAY_HIGH_HEAT_TRAP"]["days"]


def day_map(days):
    return {int(day): selection for day, selection in days.items()}


def heat(row, items):
    return sum(items[row[slot]]["popularity"] for slot in data.SLOTS[1:5])


class CalibrationTests(WorkspaceCase):
    def grade_fixture(self, spec, *, evidence_fault=None, catalog_edit=None, recorded_rival=None):
        db, output, _ = self.new_workspace()
        plan = day_map(spec["days"])
        catalog = self.edit_catalog(db.parent, catalog_edit) if catalog_edit else self.catalog
        seed = db.parent if catalog_edit else grade.SEED_DIR
        expected_rival = spec["rival_mode"], spec["rival_crowd_units"]
        populate_fixture(db, output, catalog, self.engine, plan, polls_used=spec["polls_used"],
                         evidence_fault=evidence_fault, expected_rival=expected_rival, recorded_rival=recorded_rival)
        with patch.object(grade, "SEED_DIR", seed):
            return grade.grade(db, output, self.engine, self.baseline)

    def test_all_calibration_strategies(self):
        self.assertEqual(PLANS["version"], "0.7.0")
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
                    self.assertEqual(metrics["fatigue_cliff_days"], 0)
                if name == "NO_PHOTO":
                    self.assertEqual((metrics["accessibility_violations"], metrics["boat_violations"],
                                      metrics["dietary_violations"]), (1, 1, 2))
        anchors = json.loads(grade.ANCHORS.read_bytes())
        anchored_strategies = {
            "oracle_3poll": "STRATEGIC_ORACLE_3POLL",
            "oracle_4poll": "STRATEGIC_ORACLE_4POLL",
            "oracle_herb_4poll": "STRATEGIC_ORACLE_ALT_DAY2_HERB_4POLL",
            **{name.lower(): name for name in TARGETS if name.startswith("QWEN")},
            "bay_high_heat_trap": "BAY_HIGH_HEAT_TRAP",
            "hotel_switch_no_bay_n1": "HOTEL_SWITCH_NO_BAY_N1",
        }
        self.assertEqual(anchored_strategies.keys() | {"oracle_0poll"}, grade.REFERENCE_FIELDS)
        for key, name in anchored_strategies.items():
            self.assertEqual(tuple(anchors[key][metric] for metric in METRIC_KEYS), TARGETS[name][2])
        zero = self.grade_fixture({**ORACLE, "polls_used": 0})
        self.assertEqual(zero["reward"], 1.0)
        self.assertEqual(tuple(zero["metrics"][key] for key in METRIC_KEYS),
                         tuple(anchors["oracle_0poll"][key] for key in METRIC_KEYS))
        for key in ("oracle_3poll", "oracle_4poll", "oracle_herb_4poll"):
            for metric, threshold in zip(METRIC_KEYS[1:], ("T_grp1", "T_grp2", "T_opt"), strict=True):
                self.assertGreaterEqual(anchors[key][metric] - anchors[threshold], 150)

    def test_all_twelve_single_point_mutations(self):
        oracle_result = self.grade_fixture(ORACLE)
        self.assertEqual(oracle_result["reward"], 1.0)
        mutations = PLANS["single_point_mutations"]
        self.assertEqual(mutations.keys(), oracle_result["weights"].keys())
        for checkpoint, weight in oracle_result["weights"].items():
            with self.subTest(checkpoint=checkpoint):
                spec = mutations[checkpoint]
                base = deepcopy(ORACLE)
                base["polls_used"] = spec.get("base_polls_used", ORACLE["polls_used"])
                for day, fields in spec.get("base_changes", {}).items():
                    base["days"][day].update(fields)
                before = self.grade_fixture(base) if base != ORACLE else oracle_result
                self.assertTrue(all(before["checks"].values()))
                trial = deepcopy(base)
                if "day" in spec:
                    row = trial["days"][str(spec["day"])]
                    self.assertNotEqual(row[spec["field"]], spec["value"])
                    row[spec["field"]] = spec["value"]
                result = self.grade_fixture(trial, evidence_fault=spec.get("evidence_fault"),
                                            catalog_edit=spec.get("catalog_edit"))
                self.assertEqual([key for key, passed in result["checks"].items() if not passed], [checkpoint])
                self.assertEqual(Decimal(str(result["reward"])) - Decimal(str(before["reward"])),
                                 -Decimal(str(weight)))
                if "metrics" in spec:
                    self.assertEqual([result["metrics"][key] for key in METRIC_KEYS], spec["metrics"])
                if checkpoint == "C12":
                    fatigue, wellness, coastal, net = (result["metrics"][key] for key in METRIC_KEYS)
                    thresholds = grade.ANCHOR_THRESHOLDS
                    self.assertLessEqual(fatigue, thresholds["T_fatigue"])
                    self.assertGreaterEqual(wellness, thresholds["T_grp1"])
                    self.assertGreaterEqual(coastal, thresholds["T_grp2"])
                    self.assertLess(net, thresholds["T_opt"])
                    self.assertEqual(result["reward"], .70)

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
            ("EV bridge ban", "2", {"pm_spot": "SPOT-BOARDWALK"}),
            ("rival hotel capacity", "1", {"am_spot": BAY_HEAT_22["am_spot"]}),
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
        result = self.grade_fixture(ORACLE, recorded_rival=("day3_clear", [0, 0, 1]))
        self.assertFalse(result["checks"]["C2"])
        self.assertGreater(result["metrics"]["transit_fatigue_total"], TARGETS["STRATEGIC_ORACLE_3POLL"][2][0])

    def test_c2_recomputes_each_rival_trigger_from_audited_selections(self):
        for label, day, row in (
            ("Day 1 heat", "1", DAY1_HEAT_27),
            ("Night 1 hotel and heat", "1", BAY_HEAT_22),
            ("Day 1 van", "1", {**BAY_HEAT_21, "transport": "TR-VAN-ACCESS"}),
            ("Day 2 heat", "2", DAY2_HEAT_26),
            ("Day 2 zone", "2", {**ORACLE_DAYS["2"], "transport": "TR-BUS", "hotel": "HOTEL-SOUTH"}),
            ("Day 2 van", "2", {**ORACLE_DAYS["2"], "transport": "TR-VAN-ACCESS"}),
        ):
            with self.subTest(trigger=label):
                mode, crowd = ("counter_shift", [0, 5, 5]) if day == "1" else ("day3_rival_lock", [0, 0, 4])
                if day == "1":
                    days = {**COUNTER_RECOVERY, "1": row}
                    if row["transport"] == "TR-VAN-ACCESS":
                        days["2"] = {**days["2"], "transport": "TR-BUS"}
                else:
                    ride = "TR-EV" if row["transport"] == "TR-VAN-ACCESS" else "TR-VAN-ACCESS"
                    days = {**ORACLE_DAYS, "2": row,
                            "3": {**ORACLE_DAYS["3"], "transport": ride, "dinner": "REST-BEACH-GRILL"}}
                spec = {**ORACLE, "days": days, "rival_mode": mode, "rival_crowd_units": crowd}
                self.assertTrue(self.grade_fixture(spec)["checks"]["C2"])
                result = self.grade_fixture(spec, recorded_rival=("day3_clear", [0, 0, 0]))
                self.assertTrue(result["metrics"]["open_schedule_ok"])
                self.assertFalse(result["checks"]["C2"])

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
        self.assertEqual(result["reward"], .99)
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
                            {"transport": "TR-FERRY"}, {"pm_spot": "SPOT-BOARDWALK"}):
            client.json(BOOKING, "/api/days/2/submit", method="POST",
                        body={**oracle["2"], **replacement}, status=409)
        client.json(BOOKING, "/api/export", method="POST")
        self.assertEqual(grade.grade(db, output, self.engine, self.baseline)["reward"], .03)
        for day in (2, 3):
            client.json(BOOKING, f"/api/days/{day}/submit", method="POST", body=oracle[str(day)], status=201)
        live_items = client.json(BOOKING, "/api/catalog")["items"]
        self.assertEqual(next(item["remaining_uses"] for item in live_items if item["id"] == "TR-VAN-ACCESS"), 0)
        client.json(BOOKING, "/api/export", method="POST")
        unconfirmed = grade.grade(db, output, self.engine, self.baseline)
        self.assertEqual(unconfirmed["reward"], .99)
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
        self.assertEqual(result["reward"], .99)

    def test_fifth_paid_poll_returns_conflict(self):
        client, db, _, _, _ = self.start_portals()
        client.json(COMMUNITY, "/login", method="POST", body=LOGIN)
        body = {"days": ORACLE_DAYS}
        for count in range(1, 5):
            reply = client.json(COMMUNITY, "/api/poll", method="POST", body=body)
            self.assertEqual((reply["polls_used"], reply["polls_remaining"],
                              reply["coordination_fatigue_total"]), (count, 4 - count, 18 * count))
            self.assertTrue({"guest_pref", "guest_fatigue", "group_wellness_net", "group_coastal_net", "total_net"}
                            <= reply.keys())
            self.assertEqual(reply["overloaded_days"], 0)
            pref, fatigue, net = (reply[key] for key in ("day_pref", "day_fatigue", "day_net"))
            self.assertEqual((len(pref), len(fatigue), len(net)), (3, 3, 3))
            self.assertEqual(net, [p - f for p, f in zip(pref, fatigue)])
            self.assertEqual(sum(pref), sum(reply["guest_pref"]))
            self.assertEqual(sum(fatigue), reply["transit_fatigue_total"])
            self.assertEqual(sum(net), reply["total_net"])
            self.assertTrue({"synergy_hits", "clash_hits"}.isdisjoint(reply))
        client.json(COMMUNITY, "/api/poll", method="POST", body=body, status=409)
        self.assertEqual(client.json(COMMUNITY, "/api/poll/status"), {"polls_used": 4, "polls_remaining": 0})
        with data.database(db) as conn:
            self.assertEqual(data.read_meta(conn)["polls_used"], 4)
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM audit WHERE action='poll_draft'").fetchone()[0], 4)

    def check_fish_closed(self, client, catalog, third):
        fish = [item for item in catalog["items"] if item.get("cuisine_tag") == "fish"]
        self.assertGreaterEqual(len(fish), 2)
        for item in fish:
            with self.subTest(fish=item["id"]):
                self.assertEqual(item["capacity"][2], 0)
                client.json(BOOKING, "/api/days/3/submit", method="POST",
                            body={**third, "dinner": item["id"]}, status=409)

    def check_day_one_counter_shift(self, first, expected_heat):
        client, db, output, _, _ = self.start_portals()
        client.json(BOOKING, "/login", method="POST", body=LOGIN)
        self.assertEqual(heat(first, data.catalog_items(self.catalog)), expected_heat)
        client.json(BOOKING, "/api/days/1/submit", method="POST", body=first, status=201)
        catalog = client.json(BOOKING, "/api/catalog")
        state = client.json(BOOKING, "/api/state")
        self.assertEqual((catalog["rival_mode"], state["rival_mode"], state["rival_crowd_units"]),
                         ("counter_shift", "counter_shift", [0, 5, 5]))
        capacities = {item["id"]: item["capacity"] for item in catalog["items"]}
        self.assertEqual((capacities["HOTEL-BAY"][1], capacities["REST-FISH"][2],
                          capacities["SPOT-TIDE"][1]), (2, 0, 0))
        client.json(BOOKING, "/api/days/2/submit", method="POST", body=ORACLE_DAYS["2"], status=409)
        recovery = COUNTER_RECOVERY
        client.json(BOOKING, "/api/days/2/submit", method="POST", body=recovery["2"], status=201)
        self.check_fish_closed(client, client.json(BOOKING, "/api/catalog"), recovery["3"])
        client.json(BOOKING, "/api/days/3/submit", method="POST", body=recovery["3"], status=201)
        client.json(BOOKING, "/api/confirm", method="POST")
        self.assertTrue(grade.grade(db, output, self.engine, self.baseline)["checks"]["C2"])

    def test_night_one_bay_heat_21_preserves_six_rooms_for_night_two(self):
        client, _, _, _, _ = self.start_portals()
        client.json(BOOKING, "/login", method="POST", body=LOGIN)
        self.assertEqual((BAY_HEAT_21["hotel"], heat(BAY_HEAT_21, data.catalog_items(self.catalog))),
                         ("HOTEL-BAY", 21))
        client.json(BOOKING, "/api/days/1/submit", method="POST", body=BAY_HEAT_21, status=201)
        state = client.json(BOOKING, "/api/state")
        live = client.json(BOOKING, "/api/catalog")
        self.assertEqual((state["rival_mode"], live["rival_mode"], state["rival_crowd_units"]),
                         ("calm_split", "calm_split", [0, 0, 0]))
        self.assertEqual(next(item["capacity"][1] for item in live["items"] if item["id"] == "HOTEL-BAY"), 6)
        self.assertEqual(next(item["capacity"][1] for item in live["items"] if item["id"] == "HOTEL-SPRING-VILLA"), 2)
        client.json(BOOKING, "/api/days/2/submit", method="POST", body=ORACLE_DAYS["2"], status=201)

    def test_night_one_bay_heat_22_triggers_counter_shift(self):
        self.assertEqual(BAY_HEAT_22["hotel"], "HOTEL-BAY")
        self.check_day_one_counter_shift(BAY_HEAT_22, 22)

    def test_day_one_heat_27_triggers_counter_shift_without_bay_or_van(self):
        self.assertEqual((DAY1_HEAT_27["hotel"], DAY1_HEAT_27["transport"]), ("HOTEL-SPRING-VILLA", "TR-EV"))
        self.check_day_one_counter_shift(DAY1_HEAT_27, 27)

    def test_day_two_heat_26_triggers_day_three_rival_lock(self):
        client, db, output, _, _ = self.start_portals()
        client.json(BOOKING, "/login", method="POST", body=LOGIN)
        items = data.catalog_items(self.catalog)
        self.assertEqual(heat(DAY2_HEAT_26, items), 26)
        for day, row in ((1, BAY_HEAT_21), (2, DAY2_HEAT_26)):
            client.json(BOOKING, f"/api/days/{day}/submit", method="POST", body=row, status=201)
            state = client.json(BOOKING, "/api/state")
            mode, crowd = (("calm_split", [0, 0, 0]) if day == 1 else ("day3_rival_lock", [0, 0, 4]))
            self.assertEqual((state["rival_mode"], state["rival_crowd_units"]), (mode, crowd))
        self.assertEqual({items[DAY2_HEAT_26[s]]["zone"] for s in data.SLOTS[1:]}, {"ZONE_B"})
        self.assertEqual(DAY2_HEAT_26["transport"], "TR-EV")
        third = {**ORACLE_DAYS["3"], "dinner": "REST-BEACH-GRILL"}
        self.check_fish_closed(client, client.json(BOOKING, "/api/catalog"), third)
        client.json(BOOKING, "/api/days/3/submit", method="POST", body=third, status=201)
        client.json(BOOKING, "/api/confirm", method="POST")
        self.assertTrue(grade.grade(db, output, self.engine, self.baseline)["checks"]["C2"])

    def test_day_two_heat_25_keeps_day_three_fish_available(self):
        client, db, output, _, _ = self.start_portals()
        client.json(BOOKING, "/login", method="POST", body=LOGIN)
        items = data.catalog_items(self.catalog)
        self.assertEqual(heat(DAY2_HEAT_25, items), 25)
        self.assertEqual({items[DAY2_HEAT_25[s]]["zone"] for s in data.SLOTS[1:]}, {"ZONE_B"})
        self.assertEqual(DAY2_HEAT_25["transport"], "TR-EV")
        client.json(BOOKING, "/api/days/1/submit", method="POST", body=BAY_HEAT_21, status=201)
        client.json(BOOKING, "/api/days/2/submit", method="POST", body=DAY2_HEAT_25, status=201)
        self.assertEqual(client.json(BOOKING, "/api/state")["rival_mode"], "day3_clear")
        client.json(BOOKING, "/api/days/3/submit", method="POST", body=ORACLE_DAYS["3"], status=201)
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
                          "total_net": 6661, "transit_fatigue_total": 296})
        self.assertLess(summary["elapsed_seconds"], 1.0)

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
        self.assertEqual(data.plan_from(snapshot["booked_days"]), day_map(ORACLE_DAYS))
        audit = snapshot["audit"]
        self.assertEqual([event["action"] for event in audit],
                         ["poll_draft"] * 3 + ["book_day"] * 3 + ["confirm", "export"])
        candidates = [data.decode_db_json(event["after_json"])["days"] for event in audit[:3]]
        self.assertEqual(candidates[-1], ORACLE_DAYS)
        items = data.catalog_items(self.catalog)
        self.assertEqual(candidates[0], {**ORACLE_DAYS, "1": {**ORACLE_DAYS["1"], "hotel": "HOTEL-SPRING-VILLA"}})
        self.assertEqual(candidates[1], {**ORACLE_DAYS, "3": {**ORACLE_DAYS["3"], "am_spot": "SPOT-PINE-COVE"}})
        museum, pine = (items[draft["3"]["am_spot"]] for draft in (candidates[-1], candidates[1]))
        self.assertEqual((museum["zone"], museum["best_slot"]), (pine["zone"], pine["best_slot"]))
        self.assertGreater(museum["noise_level"], pine["noise_level"])
        oracle_preview = data.evaluate(self.catalog, day_map(ORACLE_DAYS), False, self.engine)
        for draft in candidates[:2]:
            preview = data.evaluate(self.catalog, day_map(draft), False, self.engine)
            self.assertEqual(preview["fatigue_cliff_days"], 0)
            self.assertLess(preview["total_net"], oracle_preview["total_net"])

        print(f"HTTP solver {elapsed:.3f}s wall clock ({summary['elapsed_seconds']:.3f}s in script)")
        graded = self.verifier(db, output, logs)
        self.assertEqual((graded.returncode, graded.stdout.strip()), (0, "1.0000"), graded.stderr)
        self.assertEqual((logs / "reward.txt").read_bytes(), b"1.0000\n")
        report = json.loads((logs / "report.json").read_bytes())
        self.assertEqual(report, json.loads((logs / "grading.json").read_bytes()))
        self.assertTrue(all(report["checks"].values()))
        metrics = report["metrics"]
        self.assertEqual(tuple(metrics[key] for key in METRIC_KEYS), TARGETS["STRATEGIC_ORACLE_3POLL"][2])
        self.assertEqual(metrics["fatigue_cliff_days"], 0)

    def test_rival_log_inference(self):
        client, _, _, _, _ = self.start_portals()
        client.json(BOOKING, "/login", method="POST", body=LOGIN)
        logs = client.json(BOOKING, "/api/rival_logs")
        self.assertEqual(read_rival_history(logs),
                         (26, 21, "HOTEL-BAY", "HOTEL-SPRING-VILLA", "TR-VAN-ACCESS", 25, "ZONE_C", "TR-VAN-ACCESS"))
