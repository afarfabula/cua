"""Build a fresh live database and a separately protected reference database."""
import argparse
import json
import sqlite3
import subprocess
from contextlib import closing
from pathlib import Path

SCHEMA = """
CREATE TABLE history (record_id TEXT PRIMARY KEY, data TEXT NOT NULL);
CREATE TABLE dishes (dish_id TEXT PRIMARY KEY, data TEXT NOT NULL);
CREATE TABLE cohorts (group_id TEXT PRIMARY KEY, data TEXT NOT NULL);
CREATE TABLE baseline_protected (dish_id TEXT PRIMARY KEY, data TEXT NOT NULL);
CREATE TABLE protected_meal (dish_id TEXT PRIMARY KEY, data TEXT NOT NULL);
CREATE TABLE plan_slots (
    group_id TEXT REFERENCES cohorts(group_id), day TEXT, meal_slot TEXT,
    dish_id TEXT REFERENCES dishes(dish_id), PRIMARY KEY (group_id, day, meal_slot)
);
CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE phase_locks (
    lock_id TEXT PRIMARY KEY, phase TEXT NOT NULL, plan_revision INTEGER NOT NULL,
    snapshot TEXT NOT NULL, created_ts_ns INTEGER NOT NULL,
    UNIQUE (phase, plan_revision)
);
CREATE TABLE audit_events (
    event_type TEXT NOT NULL, resource_key TEXT NOT NULL, channel TEXT NOT NULL,
    ts_ns INTEGER PRIMARY KEY, plan_revision INTEGER NOT NULL
);
CREATE TABLE qc_verifications (
    audit_report_id TEXT PRIMARY KEY, plan_revision INTEGER NOT NULL,
    snapshot_digest TEXT NOT NULL, ts_ns INTEGER NOT NULL
);
CREATE TABLE export_records (
    ts_ns INTEGER PRIMARY KEY, audit_report_id TEXT NOT NULL,
    plan_revision INTEGER NOT NULL, snapshot_digest TEXT NOT NULL
);
"""


def serialize(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def initialize(db_path, baseline_path, engine):
    catalog = json.loads(subprocess.check_output([str(engine), "--catalog"]))
    db_path, baseline_path = Path(db_path), Path(baseline_path)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    baseline_path.parent.mkdir(parents=True, exist_ok=True)
    if db_path.exists() or baseline_path.exists():
        raise FileExistsError("Seed paths must be fresh")
    with closing(sqlite3.connect(db_path)) as db, db:
        db.execute("PRAGMA journal_mode=WAL")
        db.executescript(SCHEMA)
        for dish in catalog["dishes"]:
            db.execute("INSERT INTO dishes VALUES (?,?)", (dish["dish_id"], serialize(dish)))
        fixed = catalog["dishes"][-1]
        for table in ("baseline_protected", "protected_meal"):
            db.execute(f"INSERT INTO {table} VALUES (?,?)", (fixed["dish_id"], serialize(fixed)))
        for cohort in catalog["cohorts"]:
            group = cohort["group_id"]
            db.execute("INSERT INTO cohorts VALUES (?,?)", (group, serialize(cohort)))
            db.executemany(
                "INSERT INTO plan_slots VALUES (?,?,?,?)",
                ((group, f"D{day}", slot, fixed["dish_id"] if slot == "SNACK" else None)
                 for day in range(1, 6) for slot in ("B", "L", "D", "SNACK")),
            )
        db.executemany("INSERT INTO meta VALUES (?,?)", (
            ("plan_revision", "0"), ("tasting_previews_used", "0"), ("outage_categories", "[]"), ("feedback", "{}"),
        ))
        records = json.loads(Path(__file__).with_name("history.json").read_text(encoding="utf-8"))
        db.executemany("INSERT INTO history VALUES (?,?)",
                       ((record["record_id"], serialize(record)) for record in records))
        db.commit()
        with closing(sqlite3.connect(baseline_path)) as baseline:
            db.backup(baseline)
            baseline.execute("PRAGMA journal_mode=DELETE")
    baseline_path.chmod(0o444)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, default=Path("/var/lib/health-camp/health_camp.db"))
    parser.add_argument("--baseline", type=Path, default=Path("/opt/services/baseline.db"))
    parser.add_argument("--engine", type=Path, default=Path(__file__).resolve().parents[1] / "engine/meal_engine")
    args = parser.parse_args()
    initialize(args.db, args.baseline, args.engine)
