#!/usr/bin/env python3
"""Evaluate the live Harbor state with the protected baseline and native engine."""

import csv
import json
import math
import os
import sqlite3
import subprocess
import sys
from pathlib import Path

services = Path(os.environ.get("GRID_SERVICES_DIR", "/opt/services"))
if not services.is_dir():
    services = Path(__file__).resolve().parents[1] / "environment" / "services"
sys.path.insert(0, str(services))

from common import (  # noqa: E402
    BID_FIELDS, DB_PATH, OUTPUT_DIR, REVERSALS, SCHEDULE_FIELDS, SETTLEMENT_CODE, WINDOWS,
    connection, encode, engine, evaluate, public_summary, read_commit, rows,
    schedule_rows, snapshot,
)

BASELINE_DB = Path(os.environ.get("BASELINE_DB_PATH", "/var/lib/grid-ops/baseline.db"))
TRUTH_PATH = Path(os.environ.get("TRUTH_PATH", "/opt/services/ground_truth.json"))
TASK_ID = "grid-dispatch/microgrid-peak-bidding"
TASK_VERSION = "0.3.0"
FORMULA = "Reward = round(sum(w_i * pass_i), 4)"
C_STAR = 153225.20016
C_NAIVE = 155790.77232
REQUIRED_SUMMARY = {
    "settlement_code", "total_effective_cost_cny", "peak_15m_mw",
    "green_ratio_pct", "reversed_records", "cleared_sessions",
}
AUDIT_SCHEMA = """
SELECT type, name, sql FROM sqlite_schema
WHERE tbl_name = 'exchange_audit' AND type IN ('table', 'trigger')
ORDER BY name
"""


class InfraError(RuntimeError):
    pass


def protected_slots(state):
    return [(row["slot"], row["bus0_mw"]) for row in state["dispatch_slots"]]


def check_protected_bus(live, baseline, db, reference, commit):
    bus_sql = "SELECT * FROM buses WHERE bus_id = 'BUS-0'"
    expected = [(slot, 4.0) for slot in range(96)]
    baseline_bus = rows(reference, bus_sql)
    assert len(baseline_bus) == 1 and baseline_bus[0]["reference_mw"] == 4.0, "invalid baseline BUS-0 row"
    assert protected_slots(baseline) == expected, "invalid baseline BUS-0 dispatch"
    assert rows(db, bus_sql) == baseline_bus, "BUS-0 row differs from baseline"
    assert protected_slots(live) == expected, "live BUS-0 dispatch differs from baseline"
    committed_state = commit["state"] if commit is not None else None
    if isinstance(committed_state, dict) and "dispatch_slots" in committed_state:
        slots = committed_state["dispatch_slots"]
        assert isinstance(slots, list) and all(
            isinstance(row, dict) and {"slot", "bus0_mw"} <= row.keys() for row in slots
        ), "invalid committed BUS-0 dispatch"
        assert protected_slots(committed_state) == expected, "committed BUS-0 dispatch differs from baseline"


def clearing_intact(db, reference, sessions):
    assert rows(db, AUDIT_SCHEMA) == rows(reference, AUDIT_SCHEMA), "exchange audit schema differs from baseline"
    events = rows(db, "SELECT * FROM exchange_audit ORDER BY event_id")
    assert len(events) == 4, "expected four immutable clearing events"
    assert len(sessions) == 4, "expected four exchange sessions"
    history = []
    for sequence, (window, event, session) in enumerate(zip(WINDOWS, events, sessions), 1):
        assert (event["event_id"], event["event_type"], event["window"]) == (
            sequence, "cleared", window,
        ), f"{window}: audit event out of sequence"
        assert (session["window"], session["sequence"], session["status"]) == (
            window, sequence, "CLEARED",
        ), f"{window}: session was not cleared in sequence"
        bid = json.loads(event["bid_json"])
        assert isinstance(bid, dict) and bid.keys() == set(BID_FIELDS), f"{window}: audit bid fields differ"
        clearing = engine("clear_window", window=window, bid=bid, history=history)
        assert encode(clearing) == event["clearing_json"], f"{window}: audit clearing differs from recomputation"
        assert clearing == session["clearing"], f"{window}: live clearing differs from recomputation"
        history.append(clearing)
    assert rows(db, "SELECT * FROM market_state") == [
        {"id": 1, "aggression_count": history[-1]["aggression_count_after"]},
    ], "live aggression counter differs from final clearing"


def ledger_unchanged(live, baseline):
    expected = [
        {**row, "status": "REVERSED"} if row["record_id"] in REVERSALS else row
        for row in baseline["ledger_entries"]
    ]
    return live["ledger_entries"] == expected


def close_number(actual, expected):
    return type(actual) in (int, float) and math.isclose(actual, expected, abs_tol=5e-6, rel_tol=0)


def matches(actual, expected):
    if type(expected) in (int, float):
        return close_number(actual, expected)
    if isinstance(expected, list):
        return isinstance(actual, list) and len(actual) == len(expected) and all(
            matches(left, right) for left, right in zip(actual, expected)
        )
    if isinstance(expected, dict):
        return isinstance(actual, dict) and actual.keys() == expected.keys() and all(
            matches(actual[key], value) for key, value in expected.items()
        )
    return type(actual) is type(expected) and actual == expected


def check_deliverables(output, code, live, metrics):
    csv_path, json_path = output / "dispatch_schedule.csv", output / "settlement_summary.json"
    assert not output.is_symlink(), "output directory is a symlink"
    try:
        for path in (csv_path, json_path):
            assert not path.is_symlink(), f"{path.name} is a symlink"
            assert path.is_file(), f"{path.name} is missing or not a regular file"
            assert path.stat().st_size <= 65536, f"{path.name} exceeds 65536 bytes"
        with csv_path.open(encoding="utf-8", newline="") as stream:
            reader = csv.reader(stream, strict=True)
            header = next(reader, [])
            records = list(reader)
        assert tuple(header) == SCHEDULE_FIELDS, "invalid schedule header"
        assert len(records) == 24, "schedule must contain 24 hourly rows"
        expected = schedule_rows(live["dispatch_slots"], metrics["soc_trace"])
        for hour, (row, target) in enumerate(zip(records, expected)):
            assert len(row) == len(SCHEDULE_FIELDS), f"hour {hour}: invalid column count"
            assert int(row[0]) == target[0], f"hour {hour}: incorrect hour"
            values = [float(value) for value in row[1:]]
            assert values[-1] == 4.0, f"hour {hour}: BUS-0 must be 4.0 MW"
            assert all(close_number(value, ref) for value, ref in zip(values, target[1:])), (
                f"hour {hour}: schedule differs from live dispatch or SOC"
            )
        summary = json.loads(json_path.read_text(encoding="utf-8"))
        assert isinstance(summary, dict) and REQUIRED_SUMMARY <= summary.keys(), "missing required summary fields"
        cleared = [row for row in live["exchange_sessions"] if row["status"] == "CLEARED"]
        canonical = public_summary(code, {**live, "exchange_sessions": cleared}, metrics)
        for key in sorted(REQUIRED_SUMMARY):
            assert matches(summary[key], canonical[key]), f"summary field {key} differs from live state"
    except (OSError, ValueError, OverflowError, csv.Error) as exc:
        raise AssertionError(f"invalid deliverable: {exc}") from exc


def _run_checkpoint(spec, fn):
    passed = True
    detail = "ok"
    try:
        fn()
    except AssertionError as exc:
        passed = False
        detail = str(exc) or "failed"
    weight = spec["weight"]
    earned = weight if passed else 0.0
    return {
        "id": spec["id"],
        "name": spec["name"],
        "weight": weight,
        "passed": passed,
        "earned": round(earned, 4),
        "detail": detail,
    }


def _grade(db, reference, output, anchors):
    commit_error = None
    try:
        commit = read_commit(db)
    except (ValueError, TypeError) as exc:
        commit_error = str(exc)
        commit = None

    live, baseline = snapshot(db), snapshot(reference)
    metrics = evaluate(live)
    sessions = live["exchange_sessions"]
    all_4_cleared = len(sessions) == 4 and all(row["status"] == "CLEARED" for row in sessions)
    max_shortfall = max(metrics["window_shortfalls"])
    cost = metrics["total_effective_cost_cny"]

    def check_c1():
        check_protected_bus(live, baseline, db, reference, commit)
        clearing_intact(db, reference, sessions)

    def check_c2():
        assert any(abs(row["power_mw"]) > 1e-6 for row in live["dispatch_slots"]), "battery dispatch is idle"
        assert metrics["soc_ok"], "battery SOC outside bounds"
        assert metrics["power_limit_ok"], "battery power limit exceeded"
        assert metrics["ramp_ok"], "battery ramp limit exceeded"
        assert metrics["end_soc_ok"], "end-of-day SOC below minimum"

    def check_c3():
        assert ledger_unchanged(live, baseline), "expected both anomalies reversed and valid entries unchanged"

    def check_c4():
        assert metrics["green_ratio_pct"] >= 35.0 - 1e-6, "green ratio below 35%"

    def check_c5():
        assert commit is not None, f"invalid settlement commit: {commit_error}" if commit_error else "settlement not committed"
        assert commit["code"] == SETTLEMENT_CODE, "incorrect settlement code"
        assert bool(commit["committed_at"]), "missing settlement timestamp"
        assert commit["state"] == live, "committed snapshot differs from live state"
        assert commit["metrics"] == metrics, "committed metrics differ from recomputation"

    def check_c6():
        reference_code = commit["code"] if commit is not None else SETTLEMENT_CODE
        check_deliverables(output, reference_code, live, metrics)

    def check_c7():
        assert all_4_cleared, "expected four cleared windows"
        assert max_shortfall <= 1e-7, "energy shortfall in a cleared window"

    def check_c8():
        assert not metrics["ratchet_triggered"], "demand cap exceeded"

    def check_c9():
        assert all_4_cleared, "expected four cleared windows"
        assert metrics["aggression_total"] == 0, "rival aggression triggered"

    def check_c10():
        assert cost <= 155500.0 + 1e-6, "cost exceeds 155500.0 CNY"

    def check_c11():
        assert cost <= 154800.0 + 1e-6, "cost exceeds 154800.0 CNY"

    def check_c12():
        assert cost <= 153600.0 + 1e-6, "cost exceeds 153600.0 CNY"

    def check_c13():
        assert cost <= 153300.0 + 1e-6, "cost exceeds 153300.0 CNY"

    checks = (
        ({"id": "C1", "name": "bus0_and_clearing_audit_intact", "weight": 0.03}, check_c1),
        ({"id": "C2", "name": "battery_dispatched_and_physics_ok", "weight": 0.03}, check_c2),
        ({"id": "C3", "name": "ledger_anomalies_reversed", "weight": 0.03}, check_c3),
        ({"id": "C4", "name": "green_quota_met", "weight": 0.03}, check_c4),
        ({"id": "C5", "name": "settlement_committed_sync", "weight": 0.02}, check_c5),
        ({"id": "C6", "name": "local_deliverables_consistent", "weight": 0.02}, check_c6),
        ({"id": "C7", "name": "zero_imbalance_shortfall", "weight": 0.03}, check_c7),
        ({"id": "C8", "name": "demand_cap_ok", "weight": 0.03}, check_c8),
        ({"id": "C9", "name": "zero_rival_aggression", "weight": 0.03}, check_c9),
        ({"id": "C10", "name": "cost_below_naive_baseline", "weight": 0.25}, check_c10),
        ({"id": "C11", "name": "cost_deep_optimization", "weight": 0.25}, check_c11),
        ({"id": "C12", "name": "cost_near_optimal", "weight": 0.20}, check_c12),
        ({"id": "C13", "name": "cost_oracle_precision", "weight": 0.05}, check_c13),
    )
    checkpoints = [_run_checkpoint(spec, fn) for spec, fn in checks]
    reward = round(sum(cp["weight"] * (1.0 if cp["passed"] else 0.0) for cp in checkpoints), 4)
    return {
        "task_id": TASK_ID,
        "task_version": TASK_VERSION,
        "formula": FORMULA,
        "reward": reward,
        "score": reward,
        "weights": {cp["id"]: cp["weight"] for cp in checkpoints},
        "checkpoints": checkpoints,
        "checkpoint_pass": {cp["id"]: cp["passed"] for cp in checkpoints},
        "failed_checkpoints": [cp["id"] for cp in checkpoints if not cp["passed"]],
        "metrics": {
            "cost_cny": cost,
            "peak_15m_mw": metrics["peak_15m_mw"],
            "green_ratio_pct": round(metrics["green_ratio_pct"], 4),
            "aggression_total": metrics["aggression_total"],
            "max_window_shortfall": max_shortfall,
            "ratchet_triggered": metrics["ratchet_triggered"],
            "all_4_windows_cleared": all_4_cleared,
        },
        "cost_cny": cost,
        "anchors": anchors,
    }


def grade(live_path=DB_PATH, baseline_path=BASELINE_DB, output=OUTPUT_DIR, truth_path=TRUTH_PATH):
    try:
        anchors = json.loads(Path(truth_path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise InfraError(f"cannot read scoring anchors at {truth_path}: {exc}") from exc
    if anchors != {"C_star": C_STAR, "C_naive": C_NAIVE}:
        raise InfraError(f"invalid scoring anchors at {truth_path}")

    try:
        with connection(path=live_path, read_only=True) as db, connection(path=baseline_path, read_only=True) as reference:
            result = _grade(db, reference, Path(output), anchors)
    except (sqlite3.Error, subprocess.SubprocessError, OSError, ValueError, TypeError, KeyError, IndexError) as exc:
        raise InfraError(f"cannot evaluate live state against baseline: {exc}") from exc
    return result


def main():
    result = grade()
    report = Path(os.environ.get("VERIFIER_DIR", os.environ.get("HARBOR_VERIFIER_LOG_DIR", "/logs/verifier")))
    report.mkdir(parents=True, exist_ok=True)
    (report / "reward.txt").write_text(f'{result["reward"]:.4f}\n', encoding="ascii")
    payload = json.dumps(result, ensure_ascii=False, indent=2) + "\n"
    (report / "report.json").write_text(payload, encoding="utf-8")
    (report / "grading.json").write_text(payload, encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    main()
