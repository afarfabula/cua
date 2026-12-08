"""Shared SQLite state and engine replay for the clinic services and verifier."""
from contextlib import contextmanager
import csv
import hashlib
import json
import os
from pathlib import Path
import sqlite3
from tempfile import NamedTemporaryFile

from archive import build_history
from catalog import DOCTORS, PATIENTS, SESSIONS, TRACKS, VIP
from engine import GROUPS, SLOTS, WAVE1, run

SWAP_ID = "TKT-RESCHED-01"
RELEASE_ID = "TKT-RELEASE-01"
SWAP_GROUP = "P14"
RELEASE_SLOT = "D5_PM"
PROBE_LIMIT = 4
CSV_FIELDS = tuple(VIP)

SCHEMA = """
CREATE TABLE IF NOT EXISTS catalog (id INTEGER PRIMARY KEY CHECK (id=1), value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS vip (id INTEGER PRIMARY KEY CHECK (id=1), value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS history (id INTEGER PRIMARY KEY CHECK (id=1), value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS state (
    id INTEGER PRIMARY KEY CHECK (id=1),
    wave1_pushed INTEGER NOT NULL DEFAULT 0 CHECK (wave1_pushed IN (0,1)),
    wave2_submitted INTEGER NOT NULL DEFAULT 0 CHECK (wave2_submitted IN (0,1)),
    probes_used INTEGER NOT NULL DEFAULT 0 CHECK (probes_used BETWEEN 0 AND 4),
    evaluation TEXT
);
CREATE TABLE IF NOT EXISTS assignments (
    wave INTEGER NOT NULL CHECK (wave IN (1,2)),
    group_id TEXT NOT NULL,
    session_id TEXT NOT NULL,
    PRIMARY KEY (wave, group_id)
);
CREATE TABLE IF NOT EXISTS journal (
    seq INTEGER PRIMARY KEY AUTOINCREMENT,
    kind TEXT NOT NULL,
    detail TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS tickets (
    ticket_id TEXT PRIMARY KEY,
    kind TEXT NOT NULL,
    patient_group_id TEXT,
    session_id TEXT,
    action TEXT
);
CREATE TABLE IF NOT EXISTS simulations (
    ordinal INTEGER PRIMARY KEY CHECK (ordinal BETWEEN 1 AND 4),
    event_seq INTEGER NOT NULL UNIQUE REFERENCES journal(seq),
    inputs TEXT NOT NULL,
    evaluation TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS receipts (
    receipt_id INTEGER PRIMARY KEY AUTOINCREMENT,
    fingerprint TEXT NOT NULL,
    summary TEXT NOT NULL
);
"""


def encoded(item):
    return json.dumps(item, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def connect(path=None):
    filename = os.fspath(path or os.environ.get("CLINIC_DB", "/var/lib/clinic9/clinic9.db"))
    db = sqlite3.connect(filename, timeout=10, uri=filename.startswith("file:"))
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys=ON")
    return db


@contextmanager
def transaction(write=False, path=None):
    db = connect(path)
    try:
        db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
        yield db
        db.commit()
    finally:
        db.close()


def initialize(path, executable=None):
    db = connect(path)
    try:
        db.executescript(SCHEMA)
        with db:
            db.execute("INSERT INTO catalog VALUES (1, ?)", (encoded((DOCTORS, SESSIONS, PATIENTS)),))
            db.execute("INSERT INTO vip VALUES (1, ?)", (encoded(VIP),))
            db.execute("INSERT INTO history VALUES (1, ?)", (encoded(build_history(executable)),))
            db.execute("INSERT INTO state (id) VALUES (1)")
    finally:
        db.close()


def load_catalog(db):
    return json.loads(db.execute("SELECT value FROM catalog WHERE id=1").fetchone()[0])


def load_vip(db):
    return json.loads(db.execute("SELECT value FROM vip WHERE id=1").fetchone()[0])


def state(db):
    return dict(db.execute("SELECT * FROM state WHERE id=1").fetchone())


def assignments(db, wave):
    return dict(db.execute("SELECT group_id, session_id FROM assignments WHERE wave=? ORDER BY group_id", (wave,)))


def set_assignments(db, wave, schedule):
    db.executemany("INSERT INTO assignments VALUES (?, ?, ?)", ((wave, p, s) for p, s in schedule.items()))


def event(db, kind, detail=None):
    return db.execute("INSERT INTO journal (kind, detail) VALUES (?,?)",
                      (kind, encoded(detail if detail is not None else {}))).lastrowid


def tickets(db):
    return {row["ticket_id"]: dict(row) for row in db.execute("SELECT * FROM tickets ORDER BY ticket_id")}


def ticket_specs(wave):
    specs = [{"ticket_id": SWAP_ID, "kind": "RESCHEDULE", "patient_group_id": SWAP_GROUP, "session_id": None}]
    if wave["release_eligible"]:
        specs.append({"ticket_id": RELEASE_ID, "kind": "WAITLIST_RELEASE",
                      "patient_group_id": None, "session_id": RELEASE_SLOT})
    for d, p in enumerate(wave["offenders"], 1):
        if p >= 0:
            slot = next(s for i, s in enumerate(SLOTS) if i // 2 == d - 1 and wave["capacity_delta"][i] == -1)
            specs.append({"ticket_id": f"TKT-CANCEL-D{d}", "kind": "CANCEL_BACKLASH",
                          "patient_group_id": GROUPS[p], "session_id": slot})
    return specs


def ticket_actions(kind):
    return {
        "RESCHEDULE": ("APPROVE_SWAP", "KEEP_FIXED"),
        "WAITLIST_RELEASE": ("CLAIM_RELEASE",),
        "CANCEL_BACKLASH": ("ACKNOWLEDGE",),
    }[kind]


def actual_decisions(inbox):
    return (inbox.get(SWAP_ID, {}).get("action"),
            inbox.get(RELEASE_ID, {}).get("action") == "CLAIM_RELEASE")


def evaluate(db, *, executable=None):
    current = state(db)
    decision, release = actual_decisions(tickets(db))
    return run(assignments(db, 1), assignments(db, 2), decision=decision, release=release,
               probes=current["probes_used"], catalog=load_catalog(db), executable=executable)


def wave_flags(current):
    return {k: bool(current[k]) for k in ("wave1_pushed", "wave2_submitted")}


def coverage(schedule, expected=GROUPS):
    return set(schedule) == set(expected) and all(slot in SLOTS for slot in schedule.values())


def rows(db):
    initial, final = assignments(db, 1), assignments(db, 2)
    doctors, _, patients = load_catalog(db)
    rooms = {d["doctor_id"]: d["room_no"] for d in doctors}
    data = [load_vip(db)]
    for p in patients:
        group = p["patient_group_id"]
        if group not in final:
            continue
        doctor, half = final[group].split("_")
        data.append({
            "booking_id": group, "group_name": p["group_name"], "track": p["track"], "wave": str(p["wave"]),
            "doctor_id": doctor, "room_no": rooms[doctor], "half_day": half, "cohort_size": p["cohort_size"],
            "consult_mins": p["consult_mins"],
            "status": "RESCHEDULED" if group in WAVE1 and initial.get(group) != final[group] else "SCHEDULED",
        })
    return data


def summary(db, result):
    current = state(db)
    violations = result["violations"]
    return {
        **wave_flags(current),
        "probes_used": current["probes_used"],
        "probe_cost": result["probe_cost"],
        "vip_intact": load_vip(db) == VIP,
        "inbox_tickets_resolved": sum(t["action"] is not None for t in tickets(db).values()),
        "backlash_count": result["backlash_count"],
        "track_net_revenue": {t: r["net"] for t, r in zip(TRACKS, result["tracks"])},
        "overtime_loss": result["overtime_loss"],
        "cancel_loss": result["cancel_loss"],
        "total_net_revenue": result["total_net_revenue"],
        "hard_checks": {
            "capacity_ok": not violations & 3,
            "visual_crowding_ok": not violations & 4,
            "handover_rules_ok": not violations & 8,
        },
    }


def fingerprint(db, result):
    data = (assignments(db, 1), assignments(db, 2), tickets(db), rows(db), summary(db, result), result)
    return hashlib.sha256(encoded(data).encode("utf-8")).hexdigest()


def latest_receipt(db):
    record = db.execute("SELECT * FROM receipts ORDER BY receipt_id DESC LIMIT 1").fetchone()
    if record:
        return dict(record, summary=json.loads(record["summary"]))
    return None


def write_exports(directory, schedule_rows, report):
    directory = Path(directory)
    prepared = []
    try:
        for name in ("triage_schedule.csv", "clinic_summary.json"):
            path = directory / name
            with NamedTemporaryFile("w", encoding="utf-8", newline="", dir=directory, delete=False) as stream:
                temporary = Path(stream.name)
                prepared.append((temporary, path))
                if name.endswith(".csv"):
                    writer = csv.DictWriter(stream, fieldnames=CSV_FIELDS, lineterminator="\n")
                    writer.writeheader()
                    writer.writerows(schedule_rows)
                else:
                    json.dump(report, stream, ensure_ascii=False, indent=2)
                    stream.write("\n")
                stream.flush()
                os.fsync(stream.fileno())
                os.chmod(temporary, 0o644)
        for temporary, path in prepared:
            os.replace(temporary, path)
            os.chmod(path, 0o644)
    finally:
        for temporary, _ in prepared:
            temporary.unlink(missing_ok=True)


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser()
    parser.add_argument("database", type=Path)
    initialize(parser.parse_args().database)
