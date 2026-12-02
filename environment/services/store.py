"""SQLite state and immutable-input replay shared by the three portals."""

import json
import os
import sqlite3
import time
from contextlib import closing, contextmanager
from pathlib import Path

from environment.services.engine import market, settle


def db_path():
    return Path(os.environ.get("SMT_DB", "/var/lib/smt-ops/smt.db"))


def delivery_path():
    return Path(os.environ.get("SMT_OUTPUT", "/workspace/output"))


def compact(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), sort_keys=True)


@contextmanager
def transaction(path=None):
    db = sqlite3.connect(path or db_path(), timeout=5, isolation_level=None)
    db.row_factory = sqlite3.Row
    try:
        db.execute("PRAGMA busy_timeout=5000")
        db.execute("BEGIN IMMEDIATE")
        yield db
        db.commit()
    except BaseException:
        db.rollback()
        raise
    finally:
        db.close()


def state(db):
    return dict(db.execute("SELECT * FROM session_state WHERE id=1").fetchone())


def config(db):
    return json.loads(db.execute("SELECT payload FROM instance WHERE id=1").fetchone()[0])


def actions(db):
    return [(row["kind"], json.loads(row["payload"])) for row in db.execute("SELECT * FROM actions ORDER BY id")]


def record(db, kind, payload):
    db.execute("INSERT INTO actions(kind,payload) VALUES (?,?)", (kind, compact(payload)))


def current_quotes(db):
    return [json.loads(row[0]) for row in db.execute("SELECT payload FROM quotes ORDER BY position")]


def write_quotes(db, quotes):
    db.executemany("INSERT OR REPLACE INTO quotes(position,payload) VALUES (?,?)",
                   ((position, compact(quote)) for position, quote in enumerate(quotes)))


def locked_windows(db):
    return [json.loads(row["payload"]) for row in db.execute("SELECT payload FROM locked_windows ORDER BY window")]


def pilot_runs(db) -> list[dict]:
    return [{**json.loads(payload), "pilot_id": pilot_id} for pilot_id, payload in db.execute(
        "SELECT pilot_id, payload_json FROM pilot_runs ORDER BY pilot_id"
    )]


def add_pilot_run(db, payload) -> dict:
    cursor = db.execute("INSERT INTO pilot_runs(created_at, payload_json) VALUES (?,?)",
                        (time.time(), compact(payload)))
    return {**payload, "pilot_id": cursor.lastrowid}


def orders_for(quotes, order_map):
    return [{**q, "qty": order_map[q["quote_id"]]} for q in quotes if order_map.get(q["quote_id"], 0) > 0]


def plan_for(windows, voided_quotes, pilots):
    fields = ("quote_id", "component_id", "supplier_id", "role", "qty", "unit_price_cny", "lead_time_days")
    return {
        "schema_version": "2.0", "voided_quotes": sorted(voided_quotes),
        "pilot_runs": [{key: pilot[key] for key in ("pilot_id", "ratios", "fee_cny")} for pilot in pilots],
        "windows": [
            {"window": w["window"], "orders": [{field: q[field] for field in fields} for q in w["orders"]]}
            for w in windows
        ],
    }


def cost_for(windows, instance, pilot_count=0):
    orders = [order for window in windows for order in window["orders"]]
    result = settle(orders, instance["targets"], instance["bom"], instance["curves"],
                    instance["finance"], instance["rules"], pilot_count=pilot_count)
    return {"schema_version": "2.0", "currency": "CNY", **result,
            "total_cny": round(result["total_cents"] / 100, 2)}


def next_quotes(instance, quotes, window, orders):
    updated = market(instance["quotes"], window + 1, orders, instance["rules"])
    return [{**q, "status": p["status"]} for q, p in zip(updated, quotes, strict=True)]


def initialize(path, instance):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        raise FileExistsError(path)
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("PRAGMA journal_mode=WAL")
        db.executescript("""
            CREATE TABLE session_state (
                id INTEGER PRIMARY KEY CHECK (id=1), token TEXT,
                session_started_at REAL, phase1_started_at REAL, phase2_started_at REAL, phase3_started_at REAL,
                queries INTEGER NOT NULL DEFAULT 0, strikes INTEGER NOT NULL DEFAULT 0,
                current_window INTEGER NOT NULL DEFAULT 1, confirms INTEGER NOT NULL DEFAULT 0,
                exports INTEGER NOT NULL DEFAULT 0, confirmed TEXT
            );
            CREATE TABLE instance (id INTEGER PRIMARY KEY CHECK (id=1), payload TEXT NOT NULL);
            CREATE TABLE quotes (position INTEGER PRIMARY KEY, payload TEXT NOT NULL);
            CREATE TABLE locked_windows (window INTEGER PRIMARY KEY, payload TEXT NOT NULL);
            CREATE TABLE actions (id INTEGER PRIMARY KEY, kind TEXT NOT NULL, payload TEXT NOT NULL);
            CREATE TABLE pilot_runs (
                pilot_id INTEGER PRIMARY KEY AUTOINCREMENT, created_at REAL NOT NULL, payload_json TEXT NOT NULL
            );
            INSERT INTO session_state(id) VALUES (1);
        """)
        db.execute("INSERT INTO instance VALUES (1,?)", (compact(instance),))
        write_quotes(db, instance["quotes"])
