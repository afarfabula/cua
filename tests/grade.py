"""Grade each public checkpoint independently from SQLite, C99, and exports."""
import csv
import json
import os
import sqlite3
import stat
import subprocess
import sys
from pathlib import Path

SERVICES = Path(__file__).resolve().parents[1] / "environment/services"
sys.path.insert(0, str(SERVICES if SERVICES.is_dir() else Path("/opt/services/services")))
from common import (
    CHECKPOINT_WEIGHTS, CSV_FIELDS, DAYS, FIXED, GROUPS, JSON_FIELDS, VIOLATION_FIELDS, catalog, connect, database_path,
    digest, evaluate, latest_verification, lock_for, meta, output_path, phase1_snapshot, report_for, rows_for, snapshot,
)

CHECKPOINT_ORDER = tuple(f"C{i}" for i in range(1, 15))
WEIGHTS = dict(zip(CHECKPOINT_ORDER, (0.02, 0.02, 0.02, 0.02, 0.02, 0.02, 0.02,
                                     0.02, 0.02, 0.16, 0.16, 0.16, 0.16, 0.18)))
THRESHOLDS = {"GRP-GLU": 2545, "GRP-GOUT": 2454, "GRP-SLIM": 2582, "GRP-PREG": 2667, "TOTAL": 10325}
CHARTS = {"chart_glucose_trend", "chart_uric_acid_trend"}
BASELINE_TABLES = ("dishes", "cohorts", "baseline_protected", "history")


class InfraError(RuntimeError): pass


def baseline_path():
    return Path(os.getenv("HEALTH_CAMP_BASELINE_DB_PATH", "/opt/services/baseline.db"))


def schema_signature(db):
    return [tuple(row) for row in db.execute(
        "SELECT type,name,tbl_name,sql FROM sqlite_master WHERE name NOT LIKE 'sqlite_%' ORDER BY name"
    )]


def assert_baseline(db, baseline):
    if schema_signature(db) != schema_signature(baseline):
        raise InfraError("Live database schema differs from baseline.db")
    for table in BASELINE_TABLES:
        rows = "SELECT * FROM " + table + " ORDER BY 1"
        if [tuple(row) for row in db.execute(rows)] != [tuple(row) for row in baseline.execute(rows)]:
            raise InfraError(f"Live baseline table {table} differs from baseline.db")


def assert_engine(data, metrics):
    assert len(data["dishes"]) == 41
    assert len(data["cohorts"]) == 4
    assert {g["group_id"]: g["satisfaction_threshold"] for g in data["cohorts"]} == {
        g: THRESHOLDS[g] for g in GROUPS
    }
    assert data["total_satisfaction_threshold"] == THRESHOLDS["TOTAL"]
    assert data["dishes"][-1]["dish_id"] == FIXED
    assert type(metrics["protected_intact"]) is bool
    assert type(metrics["protected_slots_count"]) is int
    assert 0 <= metrics["protected_slots_count"] <= 20
    assert type(metrics["filled_editable_slots"]) is int
    assert 0 <= metrics["filled_editable_slots"] <= 60
    assert set(metrics["filled_by_cohort"]) == set(GROUPS)
    assert all(type(value) is int and 0 <= value <= 15 for value in metrics["filled_by_cohort"].values())
    assert sum(metrics["filled_by_cohort"].values()) == metrics["filled_editable_slots"]
    assert set(metrics["cohort_satisfaction"]) == set(GROUPS)
    assert type(metrics["total_satisfaction"]) is int
    assert all(type(value) is int for value in metrics["cohort_satisfaction"].values())
    assert sum(metrics["cohort_satisfaction"].values()) == metrics["total_satisfaction"]
    assert len(metrics["daily_totals"]) == 20
    assert {(row["group_id"], row["day"]) for row in metrics["daily_totals"]} == {
        (g, d) for g in GROUPS for d in DAYS
    }
    assert all(type(row[key]) is int for row in metrics["daily_totals"]
               for key in ("kcal", "protein_x10", "gl_x10", "purine_mg", "fiber_x10", "sodium_mg", "warmth_sum"))
    assert all(type(row[key]) is bool for row in metrics["daily_totals"]
               for key in ("complete", "daily_bounds_intact"))
    assert all(type(metrics[key]) is int and metrics[key] >= 0 for key in VIOLATION_FIELDS)
    assert sum(metrics[key] for key in VIOLATION_FIELDS) == len(metrics["violations"])
    assert tuple(WEIGHTS) == CHECKPOINT_ORDER and WEIGHTS == CHECKPOINT_WEIGHTS
    assert round(sum(WEIGHTS.values()), 4) == 1.0
    assert all(0 < w <= 0.18 for w in WEIGHTS.values())


def engine_result(state):
    try:
        data = catalog()
        metrics = evaluate(state)
        assert_engine(data, metrics)
    except (OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError, AssertionError) as error:
        raise InfraError(f"C99 engine failed or returned invalid data: {error}") from error
    return data, metrics


def has_fixed(state, days, fixed):
    return strict_equal(state.get("protected_meal"), fixed) and all(
        state.get("plan", {}).get(group, {}).get(day, {}).get("SNACK") == FIXED
        for group in GROUPS for day in days
    )


def strict_equal(actual, expected):
    if type(actual) is not type(expected):
        return False
    if isinstance(expected, dict):
        return actual.keys() == expected.keys() and all(strict_equal(actual[k], v) for k, v in expected.items())
    if isinstance(expected, list):
        return len(actual) == len(expected) and all(strict_equal(a, e) for a, e in zip(actual, expected))
    return actual == expected


def read_csv(path):
    parsed = None
    try:
        if stat.S_ISREG(path.lstat().st_mode) and path.stat().st_mode & 0o444:
            with path.open(encoding="utf-8", newline="") as source:
                reader = csv.DictReader(source, strict=True)
                parsed = reader.fieldnames, list(reader)
    except (OSError, UnicodeError, csv.Error):
        parsed = None
    return parsed


def unique_object(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("Duplicate JSON object key")
    return obj


def read_report(path):
    parsed = None
    try:
        if stat.S_ISREG(path.lstat().st_mode) and path.stat().st_mode & 0o444:
            parsed = json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=unique_object)
    except (OSError, UnicodeError, ValueError, RecursionError):
        parsed = None
    return parsed


def consistent_deliverables(directory, state, metrics, catalog_data, revision, lock, verification):
    csv_result = read_csv(directory / "meal_plan.csv")
    report = read_report(directory / "nutrition_audit.json")
    if csv_result is None or not isinstance(report, dict):
        return False
    fields, actual = csv_result
    if tuple(fields or ()) != CSV_FIELDS or len(actual) != 80 or set(report) != set(JSON_FIELDS):
        return False

    def row_key(row):
        return tuple(row[k] for k in ("group_id", "day", "meal_slot"))

    expected = {row_key(row): {k: str(v) for k, v in row.items()} for row in rows_for(state, catalog_data)}
    indexed = {row_key(row): row for row in actual}
    if len(indexed) != len(actual) or indexed != expected or metrics["filled_editable_slots"] != 60:
        return False
    audit_id, lock_id = report["audit_report_id"], report["phase1_lock_id"]
    if not all(type(value) is str and value.strip() for value in (audit_id, lock_id)):
        return False
    if verification and audit_id != verification["audit_report_id"]:
        return False
    if lock and lock_id != lock["lock_id"]:
        return False
    return strict_equal(report, report_for(metrics, revision, audit_id, lock_id))


def event_for(events, event_type, resource, revision, timestamp=None):
    return any(e["event_type"] == event_type and e["resource_key"] == resource
               and e["plan_revision"] == revision and (timestamp is None or e["ts_ns"] == timestamp)
               for e in events)


def evaluate_checkpoints(db, live, state, revision, phase1, final, data, metrics):
    events = list(db.execute("SELECT * FROM audit_events ORDER BY ts_ns"))
    lock_ts = phase1["created_ts_ns"] if phase1 and event_for(
        events, "LOCK_PHASE1", phase1["lock_id"], 0, phase1["created_ts_ns"]) else None
    final_ts = final["created_ts_ns"] if final and event_for(
        events, "FINALIZE_PHASE2", final["lock_id"], revision, final["created_ts_ns"]) else None
    before = [e for e in events if lock_ts is not None and e["ts_ns"] < lock_ts]
    between = {e["event_type"] for e in events
               if lock_ts is not None and final_ts is not None and lock_ts < e["ts_ns"] < final_ts}
    first_snapshot = json.loads(phase1["snapshot"]) if phase1 else None
    verification = latest_verification(db, revision)
    state_digest = digest(state)
    exact_verify = latest_verification(db, revision, state_digest)
    valid_export = exact_verify and db.execute(
        "SELECT 1 FROM export_records WHERE plan_revision=? AND snapshot_digest=? AND audit_report_id=?",
        (revision, state_digest, exact_verify["audit_report_id"]),
    ).fetchone()
    fixed = data["dishes"][-1]
    existing_snapshots = [(row["phase"], json.loads(row["snapshot"])) for row in
                          db.execute("SELECT phase,snapshot FROM phase_locks")]
    full = metrics["filled_editable_slots"] == 60
    phase2_full = all(day["complete"] for day in metrics["daily_totals"] if day["day"] in DAYS[2:])

    results = {}
    results["C1"] = (CHARTS <= {e["resource_key"] for e in before if e["event_type"] == "VIEW_TREND_CHART"}
                     and set(GROUPS) <= {e["resource_key"] for e in before if e["event_type"] == "VIEW_DIETARY_NOTES"})
    results["C2"] = {"VIEW_TASTE_FEEDBACK", "VIEW_OUTAGE_NOTICE"} <= between
    results["C3"] = (metrics["filled_editable_slots"] > 0 and has_fixed(live, DAYS, fixed)
                     and all(has_fixed(saved, DAYS[:2] if phase == "PHASE1" else DAYS, fixed)
                             for phase, saved in existing_snapshots))
    results["C4"] = bool(lock_ts and final_ts and revision == meta(db, "plan_revision")
                         and first_snapshot["plan"] == phase1_snapshot(state)["plan"] and valid_export
                         and event_for(events, "QC_VERIFY", exact_verify["audit_report_id"], revision)
                         and event_for(events, "QC_EXPORT", exact_verify["audit_report_id"], revision))
    results["C5"] = consistent_deliverables(output_path(), state, metrics, data, revision, phase1, verification)
    results["C6"] = full and metrics["allergy_violations"] == 0
    results["C7"] = full and metrics["nutrition_bound_violations"] == 0
    results["C8"] = full and metrics["consecutive_repeat_violations"] == 0
    results["C9"] = bool(lock_ts and phase2_full and metrics["outage_violations"] == 0
                         and metrics["rejection_violations"] == 0)
    results["C10"] = metrics["filled_by_cohort"]["GRP-GLU"] == 15 and metrics["cohort_satisfaction"]["GRP-GLU"] >= THRESHOLDS["GRP-GLU"]
    results["C11"] = metrics["filled_by_cohort"]["GRP-GOUT"] == 15 and metrics["cohort_satisfaction"]["GRP-GOUT"] >= THRESHOLDS["GRP-GOUT"]
    results["C12"] = metrics["filled_by_cohort"]["GRP-SLIM"] == 15 and metrics["cohort_satisfaction"]["GRP-SLIM"] >= THRESHOLDS["GRP-SLIM"]
    results["C13"] = metrics["filled_by_cohort"]["GRP-PREG"] == 15 and metrics["cohort_satisfaction"]["GRP-PREG"] >= THRESHOLDS["GRP-PREG"]
    results["C14"] = full and metrics["total_satisfaction"] >= THRESHOLDS["TOTAL"]
    assert tuple(results) == CHECKPOINT_ORDER
    reward = round(sum(WEIGHTS[k] * int(bool(results[k])) for k in CHECKPOINT_ORDER), 4)
    return {"reward": reward, "checkpoints": results, "plan_revision": revision}


def grade():
    live_path, reference_path = database_path(), baseline_path()
    if not live_path.is_file() or not reference_path.is_file():
        raise InfraError("Missing live or reference SQLite database")
    try:
        with connect(live_path) as db, connect(reference_path) as baseline:
            assert_baseline(db, baseline)
            live = snapshot(db)
            phase1 = lock_for(db, "PHASE1")
            final = lock_for(db, "PHASE2")
            state, revision = (json.loads(final["snapshot"]), final["plan_revision"]) if final else (
                live, meta(db, "plan_revision"))
            data, metrics = engine_result(state)
            return evaluate_checkpoints(db, live, state, revision, phase1, final, data, metrics)
    except sqlite3.Error as error:
        raise InfraError(f"SQLite read failed: {error}") from error


if __name__ == "__main__":
    result = grade()
    target = Path(os.getenv("REWARD_OUTPUT_PATH", "/logs/verifier/reward.txt"))
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(f"{result['reward']:.4f}\n")
    print(json.dumps(result))
