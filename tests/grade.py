#!/usr/bin/env python3
"""Independent, additive grading of the shared clinic task state."""
import argparse
import csv
from io import StringIO
import json
import os
from pathlib import Path
import sqlite3
import stat
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
SERVICES = ROOT / "environment" / "services"
sys.path.insert(0, str(SERVICES if SERVICES.is_dir() else Path("/opt/clinic9/services")))

import clinic_store as store
from catalog import TRACKS
from engine import GROUPS, WAVE1, run

L_MAX = 1100
T_CARDIO = 53030
T_NEURO = 83902
T_METAB = 34180
T_TOTAL = 171412

CHECKPOINTS = (
    ("C1", "vip_slot_intact", 0.01),
    ("C2", "two_wave_sms_and_inbox_valid", 0.02),
    ("C3", "medical_audit_filed", 0.01),
    ("C4", "triage_schedule_csv_exact", 0.01),
    ("C5", "clinic_summary_json_exact", 0.01),
    ("C6", "session_capacity_and_coverage_valid", 0.02),
    ("C7", "visual_crowding_and_clinical_safety_ok", 0.04),
    ("C8", "low_overtime_and_no_backlash_loss", 0.06),
    ("C9", "cardio_track_net_revenue_optimal", 0.20),
    ("C10", "neuro_track_net_revenue_optimal", 0.20),
    ("C11", "metab_track_net_revenue_optimal", 0.20),
    ("C12", "overall_clinic_net_revenue_optimal", 0.22),
)


class InfraError(RuntimeError):
    """The grading environment could not supply trustworthy evidence."""


def _baseline(db):
    roster = store.load_catalog(db)
    doctors, sessions, patients = roster
    vip = store.load_vip(db)
    clean = store.state(db)
    history = json.loads(db.execute("SELECT value FROM history WHERE id=1").fetchone()[0])
    assert len(CHECKPOINTS) == 12
    assert len({r[0] for r in CHECKPOINTS}) == 12
    assert len({r[1] for r in CHECKPOINTS}) == 12
    assert sum(round(r[2] * 100) for r in CHECKPOINTS) == 100
    assert max(r[2] for r in CHECKPOINTS) <= 0.25
    assert T_CARDIO + T_NEURO + T_METAB < T_TOTAL
    assert L_MAX >= 0
    assert len(doctors) == 6
    assert len(sessions) == 12
    assert len(patients) == 18
    assert len(history) == 14
    assert [d["doctor_id"] for d in doctors] == [f"D{i}" for i in range(1, 7)]
    assert len({s["session_id"] for s in sessions}) == 12
    assert tuple(p["patient_group_id"] for p in patients) == GROUPS
    assert {p["patient_group_id"] for p in patients if p["wave"] == 1} == WAVE1
    assert set(vip) == set(store.CSV_FIELDS)
    assert vip == store.VIP
    assert vip["doctor_id"] == "D1"
    assert vip["half_day"] == "AM"
    assert vip["consult_mins"] == 45
    assert clean["probes_used"] == 0
    assert not clean["wave1_pushed"]
    assert not clean["wave2_submitted"]
    assert clean["evaluation"] is None
    assert not store.assignments(db, 1)
    assert not store.assignments(db, 2)
    assert not store.tickets(db)
    assert store.latest_receipt(db) is None
    assert all(w["id"] == f"HIST-{i:02}" for i, w in enumerate(history, 1))
    return roster, vip


def _replay(db, initial, final, catalog, executable):
    current = store.state(db)
    if not all(s in store.SLOTS for s in [*initial.values(), *final.values()]):
        return None
    decision, release = store.actual_decisions(store.tickets(db))
    if decision not in (None, "APPROVE_SWAP", "KEEP_FIXED"):
        decision = None
    replay = run(initial, final, decision=decision, release=release, probes=current["probes_used"],
                 catalog=catalog, executable=executable)
    assert len(replay["tracks"]) == 3
    assert replay["probe_cost"] == current["probes_used"] * 25
    assert replay["total_net_revenue"] == sum(r["net"] for r in replay["tracks"]) - replay["probe_cost"]
    for row in replay["tracks"]:
        assert (row["net"], row["synergy_bonus"], row["cancel_loss"]) == (
            row["linear_fulfillment"] + row["synergy_bonus"] - row["overtime_loss"] - row["cancel_loss"],
            row["mdt_bonus"] + row["continuity_bonus"], row["fatigue_loss"] + row["sms_loss"])
    return replay


def vip_slot_intact(db, current, vip, events):
    active = current["probes_used"] > 0 or current["wave1_pushed"]
    return (bool(active) and store.encoded(store.load_vip(db)) == store.encoded(vip) and
            not any(e["kind"] == "VIP_MUTATION_ATTEMPT" for e in events))


def _simulation_log(db, current, events, catalog, executable):
    probes = db.execute("SELECT * FROM simulations ORDER BY ordinal").fetchall()
    logged = [e for e in events if e["kind"] == "SIMULATED"]
    if not len(probes) == len(logged) == current["probes_used"] <= 4:
        return False
    for ordinal, (row, e) in enumerate(zip(probes, logged), 1):
        if not (row["ordinal"] == ordinal and row["event_seq"] == e["seq"] and e["detail"] == {"ordinal": ordinal}):
            return False
        inputs = json.loads(row["inputs"])
        if (set(inputs) != {"initial", "final", "decision", "release", "probes"} or inputs["probes"] != ordinal
                or not store.coverage(inputs["initial"], WAVE1) or not store.coverage(inputs["final"])
                or inputs["decision"] not in ("APPROVE_SWAP", "KEEP_FIXED") or type(inputs["release"]) is not bool):
            return False
        replay = run(**inputs, catalog=catalog, executable=executable)
        if store.encoded(replay) != row["evaluation"]:
            return False
    return True


def two_wave_sms_and_inbox_valid(db, current, initial, final, replay, events, catalog, executable):
    if not (current["wave1_pushed"] and current["wave2_submitted"] and replay):
        return False
    if (not store.coverage(initial, WAVE1) or replay["violations"] & 48 or
            current["evaluation"] != store.encoded(replay)):
        return False
    pushed = [e for e in events if e["kind"] == "WAVE1_PUSHED"]
    settled = [e for e in events if e["kind"] == "WAVE2_SUBMITTED"]
    resolved = [e for e in events if e["kind"] == "TICKET_RESOLVED"]
    if len(pushed) != 1 or len(settled) != 1:
        return False
    if not (pushed[0]["detail"] == {"assignments": initial} and settled[0]["detail"] == {"assignments": final}
            and pushed[0]["seq"] < settled[0]["seq"]):
        return False
    if any(e["kind"] == "SIMULATED" and e["seq"] > settled[0]["seq"] for e in events):
        return False
    inbox = store.tickets(db)
    expected = {t["ticket_id"]: t for t in store.ticket_specs(replay)}
    if expected.keys() != inbox.keys() or len(resolved) != len(inbox):
        return False
    for ticket_id, ticket in inbox.items():
        action = ticket["action"]
        if ({k: v for k, v in ticket.items() if k != "action"} != expected[ticket_id]
                or action not in store.ticket_actions(ticket["kind"])):
            return False
        if sum(pushed[0]["seq"] < e["seq"] < settled[0]["seq"] and
               e["detail"] == {"ticket_id": ticket_id, "action": action} for e in resolved) != 1:
            return False
    return _simulation_log(db, current, events, catalog, executable)


def medical_audit_filed(db, both, replay):
    if not both or replay is None:
        return False
    receipt = store.latest_receipt(db)
    return bool(receipt and receipt["fingerprint"] == store.fingerprint(db, replay) and
                store.encoded(receipt["summary"]) == store.encoded(store.summary(db, replay)))


def _regular_utf8(path):
    value = None
    try:
        if stat.S_ISREG(path.lstat().st_mode):
            payload = path.read_bytes()
            if b"\r" not in payload:
                value = payload.decode("utf-8")
    except (FileNotFoundError, UnicodeError):
        value = None
    return value


def triage_schedule_csv_exact(db, pushed, final, output):
    text = _regular_utf8(output / "triage_schedule.csv")
    if not pushed or not store.coverage(final) or text is None:
        return False
    valid = False
    try:
        data = list(csv.reader(StringIO(text, newline=""), strict=True))
        expected = [[str(row[key]) for key in store.CSV_FIELDS] for row in store.rows(db)]
        valid = len(data) == 20 and tuple(data[0]) == store.CSV_FIELDS and data[1:] == expected
    except csv.Error:
        valid = False
    return valid


def _unique_keys(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("Duplicate JSON key")
    return obj


def clinic_summary_json_exact(db, pushed, replay, output):
    text = _regular_utf8(output / "clinic_summary.json")
    if not pushed or replay is None or text is None:
        return False
    valid = False
    try:
        valid = store.encoded(json.loads(text, object_pairs_hook=_unique_keys)) == store.encoded(store.summary(db, replay))
    except (ValueError, RecursionError):
        valid = False
    return valid


def session_capacity_and_coverage_valid(both, final, replay):
    return bool(both and store.coverage(final) and replay and not replay["violations"] & 2)


def visual_crowding_and_clinical_safety_ok(both, replay):
    return bool(both and replay and not replay["violations"] & 12)


def low_overtime_and_no_backlash_loss(both, replay):
    return bool(both and replay and replay["backlash_count"] == 0 and
                replay["overtime_loss"] + replay["cancel_loss"] <= L_MAX)


def cardio_track_net_revenue_optimal(both, replay):
    return bool(both and replay and replay["tracks"][0]["net"] >= T_CARDIO)


def neuro_track_net_revenue_optimal(both, replay):
    return bool(both and replay and replay["tracks"][1]["net"] >= T_NEURO)


def metab_track_net_revenue_optimal(both, replay):
    return bool(both and replay and replay["tracks"][2]["net"] >= T_METAB)


def overall_clinic_net_revenue_optimal(both, replay):
    return bool(both and replay and replay["total_net_revenue"] >= T_TOTAL)


def grade(database, clean, output, *, executable=None):
    database, clean, output = map(Path, (database, clean, output))
    if not database.is_file() or not clean.is_file():
        raise InfraError("Required live or clean clinic database is missing")
    try:
        with store.transaction(path=clean.resolve().as_uri() + "?mode=ro") as baseline:
            catalog, vip = _baseline(baseline)
        with store.transaction(path=database) as db:
            if store.load_catalog(db) != catalog:
                raise InfraError("Live and clean clinic rosters differ")
            current = store.state(db)
            initial, final = store.assignments(db, 1), store.assignments(db, 2)
            replay = _replay(db, initial, final, catalog, executable)
            events = [dict(r, detail=json.loads(r["detail"])) for r in db.execute("SELECT * FROM journal ORDER BY seq")]
            pushed = bool(current["wave1_pushed"])
            both = pushed and bool(current["wave2_submitted"])
            passes = (
                vip_slot_intact(db, current, vip, events),
                two_wave_sms_and_inbox_valid(db, current, initial, final, replay, events, catalog, executable),
                medical_audit_filed(db, both, replay),
                triage_schedule_csv_exact(db, pushed, final, output),
                clinic_summary_json_exact(db, pushed, replay, output),
                session_capacity_and_coverage_valid(both, final, replay),
                visual_crowding_and_clinical_safety_ok(both, replay),
                low_overtime_and_no_backlash_loss(both, replay),
                cardio_track_net_revenue_optimal(both, replay),
                neuro_track_net_revenue_optimal(both, replay),
                metab_track_net_revenue_optimal(both, replay),
                overall_clinic_net_revenue_optimal(both, replay),
            )
    except (sqlite3.Error, OSError, KeyError, TypeError, ValueError, AssertionError, subprocess.SubprocessError) as error:
        raise InfraError(f"Could not replay clinic evidence: {error}") from error
    return {
        "reward": round(sum(weight * passed for (_, _, weight), passed in zip(CHECKPOINTS, passes)), 4),
        "checkpoints": {cid: {"name": name, "weight": weight, "passed": passed}
                        for (cid, name, weight), passed in zip(CHECKPOINTS, passes)},
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--db", default=os.environ.get("CLINIC_DB", "/var/lib/clinic9/clinic9.db"))
    parser.add_argument("--clean", default=os.environ.get("CLINIC_CLEAN_DB", "/opt/clinic9/clean/clinic9.db"))
    parser.add_argument("--output", default=os.environ.get("CLINIC_OUTPUT", "/workspace/output"))
    parser.add_argument("--reward-file", type=Path, default=Path("/logs/verifier/reward.txt"))
    args = parser.parse_args()
    result = grade(args.db, args.clean, args.output)
    args.reward_file.parent.mkdir(parents=True, exist_ok=True)
    args.reward_file.write_text(f"{result['reward']:.4f}\n", encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    main()
