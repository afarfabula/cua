"""Private booking state, replay, and artifact formats shared with the verifier."""

import csv
import io
import json
import os
import re
import sqlite3
import stat
import subprocess
import tempfile
from contextlib import contextmanager
from pathlib import Path

from environment.seed.init_db import (
    SLOTS, SLOT_CODES, baseline_snapshot, canonical_json, engine_input, is_bridge_leg, item_capacity,
)

SPA_ID = "BOOK-SPA-01"
DAYS = (1, 2, 3)
POLL_LIMIT = 4
POLL_FATIGUE = 3
DEFAULT_ROOMS = [["G1", "G2"], ["G3", "G4"], ["G5", "G6"]]
SLOT_KINDS = dict(zip(SLOTS, ("transport", "spot", "restaurant", "spot", "restaurant", "hotel")))
CSV_NAME, GUEST_NAME = "itinerary.csv", "guest_check.json"
CSV_FIELDS = ("day", "reservation_code", *SLOTS, "rooms")
DB_PATH = Path(os.environ.get("TRAVEL_DB", "/var/lib/travel-ops/travel.db"))
ENGINE_PATH = Path(os.environ.get("TRAVEL_ENGINE", "/opt/services/engine/travel_engine"))
OUTPUT_DIR = Path(os.environ.get("TRAVEL_OUTPUT", "/workspace/output"))
CLEAN_DB = Path("/opt/services/clean_state/db/travel.db")
DAY_CODE = re.compile(r"BK-D([1-3])-[0-9A-F]{12}")
CONFIRM_CODE = re.compile(r"CONF-[0-9A-F]{12}")
PERSONAL_REDLINE = ("accessibility", "shellfish", "boat", "pork_alcohol", "nuts", None)
READ_TABLES = {
    "booked_days": "SELECT * FROM booked_days ORDER BY day",
    "protected_bookings": "SELECT * FROM protected_bookings ORDER BY booking_id",
    "audit": "SELECT * FROM audit ORDER BY seq",
    "confirmations": "SELECT * FROM confirmations ORDER BY seq",
}
METRIC_INTS = {
    "accessibility_violations", "boat_violations", "dietary_violations",
    "transit_fatigue_total", "group_wellness_net", "group_coastal_net", "total_net",
    "fatigue_cliff_days", "polls_used", "poll_fatigue_total",
}
METRIC_BOOLS = {"rooming_ok", "open_schedule_ok"}
METRIC_VECTORS = {"guest_fatigue", "guest_pref", "guest_net"}
DAY_METRIC_VECTORS = {"day_pref", "day_fatigue", "day_net"}


class InfraError(RuntimeError):
    """The environment cannot produce trustworthy evidence."""


@contextmanager
def database(path=DB_PATH, *, write=False):
    mode = "rw" if write else "ro"
    db = None
    try:
        db = sqlite3.connect(f"{Path(path).resolve().as_uri()}?mode={mode}", uri=True, timeout=10)
        db.row_factory = sqlite3.Row
        db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
        with db:
            yield db
    except (OSError, sqlite3.Error) as exc:
        raise InfraError(f"SQLite unavailable or invalid at {path}") from exc
    finally:
        if db is not None:
            db.close()


def snapshot(db):
    states = [dict(row) for row in db.execute("SELECT session_started, wind_alert FROM booking_state")]
    if len(states) != 1:
        raise InfraError("Expected exactly one booking state")
    return {"state": states[0], **{key: [dict(row) for row in db.execute(query)]
                                   for key, query in READ_TABLES.items()}}


def read_meta(db):
    row = db.execute("SELECT polls_used, rival_mode, rival_crowd_units FROM meta").fetchone()
    if row is None:
        raise InfraError("Missing booking metadata")
    return {**dict(row), "rival_crowd_units": decode_db_json(row["rival_crowd_units"])}


def poll_status(polls_used):
    return {"polls_used": polls_used, "polls_remaining": POLL_LIMIT - polls_used}


def next_rival(mode, crowd, day, selection, items):
    if day != 1 and (day != 2 or mode != "calm_split"):
        return mode, crowd
    heat = sum(items[selection[slot]]["popularity"] for slot in SLOTS[1:5])
    van = selection["transport"] == "TR-VAN-ACCESS"
    if day == 1:
        collision = heat >= 27 or (selection["hotel"] == "HOTEL-BAY" and heat >= 22) or van
        return ("counter_shift", [0, 5, 5]) if collision else ("calm_split", [0, 0, 0])
    collision = (heat >= 26 or van
                 or any(items[selection[slot]]["zone"] == "ZONE_C" for slot in SLOTS[1:]))
    return ("day3_rival_lock", [0, 0, 4]) if collision else ("day3_clear", [0, 0, 0])


def store_rival(db, mode, crowd):
    db.execute("UPDATE meta SET rival_mode=?, rival_crowd_units=? WHERE singleton=1",
               (mode, canonical_json(crowd)))


def read_baseline(db, catalog):
    row = db.execute("SELECT schema_version, snapshot_json FROM baseline_snapshot WHERE singleton=1").fetchone()
    expected = baseline_snapshot(catalog)
    if row is None or row["schema_version"] != catalog["schema_version"]:
        raise InfraError("Missing or incompatible booking baseline")
    if decode_db_json(row["snapshot_json"]) != expected:
        raise InfraError("Booking baseline differs from the seed catalog")
    return expected


def slots_for(day):
    return SLOTS if day in (1, 2) else SLOTS[:-1]


def valid_rooms(rooms, guests):
    return (isinstance(rooms, list) and len(rooms) == 3
            and all(isinstance(room, list) and len(room) == 2
                    and all(isinstance(guest, str) for guest in room) for room in rooms)
            and sorted(guest for room in rooms for guest in room) == sorted(guests))


def catalog_items(catalog):
    return {item["id"]: item for item in catalog["public"]["items"]}


def valid_selection(selection, day, items):
    return all(isinstance(selection.get(slot), str) and selection[slot] in items
               and items[selection[slot]]["kind"] == SLOT_KINDS[slot] for slot in slots_for(day))


def selection_conflict(selection, day, items, wind, previous, transit, rival_mode="pending"):
    for slot in slots_for(day):
        item = items[selection[slot]]
        if item_capacity(item, day, wind, rival_mode) < (3 if slot == "hotel" else 1):
            return f"{item['name']} 的 Day {day} 可预约名额不足，请刷新目录。"
        if item["kind"] in {"spot", "restaurant"} and SLOT_CODES[slot] not in item["open_slots"]:
            return f"{item['name']} 在 {SLOT_CODES[slot]} 时段不开放。"
        if sum(item["id"] in saved.values() for saved in previous.values()) >= item.get("max_uses", 3):
            return f"{item['name']} 已达到本次行程的预约天数上限。"

    if day == 2 and wind and transit["ev_bridge_blocked_day2"] and selection["transport"] == "TR-EV":
        route = [items[selection[slot]]["zone"] for slot in slots_for(day)[1:]]
        if day - 1 in previous:
            route.insert(0, items[previous[day - 1]["hotel"]]["zone"])
        spa = transit["spa_connection"]
        pm_zone = items[selection[spa["slot"]]]["zone"]
        legs = [*zip(route, route[1:]), (pm_zone, spa["zone"]), (spa["zone"], pm_zone)]
        if any(is_bridge_leg(origin, destination) for origin, destination in legs):
            return "Day 2 大风管控期间，低地板电瓶车不能走涉及南岸或东湾的跨区桥段，请更换交通或路线。"
    return None


def plan_from(rows):
    plan = {}
    for row in rows:
        day = row["day"]
        selection = {slot: row[slot] for slot in slots_for(day)}
        if day < 3:
            rooms = decode_db_json(row["rooms_json"])
            if (type(rooms) is not list or len(rooms) > 3
                    or any(type(room) is not list or len(room) > 2
                           or any(guest is not None and type(guest) is not str for guest in room)
                           for room in rooms)):
                raise InfraError("Invalid recorded room structure")
            selection["rooms"] = rooms
        plan[day] = selection
    return plan


def public_days(rows):
    plan = plan_from(rows)
    return [{"day": row["day"], "reservation_code": row["reservation_code"], **plan[row["day"]]}
            for row in rows]


def add_audit(db, action, entity, *, before=None, after=None):
    db.execute("INSERT INTO audit (action, entity_id, before_json, after_json) VALUES (?, ?, ?, ?)",
               (action, str(entity), None if before is None else canonical_json(before),
                None if after is None else canonical_json(after)))


def replay_days(state, catalog):
    """Replay Day submissions independently of confirmation and protected-order evidence."""
    rows = state["booked_days"]
    plan = plan_from(rows)
    items = catalog_items(catalog)
    transit = catalog["public"]["transit"]
    previous = {}
    mode, crowd = "pending", [0, 0, 0]
    events = [event for event in state["audit"] if event["action"] == "book_day"]
    if len(events) != len(rows):
        return False
    for day, (event, row) in enumerate(zip(events, rows), 1):
        saved = decode_db_json(event["after_json"]) if event["after_json"] is not None else None
        if (row["day"] != day or event["entity_id"] != str(day) or event["before_json"] is not None
                or canonical_json(saved) != canonical_json(row) or row["wind_alert"] != int(day > 1)):
            return False
        code = DAY_CODE.fullmatch(row["reservation_code"])
        if not code or int(code[1]) != day:
            return False
        if (not valid_selection(plan[day], day, items)
                or selection_conflict(plan[day], day, items, day > 1, previous, transit, mode)):
            return False
        previous[day] = plan[day]
        mode, crowd = next_rival(mode, crowd, day, plan[day], items)
    return state["state"]["wind_alert"] == int(bool(rows))


def _object_without_duplicates(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"Repeated JSON key: {key}")
        result[key] = value
    return result


def _invalid_constant(value):
    raise ValueError(f"Invalid JSON constant: {value}")


def parse_json(raw):
    return json.loads(raw, object_pairs_hook=_object_without_duplicates, parse_constant=_invalid_constant)


def decode_db_json(raw):
    try:
        return parse_json(raw)
    except (TypeError, ValueError, RecursionError) as exc:
        raise InfraError("Invalid JSON in booking database") from exc


def evaluate(catalog, plan, wind, engine=ENGINE_PATH, *, polls_used=0,
             rival_crowd_units=(0, 0, 0), rival_mode="pending", include_day_breakdown=False):
    try:
        raw = engine_input(catalog, plan, wind, polls_used=polls_used,
                           rival_crowd_units=rival_crowd_units, rival_mode=rival_mode)
        proc = subprocess.run([str(engine)], input=raw, encoding="ascii", capture_output=True,
                              check=True, timeout=10)
        metrics = parse_json(proc.stdout)
        vectors = {**dict.fromkeys(METRIC_VECTORS, len(PERSONAL_REDLINE)),
                   **dict.fromkeys(DAY_METRIC_VECTORS, len(DAYS))}
        if type(metrics) is not dict or set(metrics) != METRIC_INTS | METRIC_BOOLS | vectors.keys():
            raise ValueError("Unexpected engine result schema")
        if (any(type(metrics[key]) is not int for key in METRIC_INTS)
                or any(type(metrics[key]) is not bool for key in METRIC_BOOLS)
                or any(type(metrics[key]) is not list or len(metrics[key]) != size
                       or any(type(n) is not int for n in metrics[key]) for key, size in vectors.items())):
            raise ValueError("Unexpected engine result types")
        pref, fatigue, net = (metrics[k] for k in ("guest_pref", "guest_fatigue", "guest_net"))
        day_pref, day_fatigue, day_net = (metrics[k] for k in ("day_pref", "day_fatigue", "day_net"))
        if (net != [p - f for p, f in zip(pref, fatigue)]
                or day_net != [p - f for p, f in zip(day_pref, day_fatigue)]
                or sum(day_pref) != sum(pref)
                or sum(day_fatigue) + metrics["poll_fatigue_total"] != sum(fatigue)
                or metrics["transit_fatigue_total"] != sum(fatigue) or min(fatigue) < 0
                or metrics["group_wellness_net"] != net[0] + net[3] + net[4]
                or metrics["group_coastal_net"] != net[1] + net[2] + net[5]
                or metrics["total_net"] != sum(net)
                or not 0 <= metrics["fatigue_cliff_days"] <= 3
                or metrics["polls_used"] != polls_used
                or metrics["poll_fatigue_total"] != polls_used * POLL_FATIGUE * len(fatigue)
                or any(metrics[key] < 0 for key in METRIC_INTS if key.endswith("_violations"))):
            raise ValueError("Inconsistent engine result")
    except (OSError, ValueError, KeyError, TypeError, RecursionError, subprocess.SubprocessError) as exc:
        raise InfraError("Travel engine failed or returned invalid metrics") from exc
    if not include_day_breakdown:
        # Confirmation snapshots use the original aggregate metric fields.
        for key in DAY_METRIC_VECTORS:
            del metrics[key]
    return metrics


def itinerary_rows(rows):
    return [list(CSV_FIELDS), *[
        ["" if row[key] is None else str(row[key]) for key in (*CSV_FIELDS[:-1], "rooms_json")]
        for row in rows
    ]]


def itinerary_csv(rows):
    buffer = io.StringIO(newline="")
    csv.writer(buffer, lineterminator="\n").writerows(itinerary_rows(rows))
    return buffer.getvalue()


def guest_check(catalog, plan, metrics):
    guests = catalog["public"]["guest_order"]
    flags = catalog["engine"]["item_redlines"]
    selected = [selection[slot] for day, selection in plan.items() for slot in slots_for(day)]
    nights = [plan.get(day, {}).get("rooms", []) for day in (1, 2)]
    conflict = any(set(room) == {"G4", "G6"} for night in nights for room in night)
    return {"guests": [
        {"id": guest,
         "personal_redline_ok": all(PERSONAL_REDLINE[g] not in flags.get(item, ()) for item in selected),
         "pairing_ok": guest not in {"G4", "G6"} or not conflict,
         "rooms": [next((i for i, room in enumerate(night, 1) if guest in room), None) for night in nights],
         "preference": metrics["guest_pref"][g], "fatigue": metrics["guest_fatigue"][g],
         "net": metrics["guest_net"][g]} for g, guest in enumerate(guests)
    ], "total_net": metrics["total_net"]}


def artifact_text(path):
    # Reject symlinks and special files before opening. O_NOFOLLOW also protects
    # the final path component from replacement between the metadata check and open.
    if path.parent.is_symlink() or not stat.S_ISREG(path.lstat().st_mode):
        raise ValueError("Expected a regular artifact file")
    fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0)
                 | getattr(os, "O_NONBLOCK", 0))
    with os.fdopen(fd, "rb") as source:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise ValueError("Expected a regular artifact file")
        return source.read().decode("utf-8")


def csv_matches(path, rows):
    matched = False
    try:
        actual = list(csv.reader(io.StringIO(artifact_text(path), newline=""), strict=True))
        expected = itinerary_rows(rows)
        if len(actual) == len(expected) and actual[0] == expected[0]:
            matched = all(
                len(row) == len(want) and row[:-1] == want[:-1]
                and (row[-1] == "" if want[-1] == "" else
                     canonical_json(parse_json(row[-1])) == canonical_json(parse_json(want[-1])))
                for row, want in zip(actual[1:], expected[1:])
            )
    except (OSError, ValueError, csv.Error, RecursionError):
        matched = False
    return matched


def json_matches(path, expected):
    matched = False
    try:
        matched = canonical_json(parse_json(artifact_text(path))) == canonical_json(expected)
    except (OSError, ValueError, RecursionError):
        matched = False
    return matched


def write_artifacts(output, rows, guest_data):
    output.mkdir(parents=True, exist_ok=True)
    if output.is_symlink():
        raise OSError("Output directory must not be a symlink")
    payloads = ((CSV_NAME, itinerary_csv(rows)), (GUEST_NAME, canonical_json(guest_data) + "\n"))
    staged = []
    try:
        for name, content in payloads:
            with tempfile.NamedTemporaryFile(dir=output, delete=False, mode="w",
                                             encoding="utf-8", newline="\n") as target:
                path = Path(target.name)
                staged.append((path, output / name))
                target.write(content)
            path.chmod(0o644)
        for path, target in staged:
            path.replace(target)
    finally:
        for path, _ in staged:
            path.unlink(missing_ok=True)
