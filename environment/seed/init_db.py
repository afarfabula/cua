"""Seed the private booking database and serialize inputs for the C99 engine."""

import argparse
import json
import sqlite3
from pathlib import Path


SEED_DIR = Path(__file__).resolve().parent
SLOTS = ("transport", "am_spot", "lunch", "pm_spot", "dinner", "hotel")
ITEM_KINDS = ("transport", "spot", "restaurant", "hotel")
REDLINES = ("accessibility", "boat", "shellfish", "pork_alcohol", "nuts")

SCHEMA = """
CREATE TABLE IF NOT EXISTS booking_state (
    singleton INTEGER PRIMARY KEY CHECK (singleton = 1),
    session_started INTEGER NOT NULL CHECK (session_started IN (0, 1)),
    wind_alert INTEGER NOT NULL CHECK (wind_alert IN (0, 1))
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


def item_capacity(item, day, wind_alert):
    if day > 1 and wind_alert and "wind_capacity" in item:
        return item["wind_capacity"][day - 1]
    return item["capacity"][day - 1]


def booking_catalog(catalog, wind_alert=False):
    """Build the 8082 response from public data for the current booking state."""
    public = catalog["public"]
    fields = ("id", "kind", "name", "zone", "stars", "description", "preferences")
    items = [{**{field: item[field] for field in fields},
              "capacity": [item_capacity(item, day, wind_alert) for day in (1, 2, 3)]}
             for item in public["items"]]
    transit = dict(public["transit"])
    if not wind_alert:
        del transit["day2_wind_extra_minutes"]
    return {"guest_order": public["guest_order"], "zones": public["zones"],
            "transit": transit, "protected_booking": public["protected_booking"],
            "items": items, "alerts": [public["wind_alert"]] if wind_alert else []}


def transit_units(catalog):
    rules = catalog["public"]["transit"]
    minutes_per_unit = rules["minutes_per_unit"]
    matrices = (rules["base_minutes"], rules["day2_wind_extra_minutes"])
    if minutes_per_unit <= 0 or any(minutes % minutes_per_unit for matrix in matrices
                                    for row in matrix for minutes in row):
        raise ValueError("Transit minutes must convert exactly to integer fatigue units")
    return tuple(tuple(tuple(minutes // minutes_per_unit for minutes in row) for row in matrix)
                 for matrix in matrices)


def engine_input(catalog, plan, wind_alert=True):
    """Encode a day-keyed plan for TRAVEL1. Omitted days/slots use index 0."""
    public = catalog["public"]
    rules = public["transit"]
    zones = {zone: i for i, zone in enumerate(rules["zone_order"])}
    guests = {guest: i for i, guest in enumerate(public["guest_order"], 1)}
    items = {item["id"]: i for i, item in enumerate(public["items"], 1)}
    flags = catalog["engine"]["item_redlines"]
    spa = rules["spa_connection"]
    if (spa["day"], spa["slot"], spa["round_trip"]) != (2, "pm_spot", True):
        raise ValueError("TRAVEL1 requires a Day 2 PM round-trip spa connection")
    if plan.keys() - {1, 2, 3}:
        raise ValueError("Day numbers must be between 1 and 3")

    rows = [(int(wind_alert), zones[spa["zone"]], len(items))]
    for matrix in transit_units(catalog):
        rows.extend(matrix)
    rows.extend((rules["guest_fatigue_per_unit"], rules["hotel_change_fatigue"]))
    for item in public["items"]:
        bits = sum(1 << REDLINES.index(flag) for flag in set(flags.get(item["id"], ())))
        rows.append((ITEM_KINDS.index(item["kind"]), zones.get(item["zone"], -1), bits,
                     *item["capacity"], *item.get("wind_capacity", item["capacity"]),
                     *item["preferences"]))
    for day in (1, 2, 3):
        selection = plan.get(day, {})
        rows.append([items[selection[slot]] if selection.get(slot) else 0 for slot in SLOTS])
    for day in (1, 2):
        rooms = plan.get(day, {}).get("rooms") or ()
        if len(rooms) > 3 or any(len(room) > 2 for room in rooms):
            raise ValueError("TRAVEL1 accepts up to three pairs per night")
        row = [guests[guest] if guest else 0
               for room in rooms for guest in (*room, *([None] * (2 - len(room))))]
        rows.append(row + [0] * (6 - len(row)))
    return "TRAVEL1\n" + "\n".join(" ".join(map(str, row)) for row in rows) + "\n"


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
