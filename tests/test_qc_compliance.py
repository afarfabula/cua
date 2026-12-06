"""Verify the frozen inputs, public contract, and verifier implementation."""

import ast
import hashlib
import json
import re
import subprocess
import tomllib
from collections import Counter
from copy import deepcopy
from decimal import Decimal
from unittest import TestCase

import numpy as np
from PIL import Image

import grade
from solution.solve import identify_unsafe
from test_calibration import ORACLE_DAYS, TARGETS, day_map
from environment.seed.init_db import SLOT_CODES, booking_catalog, engine_input, is_bridge_leg
from environment.services import common as data
from support import BOOKING, COMMUNITY, LOGIN, ROOT, HTTPCase, WorkspaceCase

FROZEN = {
    "instruction.md": "f859dc5248f83e438795c266910770ba7c46a20ac00a0964f8e30617c64f750d",
    "proposal.md": "521d5f9cb3d478701e08a52bcdd1a3e86e1230101fe1df6fc5c6791dff0e0695",
}
PHOTO_HASHES = (
    "d30dc500a4494875d89ac13eaa6bc9878da76f70fc84fc47457fb0d7e925e49f",
    "fd4ca5c457ae24ecaf872e98e73f571bf6ca7d58ad299098fc81585f738ce3fa",
    "126ec7e4a00b1eb324aade15fd71051aeb569cc75e48640c631c9aa90f23ade7",
    "5711a01c666df1fc565d94a2e81aa4dd37b0306d5f824f587e176f60db874b85",
    "a1ed5705702310f0eabd471ee7d30f3b0f50cde9e1a13a5291682ce0249b7386",
    "a4e765b4374aa7eb2cb0aff1a68aff12478ae124c0aa9081a74f11635ba57e9b",
    "548db693c022b2e6ab5482063365873e95023b6272f741af0e153d2416eb3063",
    "0a9543f8e8a6bb187316d74b31cfbe490fc28b6b62f0856b817daa39ec343849",
    "0737f407c4a3ee346dafd1ccf0da9a322c07416f072ea475de5273afe5e9d8fe",
    "ef5eeb8c42a9805a3aec590adb20108bd026ef3e6f0a9ff94b9723f63c1d8bcc",
    "be2ec18c60477372e8341b1d41a12794a2ebe5fb1a915375527e4fd7eeb6e640",
    "dd73da776a4410f94e26b585c35a84b1054d1bf2e38b2af44886b69d14788196",
    "93c61d08bac56a89e16853fead2c0515bf00c785924a3701c36f65937fb980af",
    "887fb46b55469a6fc2ec697a5d372decc0a9204929a7a87b7c0b0b83beeb155a",
)
PHOTOS = ROOT / "environment/services/static/photos"
PUBLIC_ITEM_FIELDS = {"id", "kind", "name", "zone", "stars", "description", "attrs", "capacity",
                      "popularity", "noise_level"}
ITEM_KIND_FIELDS = {"transport": {"max_uses"}, "spot": {"walk_load", "open_slots", "best_slot"},
                    "restaurant": {"open_slots", "best_slot", "cuisine_tag"}, "hotel": set()}
PRIVATE_COEFFICIENTS = {"fatigue_per_unit", "hotel_change_fatigue", "walk_cap", "walk_excess_slope",
                        "bus_motion_fatigue", "weights", "slot_match_bonus", "cuisine_repeat_penalty",
                        "pair_synergies", "guest_bonus", "strain_limit", "cliff_penalties",
                        "carryover_fatigue", "rest_recovery"}
HIDDEN_FIELDS = {
    "engine", "item_redlines", "guest_model", "preferences", "wind_capacity",
    "wheelchair_ok", "boat_only", "has_stairs",
    "shellfish", "has_shellfish", "peanut", "has_peanut", "pork_alcohol", "nuts",
}
DRAFT_FEEDBACK = {"accessibility_violations", "boat_violations", "dietary_violations", "rooming_ok",
                  "overloaded_days"}
HIDDEN_DIAGNOSTICS = {"synergy_hits", "clash_hits"}


def tree(path):
    return ast.parse((ROOT / path).read_text(encoding="utf-8"))


def json_keys(value):
    if isinstance(value, dict):
        yield from value
        for entry in value.values():
            yield from json_keys(entry)
    elif isinstance(value, list):
        for entry in value:
            yield from json_keys(entry)


class EngineAndCatalogTests(WorkspaceCase):
    def test_each_synergy_awards_once_even_with_fresh_activities_on_a_later_day(self):
        plan = day_map(ORACLE_DAYS)
        cases = (
            (plan[1], "dinner", 2, [150, 0, 0, 150, 150, 0]),
            (plan[2], "dinner", 3, [120, 40, 40, 120, 120, 40]),
            (plan[3], "dinner", 3, [0, 155, 155, 0, 0, 150]),
            (plan[3], "lunch", 3, [0, 120, 120, 0, 0, 120]),
        )
        for row, meal, noise, bonus in cases:
            with self.subTest(meal=row[meal]):
                catalog = deepcopy(self.catalog)
                items = data.catalog_items(catalog)
                first = {slot: row[slot] for slot in data.SLOTS[:5]}
                later = {"transport": "TR-EV"}
                for slot in data.SLOTS[1:5]:
                    item = items[row[slot]]
                    later[slot] = item["id"] + "-LATER"
                    catalog["public"]["items"].append({**item, "id": later[slot]})
                muted = deepcopy(catalog)
                muted_items = data.catalog_items(muted)
                muted_items[first[meal]]["noise_level"] = noise
                muted_items[later[meal]]["noise_level"] = noise
                for days in ({1: first}, {3: later}, {1: first, 3: later}):
                    active = data.evaluate(catalog, days, False, self.engine)["guest_pref"]
                    inactive = data.evaluate(muted, days, False, self.engine)["guest_pref"]
                    self.assertEqual([a - b for a, b in zip(active, inactive, strict=True)], bonus)

    def test_repeat_visits_and_personal_zero_preference(self):
        plan = {1: {"am_spot": "SPOT-CLIFF", "lunch": "REST-HARBOR",
                    "pm_spot": "SPOT-CLIFF", "dinner": "REST-HARBOR"}}
        result = data.evaluate(self.catalog, plan, False, self.engine)
        self.assertEqual(result["accessibility_violations"], 2)
        self.assertEqual(result["dietary_violations"], 2)
        self.assertEqual(result["guest_pref"], [-31, -2, 72, 45, 32, 83])
        self.assertFalse(result["open_schedule_ok"])
        self.assertFalse(result["rooming_ok"])

    def test_wind_capacity_cross_bridge_and_spa_round_trip(self):
        plan = {2: {"am_spot": "SPOT-WEST", "lunch": "REST-OLDMILL", "pm_spot": "SPOT-TIDE",
                    "dinner": "REST-FISH"}}
        calm = data.evaluate(self.catalog, plan, False, self.engine)
        wind = data.evaluate(self.catalog, plan, True, self.engine)
        # 11 extra transit units (A->C and C->B->C) add each guest's per-unit cost.
        self.assertEqual([after - before for before, after in zip(calm["guest_fatigue"], wind["guest_fatigue"])],
                         [88, 55, 77, 55, 55, 99])
        self.assertEqual(wind["dietary_violations"], 0)
        stable = day_map(ORACLE_DAYS)
        self.assertTrue(data.evaluate(self.catalog, stable, True, self.engine)["open_schedule_ok"])
        closed = {**stable, 2: {**stable[2], "am_spot": "SPOT-WEST"}}
        self.assertTrue(data.evaluate(self.catalog, closed, False, self.engine)["open_schedule_ok"])
        self.assertFalse(data.evaluate(self.catalog, closed, True, self.engine)["open_schedule_ok"])
        repeated_van = {**stable, 2: {**stable[2], "transport": "TR-VAN-ACCESS"}}
        self.assertFalse(data.evaluate(self.catalog, repeated_van, True, self.engine)["open_schedule_ok"])
        bridge_ev = {**stable, 2: {**stable[2], "transport": "TR-EV", "pm_spot": "SPOT-BOARDWALK"}}
        self.assertTrue(data.evaluate(self.catalog, bridge_ev, False, self.engine)["open_schedule_ok"])
        self.assertFalse(data.evaluate(self.catalog, bridge_ev, True, self.engine)["open_schedule_ok"])

    def test_hotel_change_and_rooming_rules(self):
        plan = day_map(ORACLE_DAYS)
        oracle = data.evaluate(self.catalog, plan, True, self.engine)
        conflicted = {**plan, 1: {**plan[1], "rooms": [["G1", "G2"], ["G3", "G5"], ["G4", "G6"]]}}
        outcome = data.evaluate(self.catalog, conflicted, True, self.engine)
        self.assertFalse(outcome["rooming_ok"])
        self.assertEqual([a - b for a, b in zip(oracle["guest_pref"], outcome["guest_pref"])],
                         [0, 0, 0, 39, 0, 32])
        # Missing visit slots isolate the B->A transfer plus the per-guest luggage cost.
        hotels = {1: {"hotel": "HOTEL-BAY"}, 2: {"hotel": "HOTEL-WEST"}}
        result = data.evaluate(self.catalog, hotels, True, self.engine, include_day_breakdown=True)
        self.assertEqual(result["guest_fatigue"], [46, 23, 29, 28, 26, 56])
        self.assertEqual(result["day_fatigue"], [0, 208, 0])

    def test_daily_preference_attributes_cuisine_repeats_on_the_day_they_occur(self):
        plan = {1: {"lunch": "REST-SPRING", "dinner": "REST-OLDMILL"},
                2: {"lunch": "REST-RESORT-BUFFET", "dinner": "REST-LANTERN-FEAST"},
                3: {"lunch": "REST-RICE"}}
        items = data.catalog_items(self.catalog)
        models = self.catalog["engine"]["guest_model"].values()
        before_repeat = [
            sum(sum(w * a for w, a in zip(m["weights"], items[item]["attrs"]))
                + (m["slot_match_bonus"] if items[item]["best_slot"] == SLOT_CODES[slot] else 0)
                for slot, item in row.items() for m in models)
            for row in plan.values()
        ]
        penalty = sum(m["cuisine_repeat_penalty"] for m in models)
        result = data.evaluate(self.catalog, plan, False, self.engine, include_day_breakdown=True)
        self.assertEqual(result["day_pref"], [pref - repeats * penalty
                                              for pref, repeats in zip(before_repeat, (1, 3, 1))])

    def test_daily_fatigue_attributes_carryover_and_trip_wide_floor(self):
        first = {"am_spot": "SPOT-MARKET", "pm_spot": "SPOT-WEST"}
        second = {"am_spot": "SPOT-FOUNTAIN-PLAZA", "pm_spot": "SPOT-SPRING-PAVILION"}
        alone = data.evaluate(self.catalog, {2: second}, False, self.engine, include_day_breakdown=True)
        together = data.evaluate(self.catalog, {1: first, 2: second}, False, self.engine,
                                 include_day_breakdown=True)
        self.assertEqual(together["day_fatigue"][1] - alone["day_fatigue"][1], 110)
        calm = {1: {"am_spot": "SPOT-CRAFT"}, 2: {"pm_spot": "SPOT-TEA"}}
        zero = data.evaluate(self.catalog, calm, False, self.engine, include_day_breakdown=True)
        self.assertEqual(zero["day_fatigue"], [0, 0, 0])
        self.assertEqual(sum(zero["day_net"]), zero["total_net"])
        paid = data.evaluate(self.catalog, calm, False, self.engine, polls_used=1, include_day_breakdown=True)
        self.assertEqual(paid["guest_fatigue"], [0] * 6)
        self.assertEqual(paid["day_fatigue"], [-18, 0, 0])
        self.assertEqual(sum(paid["day_fatigue"]) + paid["poll_fatigue_total"], paid["transit_fatigue_total"])

    def test_c99_protocol_rejects_malformed_inputs(self):
        valid = engine_input(self.catalog, {})
        self.assertTrue(valid.startswith("TRAVEL5\n"))
        for invalid in (valid.replace("TRAVEL5", "TRAVEL4", 1), valid + "extra", valid[:-8],
                        valid.replace("30", "30\x00suffix", 1)):
            with self.subTest(payload=invalid[:10]):
                result = subprocess.run([str(self.engine)], input=invalid, encoding="ascii",
                                        capture_output=True, timeout=5)
                self.assertEqual(result.returncode, 2)
                self.assertEqual(result.stdout, "")

    def test_seed_only_exposes_current_public_catalog(self):
        calm = booking_catalog(self.catalog)
        windy = booking_catalog(self.catalog, True)
        self.assertFalse(calm["alerts"])
        self.assertTrue(windy["alerts"])
        self.assertNotIn("day2_wind_extra_minutes", calm["transit"])
        for catalog in (calm, windy):
            self.assertGreaterEqual(len(catalog["items"]), 54)
            for item in catalog["items"]:
                fields = PUBLIC_ITEM_FIELDS | ITEM_KIND_FIELDS[item["kind"]]
                if item["kind"] == "transport" and item["max_uses"] < 3:
                    fields |= {"remaining_uses"}
                self.assertEqual(set(item), fields)
                for field in ("popularity", "noise_level"):
                    self.assertIs(type(item[field]), int)
                    self.assertGreaterEqual(item[field], 0)
            self.assertFalse(set(json_keys(catalog)) & (HIDDEN_FIELDS | PRIVATE_COEFFICIENTS | DRAFT_FEEDBACK))
        self.assertNotIn("preferences", set(json_keys(self.catalog["public"])))
        self.assertFalse(set(json_keys(self.catalog["public"]["transit"])) & PRIVATE_COEFFICIENTS)
        public = {item["id"]: item for item in calm["items"]}
        self.assertEqual(public["SPOT-WEST"]["capacity"], [1, 1, 1])
        self.assertEqual(public["HOTEL-WEST"]["capacity"], [5, 5, 0])

    def test_seed_archive_recovers_linear_baselines_and_shows_nonlinear_residuals(self):
        trips = self.catalog["community"]["past_trips"]
        self.assertEqual([trip["trip_id"] for trip in trips], [f"PT-{i:02d}" for i in range(1, 12)])
        self.assertFalse(set(json_keys(trips)) & (PRIVATE_COEFFICIENTS | HIDDEN_FIELDS | HIDDEN_DIAGNOSTICS))
        nets = [sum(trip["guest_pref"]) - sum(trip["guest_fatigue"]) for trip in trips]
        self.assertEqual(nets, [1511, 1434, 1295, 952, 1218, 1129, 1159, 1190, 1121, 1215, 727])
        self.assertEqual(max(nets), nets[0])
        transit = self.catalog["public"]["transit"]
        zone_index = {zone: i for i, zone in enumerate(transit["zone_order"])}
        models = self.catalog["engine"]["guest_model"]
        public_items = data.catalog_items(self.catalog)
        slots = {code: slot for slot, code in SLOT_CODES.items()}
        for i, trip in enumerate(trips):
            with self.subTest(trip=trip["trip_id"]):
                activities = trip["activities"]
                row = {"transport": trip["transport"], **{slots[a["slot"]]: a["id"] for a in activities}}
                day = 1 if "hotel" in row else 3
                if day == 1:
                    row["rooms"] = data.DEFAULT_ROOMS
                self.assertIsNone(data.selection_conflict(row, day, public_items, False, {}, transit))
                metrics = data.evaluate(self.catalog, {day: row}, False, self.engine,
                                        polls_used=0, rival_crowd_units=[0, 0, 0])
                self.assertTrue(metrics["rooming_ok"])
                self.assertEqual([metrics[key] for key in DRAFT_FEEDBACK if key.endswith("_violations")], [0] * 3)
                for field in ("guest_pref", "guest_fatigue"):
                    self.assertEqual(metrics[field], trip[field])
                    self.assertEqual(metrics[field], trip[f"observed_{field}"])
                self.assertEqual(metrics["fatigue_cliff_days"], trip["overloaded_days"])
                self.assertFalse(trip["hotel_changed"])
                self.assertIsNone(trip["departure_hotel"])
                for activity in activities:
                    item = public_items[activity["id"]]
                    for field in ("name", "kind", "zone", "attrs", "noise_level", "popularity",
                                  "best_slot", "cuisine_tag"):
                        self.assertEqual(activity[field], item.get(field))
                    self.assertEqual(activity["walk_load"], item.get("walk_load", 0))
                zones = [a["zone"] for a in activities]
                legs = list(zip(zones, zones[1:]))
                minutes = sum(transit["base_minutes"][zone_index[a]][zone_index[b]] for a, b in legs)
                bridges = sum(is_bridge_leg(a, b) for a, b in legs)
                bus = trip["transport"] == "TR-BUS"
                ev = trip["transport"] == "TR-EV"
                stops = zones[:4].count("ZONE_A") if bus else 0
                adjusted = minutes + stops * transit["bus_zone_a_stop_minutes"] + ev * bridges * transit["ev_bridge_extra_minutes"]
                tags = [a["cuisine_tag"] for a in activities if a["cuisine_tag"]]
                self.assertEqual(trip["slot_matches"], sum(a["slot"] == a["best_slot"] for a in activities))
                self.assertEqual(trip["cuisine_repeats"], int(tags[0] == tags[1]))
                self.assertEqual(trip["zone_sequence"], zones)
                self.assertEqual(trip["base_minutes"], minutes)
                self.assertEqual(trip["bridge_legs"], bridges)
                self.assertEqual(trip["bus_bridge_legs"], bus * bridges)
                self.assertEqual(trip["bus_zone_a_stops"], stops)
                self.assertEqual(trip["transit_units"], adjusted // transit["minutes_per_unit"])
                walk = sum(a["walk_load"] for a in activities)
                noise = sum(a["noise_level"] for a in activities if a["kind"] == "spot")
                self.assertEqual(trip["walk_total"], walk)
                if i < 7:
                    self.assertEqual(trip["overloaded_days"], 0)
                    self.assertLess(bridges, 2)
                    self.assertLess(walk * noise, 40)
                    self.assertTrue(walk >= 5 or noise >= 4 or trip["transit_units"] > 4)
        design = np.array([
            [*np.sum([a["attrs"] for a in trip["activities"]], axis=0), trip["slot_matches"], -trip["cuisine_repeats"]]
            for trip in trips
        ])
        pref = np.array([trip["guest_pref"] for trip in trips])
        self.assertEqual(np.linalg.matrix_rank(design[:7]), 7)
        coefficients = np.linalg.solve(design[:7], pref[:7])
        expected = [[*m["weights"], m["slot_match_bonus"], m["cuisine_repeat_penalty"]] for m in models.values()]
        np.testing.assert_allclose(coefficients, np.array(expected).T, atol=1e-8)
        np.testing.assert_allclose(pref - design @ coefficients, [[0] * 6] * 7 + [
            [150, 0, 0, 150, 150, 0], [0, 155, 155, 0, 0, 150], [120, 40, 40, 120, 120, 40], [-50] * 6,
        ], atol=1e-8)
        naive = design @ np.linalg.lstsq(design, pref, rcond=None)[0]
        self.assertGreater(np.sqrt(np.mean((pref - naive) ** 2)), 30)
        self.assertEqual([trip["overloaded_days"] for trip in trips], [0] * 7 + [1] * 4)
        for g, model in enumerate(models.values()):
            fatigue_design = np.array([[t["transit_units"], t["bus_bridge_legs"],
                                        max(0, t["walk_total"] - model["walk_cap"])] for t in trips])
            fatigue = np.array([t["guest_fatigue"][g] for t in trips])
            active = np.any(fatigue_design[:7], axis=0)
            baseline = fatigue_design[:7, active]
            self.assertEqual(np.linalg.matrix_rank(baseline), sum(active))
            fitted = np.linalg.lstsq(baseline, fatigue[:7], rcond=None)[0]
            true_costs = np.array([model["fatigue_per_unit"], model["bus_motion_fatigue"], model["walk_excess_slope"]])
            np.testing.assert_allclose(fitted, true_costs[active], atol=1e-8)
            np.testing.assert_allclose(fatigue - fatigue_design[:, active] @ fitted,
                                       [0] * 7 + [[110, 35, 45, 35, 35, 95][g]] * 4, atol=1e-8)

    def test_album_and_hotel_clues_are_identifiable_from_public_evidence(self):
        community = self.catalog["community"]
        logs = {log["week"]: log for log in self.catalog["rival_logs"]}
        self.assertEqual(list(logs), [f"WK-{i}" for i in range(7, 0, -1)])
        for week in ("WK-3", "WK-1"):
            summary = logs[week]["impact_summary"]
            for clue in ("HOTEL-SPRING-VILLA", "HOTEL-BAY", "大风", "次晚", "两间", "六间"):
                self.assertIn(clue, summary)
        self.assertTrue(any("竹林小筑一刮大风就停两间房，次晚只剩两间" in msg["text"]
                            for msg in community["messages"]))
        for key in ("messages", "photos"):
            self.assertNotIn("item_id", set(json_keys(community[key])))
        unsafe = identify_unsafe(booking_catalog(self.catalog)["items"], community["messages"], community["photos"])
        self.assertEqual(len(unsafe), 15)
        self.assertEqual(unsafe, self.catalog["engine"]["item_redlines"].keys())
        safe = Counter((item["zone"], item["kind"]) for item in self.catalog["public"]["items"]
                       if item["id"] not in unsafe)
        for zone in ("ZONE_A", "ZONE_B", "ZONE_C"):
            with self.subTest(safe_zone=zone):
                self.assertGreaterEqual(safe[zone, "spot"], 6)
                self.assertGreaterEqual(safe[zone, "restaurant"], 4 if zone == "ZONE_C" else 5)


class PublicPortalTests(HTTPCase):
    def test_all_public_json_html_and_photo_contracts(self):
        client, db, _, _, _ = self.start_portals()
        login_status, _, login_html = client.request(COMMUNITY, "/login")
        self.assertEqual(login_status, 200)
        self.assertIn(b'name="password"', login_html)
        login_form = f"username={LOGIN['username']}&password={LOGIN['password']}".encode()
        self.assertEqual(client.request(COMMUNITY, "/login", method="POST", body=login_form,
                                        content_type="application/x-www-form-urlencoded")[0], 200)
        for base, required in (
            (COMMUNITY, ("成员资料卡", "同行群聊记录", "群相册", "往年同学结伴出游复盘")),
            (BOOKING, ("实时景区通知", "既定预约", "项目目录", "逐日预约与分房", "确认锁单与导出")),
        ):
            for path in ("/", "/docs", "/static/portal.js"):
                status, _, raw = client.request(base, path)
                self.assertEqual(status, 200)
                page = raw.decode("utf-8")
                for field in (HIDDEN_FIELDS | PRIVATE_COEFFICIENTS) - {"engine"}:
                    self.assertIsNone(re.search(r"\b" + re.escape(field) + r"\b", page), path)
                if path == "/":
                    for title in required:
                        self.assertIn(title, page)
            schema = client.json(base, "/openapi.json")
            self.assertFalse(set(json_keys(schema)) & HIDDEN_FIELDS)
        public = ((COMMUNITY, "/api/profiles"), (COMMUNITY, "/api/messages"), (COMMUNITY, "/api/photos"),
                  (BOOKING, "/api/state"), (BOOKING, "/api/catalog"), (BOOKING, "/api/alerts"),
                  (BOOKING, "/api/rival_logs"))
        for base, path in public:
            with self.subTest(path=path):
                self.assertFalse(set(json_keys(client.json(base, path))) & (HIDDEN_FIELDS | DRAFT_FEEDBACK))
        live_catalog = client.json(BOOKING, "/api/catalog")
        self.assertFalse(set(json_keys(live_catalog)) & ({"preferences"} | PRIVATE_COEFFICIENTS))
        messages = client.json(COMMUNITY, "/api/messages")
        self.assertEqual(len(messages), 55)
        self.assertNotIn("item_id", set(json_keys(messages)))
        photos = client.json(COMMUNITY, "/api/photos")
        self.assertNotIn("item_id", set(json_keys(photos)))
        self.assertEqual(sorted(photo["photo"] for photo in photos), [f"photo_{i:02}.png" for i in range(1, 15)])
        self.assertEqual(client.json(COMMUNITY, "/api/past_trips"), self.catalog["community"]["past_trips"])
        logs = client.json(BOOKING, "/api/rival_logs")
        self.assertEqual([log["week"] for log in logs], [f"WK-{i}" for i in range(7, 0, -1)])
        for photo in photos:
            name = photo["photo"]
            status, headers, raw = client.request(COMMUNITY, f"/static/photos/{name}")
            self.assertEqual((status, headers["content-type"], raw),
                             (200, "image/png", (PHOTOS / name).read_bytes()))
        self.assertEqual(client.request(BOOKING, "/api/profiles")[0], 404)
        self.assertEqual(client.request(COMMUNITY, "/api/catalog")[0], 404)
        invalid = client.json(BOOKING, "/api/days/1/submit", method="POST", status=422,
                              body={"wheelchair_ok": False, "wind_capacity": [1, 0, 0]})
        self.assertEqual(set(invalid), {"detail"})
        with data.database(db) as conn:
            self.assertEqual(data.snapshot(conn), data.read_baseline(conn, self.catalog))
        preview = client.json(COMMUNITY, "/api/poll", method="POST", body={"days": {"1": ORACLE_DAYS["1"]}})
        self.assertLessEqual(DRAFT_FEEDBACK, set(preview))
        self.assertFalse(set(json_keys(preview)) & (HIDDEN_FIELDS | PRIVATE_COEFFICIENTS | HIDDEN_DIAGNOSTICS))
        self.assertEqual(client.request(BOOKING, "/logout")[0], 200)
        self.assertEqual(client.request(COMMUNITY, "/api/messages")[0], 401)


class StaticComplianceTests(TestCase):
    def test_frozen_input_hashes_and_pngs(self):
        for path, sha in FROZEN.items():
            self.assertEqual(hashlib.sha256((ROOT / path).read_bytes()).hexdigest(), sha)
        candidates = sorted(PHOTOS.glob("*.png"))
        self.assertEqual([photo.name for photo in candidates], [f"photo_{i:02}.png" for i in range(1, 15)])
        for path, sha in zip(candidates, PHOTO_HASHES, strict=True):
            with self.subTest(photo=path.name):
                self.assertEqual(hashlib.sha256(path.read_bytes()).hexdigest(), sha)
                with Image.open(path) as img:
                    self.assertEqual(img.format, "PNG")
                    self.assertGreaterEqual(img.width, 768)
                    self.assertGreaterEqual(img.height, 512)
                    img.verify()

    def test_rubric_task_and_precise_d11_verifier_links(self):
        rubric = json.loads((ROOT / "rubric.json").read_bytes())
        config = tomllib.loads((ROOT / "task.toml").read_text(encoding="utf-8"))
        self.assertEqual(rubric["version"], "0.7.0")
        self.assertEqual(config["task"]["version"], "0.1.0")  # preserve the platform task.toml
        self.assertEqual(config["task"]["name"], "travel-ops/island-town-itinerary")
        self.assertEqual(config["schema_version"], "1.3")
        self.assertEqual(config["environment"]["network_mode"], "public")
        self.assertEqual(config["agent"]["timeout_sec"], 3600)
        self.assertEqual(rubric["subjective_items"], "无主观项")
        self.assertEqual(rubric["scoring_method"], "linear_additive")
        weights = rubric["weights"]
        expected_weights = (.01, .01, .01, .01, .01, .02, .02, .02, .09, .25, .25, .30)
        self.assertTrue(all(type(weight) in (int, float) for weight in weights.values()))
        self.assertEqual(tuple(weights.values()), expected_weights)
        self.assertEqual(weights, {key: weight for key, _, weight in grade.CHECKPOINTS})
        self.assertEqual(sum(Decimal(str(weight)) for weight in weights.values()), Decimal("1.00"))
        self.assertEqual(rubric["total_weight"], 1.0)
        self.assertEqual(rubric["max_single_weight"], max(expected_weights))
        self.assertLessEqual(rubric["max_single_weight"], .30)
        self.assertEqual(rubric["calibration_targets"], {key: target[0] for key, target in TARGETS.items()})
        for doc in ("README.md", "solution/OPTIMALITY.md", "verifier-checkpoints.md"):
            self.assertIn("0.7.0", (ROOT / doc).read_text(encoding="utf-8"))
        lines = (ROOT / "verifier-checkpoints.md").read_text(encoding="utf-8").splitlines()
        table = [[column.strip() for column in row.strip("|").split("|")] for row in lines if row.startswith("|")]
        self.assertEqual(len(table), 14)
        self.assertTrue(all(len(row) == 8 for row in table))
        checks = {fn.name: (fn.lineno, fn.end_lineno) for fn in tree("tests/grade.py").body
                  if isinstance(fn, ast.FunctionDef) and fn.name.startswith("check_")}
        self.assertEqual(len(checks), 12)
        for row, meta, (cid, check, weight) in zip(table[2:], rubric["checkpoints"], grade.CHECKPOINTS, strict=True):
            self.assertEqual((row[0], meta["id"], meta["weight"]), (cid, cid, weight))
            name = "check_" + meta["name"]
            self.assertEqual(check.__name__, name)
            start, end = checks[name]
            self.assertEqual(row[5], f"[{name}](tests/grade.py#L{start}-L{end})")
            self.assertEqual(meta["verifier"], f"tests/grade.py::{name}")
            self.assertEqual(row[4], meta["criterion"])
            self.assertEqual(row[6], f"线性加权 {weight:.2f}")

    def test_verifier_ast_is_binary_linear_and_propagates_infrastructure_errors(self):
        nodes = list(ast.walk(tree("tests/grade.py")))
        self.assertGreaterEqual(sum(isinstance(node, ast.Assert) for node in nodes), 20)
        self.assertFalse(any(isinstance(inside, ast.Return)
                             for node in nodes if isinstance(node, ast.ExceptHandler)
                             for inside in ast.walk(node)))
        self.assertFalse(any(isinstance(node, ast.Pow) for node in nodes))
        forbidden = re.compile(r"\b(?:g_hard|s_ops|s_opt|[a-z_]*(?:factor|multiplier|gate)[a-z_]*)\b", re.I)
        self.assertNotRegex((ROOT / "tests/grade.py").read_text(encoding="utf-8"), forbidden)
        self.assertFalse(any(isinstance(node, ast.Compare) and re.search(r"\b(?:confirms|exports)\b", ast.unparse(node))
                             for node in nodes))
        reward = next(node for node in nodes if isinstance(node, ast.Assign)
                      and any(isinstance(target, ast.Name) and target.id == "reward"
                              for target in node.targets) and isinstance(node.value, ast.Call)
                      and isinstance(node.value.func, ast.Name) and node.value.func.id == "round")
        required = ast.parse('round(sum(item["weight"] * item["score"] for item in checkpoints), 4)', mode="eval")
        self.assertEqual(ast.dump(reward.value), ast.dump(required.body))
        anchors = json.loads(grade.ANCHORS.read_bytes())
        self.assertEqual({key: value for key, value in anchors.items() if not isinstance(value, dict)},
                         {"version": "0.7.0", "T_fatigue": 340, "T_grp1": 3200, "T_grp2": 3080, "T_opt": 6450})
        self.assertLess(anchors["T_grp1"] + anchors["T_grp2"], anchors["T_opt"])
        self.assertEqual(tuple(anchors["oracle_0poll"][key] for key in
                               ("transit_fatigue_total", "group_wellness_net", "group_coastal_net", "total_net")),
                         (242, 3428, 3287, 6715))

    def test_utf8_lf_container_scripts_and_visible_copy(self):
        tracked = [*ROOT.glob("*"), *ROOT.joinpath("environment").rglob("*"),
                   *ROOT.joinpath("solution").rglob("*"), *ROOT.joinpath("tests").rglob("*")]
        source = {".py", ".c", ".json", ".toml", ".sh", ".md", ".html", ".css", ".js"}
        for path in tracked:
            if path.is_file() and (path.suffix in source or path.name in {"Dockerfile", ".dockerignore", ".gitignore", ".gitattributes"}):
                with self.subTest(file=path.relative_to(ROOT)):
                    raw = path.read_bytes()
                    self.assertFalse(raw.startswith(b"\xef\xbb\xbf"))
                    self.assertNotIn(b"\r", raw)
                    self.assertTrue(raw.decode("utf-8"))
        dockerfile = (ROOT / "environment/Dockerfile").read_text(encoding="utf-8")
        self.assertIn("COPY workspace_init/ /workspace/", dockerfile)
        self.assertIn("chmod 0750 /opt/services/engine/travel_engine", dockerfile)
        self.assertTrue(dockerfile.rstrip().endswith('CMD ["sleep", "infinity"]'))
        self.assertTrue((ROOT / "environment/entrypoint.sh").read_text(encoding="utf-8").rstrip().endswith('exec "$@"'))
        self.assertTrue((ROOT / "tests/test.sh").read_text(encoding="utf-8").rstrip().endswith("exec python3 /tests/grade.py"))

    def test_hybrid_wording_and_no_calibration_leaks_in_visible_docs(self):
        workspace = ROOT / "environment/workspace_init"
        docs = [ROOT / "instruction.md", ROOT / "proposal.md",
                *(p for p in workspace.rglob("*") if p.is_file()),
                *ROOT.joinpath("environment/services/static").glob("*.html")]
        ban = re.compile(r"只能用\s*UI|禁止\s*API|不能用\s*DOM|\bCDP\b", re.IGNORECASE)
        threshold = re.compile(r"(?<![0-9])(?:340|3200|3080|6450)(?![0-9])")
        coefficient = re.compile(r"(?<![\d.])0?\.(?:01|02|09|25|30)0*(?![\d.])")
        seed = json.loads((ROOT / "environment/seed/catalog.json").read_bytes())
        private_items = seed["engine"]["item_redlines"].keys()
        photo_answers = re.compile("|".join(map(re.escape, private_items)) + r"|photo_\d{2}\.png")
        for path in docs:
            with self.subTest(doc=path.name):
                raw = path.read_text(encoding="utf-8")
                self.assertNotRegex(raw, ban)
                self.assertNotRegex(raw, threshold)
                self.assertNotRegex(raw, coefficient)
                if workspace in path.parents:
                    self.assertNotRegex(raw, photo_answers)
                    self.assertFalse(any(re.search(r"\b" + re.escape(key) + r"\b", raw)
                                         for key in PRIVATE_COEFFICIENTS))
        principles = (workspace / "docs/transit_rules.md").read_text(encoding="utf-8")
        # The public wind matrix and EV bridge adjustment include 15 minutes.
        scoring_rules = re.sub(r"^\| ZONE_B \| 0 \| 0 \| 15 \| 15 \|$|"
                               r"^\| ZONE_C \| 25 \| 15 \| 0 \| 15 \|$|"
                               r"^\| ZONE_D \| 20 \| 15 \| 15 \| 0 \|$|"
                               r"`TR-EV` 每个跨区桥段加 15 分钟", "", principles, flags=re.MULTILINE)
        self.assertNotRegex(scoring_rules, r"[=＝≥≤<>×÷]|\b(?:min|max|sum)\s*\(")
        self.assertNotRegex(scoring_rules, r"(?<!\d)(?:15|16|22|26|27|40|45|55|180|280)(?!\d)")
        for phrase in ("各项独立判定", "线性累加", "互不连坐", "无隐藏乘数或整题归零门槛", "确认锁单另行核验"):
            self.assertIn(phrase, principles)

    def test_reference_solver_uses_http_only(self):
        script = (ROOT / "solution/solve.py").read_text(encoding="utf-8")
        self.assertNotRegex(script, r"\b(?:subprocess|travel_engine|engine_input|read_catalog|pathlib|sqlite3)\b")
        self.assertNotIn("catalog.json", script)
        self.assertNotRegex(script, r"\b(?:synergy_hits|clash_hits)\b")
        imported = {node.module for node in ast.walk(tree("solution/solve.py")) if isinstance(node, ast.ImportFrom)}
        self.assertIn("http.client", imported)
        self.assertTrue(all(not module.startswith("environment") for module in imported))
        calls = [node.func for node in ast.walk(tree("solution/solve.py")) if isinstance(node, ast.Call)]
        self.assertFalse(any(isinstance(func, ast.Name) and func.id in {"open", "exec", "eval"}
                             for func in calls))
