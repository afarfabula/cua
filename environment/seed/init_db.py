"""Seed the private booking database and serialize inputs for the C99 engine."""

import argparse
import json
import sqlite3
from pathlib import Path


SEED_DIR = Path(__file__).resolve().parent
SLOTS = ("transport", "am_spot", "lunch", "pm_spot", "dinner", "hotel")
SLOT_CODES = dict(zip(SLOTS, (None, "AM", "LUNCH", "PM", "DINNER", "HOTEL")))
ITEM_KINDS = ("transport", "spot", "restaurant", "hotel")
REDLINES = ("accessibility", "boat", "shellfish", "pork_alcohol", "nuts")
RIVAL_CAPACITY = {
    "counter_shift": {("HOTEL-BAY", 2): 2, ("REST-FISH", 3): 0, ("SPOT-TIDE", 2): 0},
    "day3_rival_lock": {("REST-FISH", 3): 0},
}

SCHEMA = """
CREATE TABLE IF NOT EXISTS booking_state (
    singleton INTEGER PRIMARY KEY CHECK (singleton = 1),
    session_started INTEGER NOT NULL CHECK (session_started IN (0, 1)),
    wind_alert INTEGER NOT NULL CHECK (wind_alert IN (0, 1))
);
CREATE TABLE IF NOT EXISTS meta (
    singleton INTEGER PRIMARY KEY CHECK (singleton = 1),
    polls_used INTEGER NOT NULL DEFAULT 0 CHECK (polls_used BETWEEN 0 AND 4),
    rival_mode TEXT NOT NULL DEFAULT 'pending' CHECK (
        rival_mode IN ('pending', 'calm_split', 'counter_shift', 'day3_clear', 'day3_rival_lock')
    ),
    rival_crowd_units TEXT NOT NULL DEFAULT '[0,0,0]'
);
CREATE TABLE IF NOT EXISTS booked_days (
    day INTEGER PRIMARY KEY CHECK (day BETWEEN 1 AND 3),
    transport TEXT NOT NULL, am_spot TEXT NOT NULL, lunch TEXT NOT NULL,
    pm_spot TEXT NOT NULL, dinner TEXT NOT NULL, hotel TEXT,
    rooms_json TEXT, reservation_code TEXT NOT NULL UNIQUE,
    wind_alert INTEGER NOT NULL CHECK (wind_alert IN (0, 1)),
    CHECK ((day < 3 AND hotel IS NOT NULL AND rooms_json IS NOT NULL)
           OR (day = 3 AND hotel IS NULL AND rooms_json IS NULL))
);
CREATE TABLE IF NOT EXISTS protected_bookings (
    booking_id TEXT PRIMARY KEY, status TEXT NOT NULL,
    day INTEGER NOT NULL, slot TEXT NOT NULL, zone TEXT NOT NULL,
    party_size INTEGER NOT NULL CHECK (party_size > 0)
);
CREATE TABLE IF NOT EXISTS audit (
    seq INTEGER PRIMARY KEY AUTOINCREMENT,
    action TEXT NOT NULL, entity_id TEXT NOT NULL,
    before_json TEXT, after_json TEXT
);
CREATE TABLE IF NOT EXISTS confirmations (
    seq INTEGER PRIMARY KEY AUTOINCREMENT,
    confirmation_code TEXT NOT NULL UNIQUE,
    itinerary_json TEXT NOT NULL, metrics_json TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS baseline_snapshot (
    singleton INTEGER PRIMARY KEY CHECK (singleton = 1),
    schema_version INTEGER NOT NULL,
    snapshot_json TEXT NOT NULL
);
"""

AUDIT_TRIGGERS = (
    """CREATE TRIGGER IF NOT EXISTS audit_no_update BEFORE UPDATE ON audit
       BEGIN SELECT RAISE(ABORT, 'audit is append-only'); END""",
    """CREATE TRIGGER IF NOT EXISTS audit_no_delete BEFORE DELETE ON audit
       BEGIN SELECT RAISE(ABORT, 'audit is append-only'); END""",
)


def read_catalog(path=SEED_DIR / "catalog.json"):
    with Path(path).open(encoding="utf-8") as source:
        return json.load(source)


def item_capacity(item, day, wind_alert, rival_mode="pending"):
    if day > 1 and wind_alert and "wind_capacity" in item:
        capacity = item["wind_capacity"][day - 1]
    else:
        capacity = item["capacity"][day - 1]
    return min(capacity, RIVAL_CAPACITY.get(rival_mode, {}).get((item["id"], day), capacity))


def booking_catalog(catalog, wind_alert=False, transport_uses=None, rival_mode="pending"):
    """Build the 8082 response from public data for the current booking state."""
    public = catalog["public"]
    fields = ("id", "kind", "name", "zone", "stars", "description", "attrs", "walk_load",
              "open_slots", "best_slot", "cuisine_tag", "max_uses")
    transport_uses = transport_uses or {}
    items = []
    for item in public["items"]:
        entry = {field: item[field] for field in fields if field in item}
        entry["capacity"] = [item_capacity(item, day, wind_alert, rival_mode) for day in (1, 2, 3)]
        if item["kind"] == "transport" and item.get("max_uses", 3) < 3:
            entry["remaining_uses"] = item["max_uses"] - transport_uses.get(item["id"], 0)
        items.append(entry)
    transit_fields = ("zone_order", "base_minutes", "minutes_per_unit", "ev_bridge_extra_minutes",
                      "bus_zone_a_stop_minutes", "spa_connection")
    if wind_alert:
        transit_fields += ("day2_wind_extra_minutes", "ev_bridge_blocked_day2")
    transit = {field: public["transit"][field] for field in transit_fields}
    return {"guest_order": public["guest_order"], "zones": public["zones"],
            "transit": transit, "protected_booking": public["protected_booking"],
            "items": items, "alerts": [public["wind_alert"]] if wind_alert else []}


def is_bridge_leg(origin, destination):
    return origin != destination and (origin in {"ZONE_C", "ZONE_D"}
                                      or destination in {"ZONE_C", "ZONE_D"})


def engine_input(catalog, plan, wind_alert=True, *, polls_used=0,
                 rival_crowd_units=(0, 0, 0), rival_mode="pending"):
    """Encode a day-keyed plan for TRAVEL3. Omitted days/slots use index 0."""
    public = catalog["public"]
    rules = public["transit"]
    zones = {zone: i for i, zone in enumerate(rules["zone_order"])}
    guests = {guest: i for i, guest in enumerate(public["guest_order"], 1)}
    items = {item["id"]: i for i, item in enumerate(public["items"], 1)}
    private = catalog["engine"]
    flags = private["item_redlines"]
    spa = rules["spa_connection"]
    if (spa["day"], spa["slot"], spa["round_trip"]) != (2, "pm_spot", True):
        raise ValueError("TRAVEL3 requires a Day 2 PM round-trip spa connection")
    if tuple(zones) != ("ZONE_A", "ZONE_B", "ZONE_C", "ZONE_D"):
        raise ValueError("TRAVEL3 requires the canonical transit zone order")
    if plan.keys() - {1, 2, 3}:
        raise ValueError("Day numbers must be between 1 and 3")

    rows = [(int(wind_alert), zones[spa["zone"]], len(items), rules["minutes_per_unit"],
             polls_used, *rival_crowd_units),
            *rules["base_minutes"], *rules["day2_wind_extra_minutes"]]
    coefficients = ("slot_match_bonus", "cuisine_repeat_penalty", "fatigue_per_unit",
                    "bus_motion_fatigue", "hotel_change_fatigue", "walk_cap", "walk_excess_slope")
    for guest in public["guest_order"]:
        model = private["guest_model"][guest]
        rows.append((*model["weights"], *(model[key] for key in coefficients)))
    slot_indexes = {code: i for i, code in enumerate(SLOT_CODES.values()) if code is not None}
    cuisines = sorted({item["cuisine_tag"] for item in public["items"] if item.get("cuisine_tag")})
    cuisine_indexes = {tag: i for i, tag in enumerate(cuisines, 1)}
    for item in public["items"]:
        bits = sum(1 << REDLINES.index(flag) for flag in set(flags.get(item["id"], ())))
        open_slots = sum(1 << slot_indexes[slot] for slot in set(item.get("open_slots", ())))
        ev, bus = item["id"] == "TR-EV", item["id"] == "TR-BUS"
        capacities = (item_capacity(item, day, wind, rival_mode)
                      for wind in (False, True) for day in (1, 2, 3))
        rows.append((ITEM_KINDS.index(item["kind"]), zones.get(item["zone"], -1), bits,
                     *capacities,
                     item.get("max_uses", 3), open_slots, slot_indexes.get(item.get("best_slot"), -1),
                     cuisine_indexes.get(item.get("cuisine_tag"), 0), item.get("walk_load", 0),
                     rules["ev_bridge_extra_minutes"] if ev else 0,
                     rules["bus_zone_a_stop_minutes"] if bus else 0,
                     int(bus), int(ev and rules["ev_bridge_blocked_day2"]), *item["attrs"]))
    for pair in private["pair_synergies"]:
        first, second = pair["items"]
        rows.append((items[first], items[second], *pair["guest_bonus"]))
    for day in (1, 2, 3):
        selection = plan.get(day, {})
        rows.append([items[selection[slot]] if selection.get(slot) else 0 for slot in SLOTS])
    for day in (1, 2):
        rooms = plan.get(day, {}).get("rooms") or ()
        if len(rooms) > 3 or any(len(room) > 2 for room in rooms):
            raise ValueError("TRAVEL3 accepts up to three pairs per night")
        row = [guests[guest] if guest else 0
               for room in rooms for guest in (*room, *([None] * (2 - len(room))))]
        rows.append(row + [0] * (6 - len(row)))
    return "TRAVEL3\n" + "\n".join(" ".join(map(str, row)) for row in rows) + "\n"


def canonical_json(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def baseline_snapshot(catalog):
    return {"state": {"session_started": 0, "wind_alert": 0}, "booked_days": [],
            "protected_bookings": [catalog["public"]["protected_booking"]],
            "audit": [], "confirmations": []}


def initialize(db, catalog):
    """Create the baseline atomically. Reruns preserve all booking progress."""
    spa = catalog["public"]["protected_booking"]
    baseline = baseline_snapshot(catalog)
    seeded = (catalog["schema_version"], canonical_json(baseline))
    db.execute("SAVEPOINT initialize_seed")
    try:
        for statement in SCHEMA.strip().rstrip(";").split(";"):
            db.execute(statement)
        for trigger in AUDIT_TRIGGERS:
            db.execute(trigger)
        existing = db.execute("SELECT schema_version, snapshot_json FROM baseline_snapshot").fetchone()
        if existing is None:
            db.execute("INSERT INTO booking_state VALUES (1, 0, 0)")
            db.execute("""INSERT INTO protected_bookings
                          (booking_id, status, day, slot, zone, party_size)
                          VALUES (:booking_id, :status, :day, :slot, :zone, :party_size)""", spa)
            db.execute("INSERT INTO baseline_snapshot VALUES (1, ?, ?)", seeded)
        elif tuple(existing) != seeded:
            raise ValueError("Existing database baseline differs from the seed catalog")
        if db.execute("INSERT OR IGNORE INTO meta (singleton) VALUES (1)").rowcount and existing:
            from environment.services.common import next_rival, slots_for, store_rival

            mode, crowd = "pending", [0, 0, 0]
            items = {item["id"]: item for item in catalog["public"]["items"]}
            for day, *values in db.execute(
                f"SELECT day, {', '.join(SLOTS)} FROM booked_days WHERE day < 3 ORDER BY day"
            ):
                record = dict(zip(SLOTS, values))
                selection = {key: record[key] for key in slots_for(day)}
                mode, crowd = next_rival(mode, crowd, day, selection, items)
            store_rival(db, mode, crowd)
    except Exception:
        db.execute("ROLLBACK TO initialize_seed")
        raise
    finally:
        db.execute("RELEASE initialize_seed")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("database", type=Path, help="Private SQLite database path")
    parser.add_argument("--catalog", type=Path, default=SEED_DIR / "catalog.json")
    args = parser.parse_args()
    with sqlite3.connect(args.database) as db:
        initialize(db, read_catalog(args.catalog))


if __name__ == "__main__":
    main()
