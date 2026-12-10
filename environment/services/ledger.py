"""SQLite session state, export schemas, and deterministic ledger projection."""

import csv
import io
import json
import os
import sqlite3
import tempfile
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

from engine_bridge import evaluate_hotel
from hotel_model import HOLIDAY, PHYSICAL, ROOMS, ROUNDS, SEED, market, prepaid


FIELDS = (
    "round", "room_type", "direct_price_cny", "ota_price_cny", "overbook_cap", "rival_ota_response_cny",
    "booked_room_nights", "cancelled_room_nights", "walked_rooms", "gross_revenue_cny",
    "channel_commission_cny", "walk_compensation_cny", "net_revenue_cny",
)
CSV_NAME = "rate_allotment_plan.csv"
JSON_NAME = "revpar_summary.json"

SCHEMA = """
CREATE TABLE session_state (
  id INTEGER PRIMARY KEY CHECK (id = 1), session_started_at REAL, stage2_started_at REAL, stage3_started_at REAL,
  reservation_reads INTEGER NOT NULL DEFAULT 0, release_ops INTEGER NOT NULL DEFAULT 0,
  invalid_strikes INTEGER NOT NULL DEFAULT 0, corp_block_violated INTEGER NOT NULL DEFAULT 0,
  heatmap_viewed INTEGER NOT NULL DEFAULT 0, history_viewed INTEGER NOT NULL DEFAULT 0,
  confirm_ops INTEGER NOT NULL DEFAULT 0, export_ops INTEGER NOT NULL DEFAULT 0
);
INSERT INTO session_state(id) VALUES (1);
CREATE TABLE reservations (
  id TEXT PRIMARY KEY, kind INTEGER NOT NULL, rooms INTEGER NOT NULL, start INTEGER NOT NULL, length INTEGER NOT NULL,
  unit_price INTEGER NOT NULL, status TEXT NOT NULL, payment_due_at TEXT, protected INTEGER NOT NULL
);
CREATE TABLE releases (reservation_id TEXT PRIMARY KEY REFERENCES reservations, released_at REAL NOT NULL);
CREATE TABLE rounds (position INTEGER PRIMARY KEY CHECK (position BETWEEN 0 AND 2), actions TEXT NOT NULL, published_at REAL NOT NULL);
CREATE TABLE ledger (position INTEGER PRIMARY KEY, payload TEXT NOT NULL);
CREATE TABLE settlement (id INTEGER PRIMARY KEY CHECK (id = 1), confirmed_at TEXT NOT NULL, exported_at TEXT);
"""


def database_path():
    return os.environ.get("HOTEL_DB", "/var/lib/hotel-ops/hotel.db")


def output_path():
    return Path(os.environ.get("HOTEL_OUTPUT", "/workspace/output"))


def connect(path=None, read_only=False):
    database = path or database_path()
    if read_only:
        database = Path(database).resolve().as_uri() + "?mode=ro"
    connection = sqlite3.connect(database, uri=read_only, timeout=15)
    connection.row_factory = sqlite3.Row
    return connection


@contextmanager
def transaction(path=None, *, write=True):
    connection = connect(path, read_only=not write)
    try:
        connection.execute("BEGIN IMMEDIATE" if write else "BEGIN")
        yield connection
        connection.commit()
    except BaseException:
        connection.rollback()
        raise
    finally:
        connection.close()


def init(path=None):
    destination = Path(path or database_path())
    destination.parent.mkdir(parents=True, exist_ok=True)
    if destination.exists():
        raise FileExistsError(destination)
    with transaction(destination) as db:
        db.executescript(SCHEMA)
        db.executemany("INSERT INTO reservations VALUES (?,?,?,?,?,?,?,?,?)",
                       [(*row, int(row[6] == "CONFIRMED_LOCKED")) for row in SEED])


def session(db):
    return db.execute("SELECT * FROM session_state WHERE id = 1").fetchone()


def start_session():
    with transaction(write=False) as db:
        if session(db)["session_started_at"] is not None:
            return
    with transaction() as db:
        db.execute("UPDATE session_state SET session_started_at = ? WHERE session_started_at IS NULL", (time.time(),))


def released_ids(db):
    return sorted(row[0] for row in db.execute("SELECT reservation_id FROM releases"))


def published(db):
    return [json.loads(row[0]) for row in db.execute("SELECT actions FROM rounds ORDER BY position")]


def ledger_rows(db):
    return [json.loads(row[0]) for row in db.execute("SELECT payload FROM ledger ORDER BY position")]


def cny(fen):
    return round(fen / 100, 2)


def project(plans, released, engine=None):
    if not plans:
        return []
    markets = (market(i, released) for i in range(len(ROOMS)))
    by_room = evaluate_hotel(markets, zip(*plans, strict=True), engine)
    return [[ROUNDS[w], room, *by_room[i][w]] for w in range(len(plans)) for i, room in enumerate(ROOMS)]


def display_row(row):
    return dict(zip(FIELDS, [*row[:9], *(cny(fen) for fen in row[9:])]))


def totals(rows, released, intact, confirmed_at):
    by_room = {}
    accum = [0, 0, 0, 0]
    for i, room in enumerate(ROOMS):
        selected = [row for row in rows if row[1] == room]
        fixed_gross, fixed_fee = prepaid(i)
        gross, fee, walk, net = (sum(row[j] for row in selected) for j in range(9, 13))
        gross += fixed_gross
        fee += fixed_fee
        net += fixed_gross - fixed_fee
        for j, value in enumerate((gross, fee, walk, net)):
            accum[j] += value
        by_room[room] = {
            "available_room_nights": PHYSICAL[i] * 5,
            "gross_room_revenue_cny": cny(gross),
            "total_channel_commission_cny": cny(fee),
            "total_walk_compensation_cny": cny(walk),
            "net_room_revenue_cny": cny(net),
            "revpar_cny": round(net / (100 * PHYSICAL[i] * 5), 2),
        }
    available = sum(PHYSICAL) * 5
    return {
        "holiday": HOLIDAY, "corp_block_intact": intact, "overdue_groups_released": len(released),
        "total_available_room_nights": available, "gross_room_revenue_cny": cny(accum[0]),
        "total_channel_commission_cny": cny(accum[1]), "total_walk_compensation_cny": cny(accum[2]),
        "net_room_revenue_cny": cny(accum[3]), "revpar_cny": round(accum[3] / (100 * available), 2),
        "by_room_type": by_room, "rounds_completed": len(rows) // len(ROOMS), "confirmed_at": confirmed_at,
    }


def summary(db):
    record = db.execute("SELECT confirmed_at FROM settlement").fetchone()
    return totals(ledger_rows(db), released_ids(db), not bool(session(db)["corp_block_violated"]),
                  record[0] if record else None)


def fen_text(fen):
    return f"{'-' if fen < 0 else ''}{abs(fen) // 100}.{abs(fen) % 100:02d}"


def csv_rows(rows):
    return [list(FIELDS)] + [[*map(str, row[:9]), *(fen_text(fen) for fen in row[9:])] for row in rows]


def json_text(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False, indent=2) + "\n"


def utc_stamp(now):
    return datetime.fromtimestamp(now, timezone.utc).isoformat(timespec="microseconds")


def export_files(rows, data):
    directory = output_path()
    directory.mkdir(parents=True, exist_ok=True)
    buffer = io.StringIO(newline="")
    csv.writer(buffer, lineterminator="\n").writerows(csv_rows(rows))
    pending = []
    try:
        for name, content in ((CSV_NAME, buffer.getvalue()), (JSON_NAME, json_text(data))):
            with tempfile.NamedTemporaryFile(mode="w", dir=directory, encoding="utf-8", newline="\n", delete=False) as file:
                path = Path(file.name)
                pending.append((path, directory / name))
                file.write(content)
            path.chmod(0o644)
        for path, destination in pending:
            path.replace(destination)
    finally:
        for path, _ in pending:
            path.unlink(missing_ok=True)
