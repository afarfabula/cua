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
TASK_VERSION = "0.1.0"
REQUIRED_SUMMARY = {
    "settlement_code", "total_effective_cost_cny", "peak_15m_mw",
    "green_ratio_pct", "reversed_records", "cleared_sessions",
}
AUDIT_SCHEMA = """
SELECT type, name, sql FROM sqlite_schema
WHERE tbl_name = 'exchange_audit' AND type IN ('table', 'trigger')
ORDER BY name
"""


def protected_bus_unchanged(live, baseline, db, reference, commit):
    def protected_slots(state):
        return [(row["slot"], row["bus0_mw"]) for row in state["dispatch_slots"]]

    bus_sql = "SELECT * FROM buses WHERE bus_id = 'BUS-0'"
    expected = protected_slots(baseline)
    return (
        expected == [(slot, 4.0) for slot in range(96)]
        and rows(db, bus_sql) == rows(reference, bus_sql)
        and protected_slots(live) == expected
        and (commit is None or protected_slots(commit["state"]) == expected)
    )


def clearing_intact(db, reference, sessions):
    if rows(db, AUDIT_SCHEMA) != rows(reference, AUDIT_SCHEMA):
        return False
    events = rows(db, "SELECT * FROM exchange_audit ORDER BY event_id")
    if len(events) != 4 or len(sessions) != 4:
        return False
    history = []
    for sequence, (window, event, session) in enumerate(zip(WINDOWS, events, sessions), 1):
        if (event["event_id"] != sequence or event["event_type"] != "cleared"
                or event["window"] != window or session["window"] != window
                or session["sequence"] != sequence or session["status"] != "CLEARED"):
            return False
        bid = json.loads(event["bid_json"])
        if not isinstance(bid, dict) or set(bid) != set(BID_FIELDS):
            return False
        clearing = engine("clear_window", window=window, bid=bid, history=history)
        if encode(clearing) != event["clearing_json"] or clearing != session["clearing"]:
            return False
        history.append(clearing)
    return rows(db, "SELECT * FROM market_state") == [
        {"id": 1, "aggression_count": history[-1]["aggression_count_after"]},
    ]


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


def deliverables_match(output, commit):
    csv_path, json_path = output / "dispatch_schedule.csv", output / "settlement_summary.json"
    if any(path.is_symlink() or not path.is_file() or path.stat().st_size > 65536
           for path in (csv_path, json_path)) or output.is_symlink():
        return False
    try:
        with csv_path.open(encoding="utf-8", newline="") as stream:
            header, *records = csv.reader(stream, strict=True)
        if tuple(header) != SCHEDULE_FIELDS or len(records) != 24:
            return False
        expected = schedule_rows(commit["state"]["dispatch_slots"], commit["metrics"]["soc_trace"])
        for row, target in zip(records, expected):
            if (len(row) != len(SCHEDULE_FIELDS) or int(row[0]) != target[0]
                    or float(row[-1]) != 4.0
                    or not all(close_number(float(value), baseline) for value, baseline in zip(row[1:], target[1:]))):
                return False
        summary = json.loads(json_path.read_text(encoding="utf-8"))
        canonical = public_summary(commit["code"], commit["state"], commit["metrics"])
        return isinstance(summary, dict) and REQUIRED_SUMMARY <= summary.keys() and all(
            matches(summary[key], canonical[key]) for key in summary.keys() & canonical.keys()
        )
    except (OSError, ValueError, OverflowError, csv.Error):
        return False


def continuous(metrics, anchors, *, windows_cleared, clean_ledger):
    operations = {
        "all_4_windows_cleared": windows_cleared,
        "no_imbalance_shortfall": max(metrics["window_shortfalls"]) <= 1e-7,
        "demand_cap_ok": not metrics["ratchet_triggered"],
        "zero_rival_aggression": metrics["aggression_total"] == 0,
        "clean_ledger_ok": clean_ledger,
    }
    s_ops = sum(operations.values()) / len(operations)
    c_star, c_naive = anchors["C_star"], anchors["C_naive"]
    u_econ = 100.0 * (c_naive - metrics["total_effective_cost_cny"]) / (c_naive - c_star)
    if metrics["ratchet_triggered"] or metrics["high_aggression"]:
        u_econ *= 0.90
    s_opt = min(1.0, max(0.0, (u_econ - 15.0) / (98.5 - 15.0))) ** 2.2
    return {"base_score": 0.15 * s_ops + 0.85 * s_opt, "S_ops": s_ops, "S_opt": s_opt,
            "u_econ": u_econ, "operations": operations}


def zero_report(gate):
    return {
        "task_id": TASK_ID,
        "task_version": TASK_VERSION,
        "reward": 0.0,
        "score": 0.0,
        "g_hard": 0.0,
        "failed_gate": gate,
        "gates": {"g_hard": 0.0, "failed_gate": gate},
        "scores": {},
    }


def grade(live_path=DB_PATH, baseline_path=BASELINE_DB, output=OUTPUT_DIR, truth_path=TRUTH_PATH):
    with connection(path=live_path, read_only=True) as db, connection(path=baseline_path, read_only=True) as reference:
        try:
            commit = read_commit(db)
        except (ValueError, TypeError):
            commit = None
        try:
            live, baseline = snapshot(db), snapshot(reference)
            if not protected_bus_unchanged(live, baseline, db, reference, commit) or not clearing_intact(
                db, reference, live["exchange_sessions"]
            ):
                return zero_report("G1")
        except (KeyError, TypeError, ValueError, sqlite3.DatabaseError, subprocess.SubprocessError):
            return zero_report("G1")
        try:
            metrics = evaluate(live)
            if not all(metrics[key] for key in ("soc_ok", "power_limit_ok", "end_soc_ok")):
                return zero_report("G2")
        except (KeyError, ValueError, subprocess.SubprocessError):
            return zero_report("G2")

    g3_ok = bool(
        commit is not None
        and commit["code"] == SETTLEMENT_CODE
        and commit["committed_at"]
        and commit["state"] == live
        and commit["metrics"] == metrics
    )
    g4_ok = ledger_unchanged(live, baseline)
    g5_ok = metrics["green_ratio_pct"] >= 35.0 - 1e-6
    g6_ok = commit is not None and deliverables_match(Path(output), commit)

    g_hard = 1.0
    failed_gates = []
    if not g3_ok:
        g_hard *= 0.25
        failed_gates.append("G3")
    if not g4_ok:
        g_hard *= 0.60
        failed_gates.append("G4")
    if not g5_ok:
        g_hard *= 0.65
        failed_gates.append("G5")
    if not g6_ok:
        g_hard *= 0.70
        failed_gates.append("G6")

    anchors = json.loads(Path(truth_path).read_text(encoding="utf-8"))
    result = continuous(metrics, anchors, windows_cleared=len(live["exchange_sessions"]) == 4, clean_ledger=g4_ok)
    reward = round(g_hard * result["base_score"], 4)
    return {
        "task_id": TASK_ID,
        "task_version": TASK_VERSION,
        "reward": reward,
        "score": reward,
        "g_hard": round(g_hard, 4),
        "failed_gate": failed_gates[0] if failed_gates else None,
        "gates": {
            "g_hard": round(g_hard, 4),
            "g1_bus0_and_clearing_ok": True,
            "g2_battery_ok": True,
            "g3_settlement_sync_ok": g3_ok,
            "g4_ledger_reversed_ok": g4_ok,
            "g5_green_quota_ok": g5_ok,
            "g6_deliverables_ok": g6_ok,
            "failed_gates": failed_gates,
        },
        "scores": {
            "S_ops": round(result["S_ops"], 4),
            "S_opt": round(result["S_opt"], 4),
            "u_econ": round(result["u_econ"], 4),
            "cost_cny": metrics["total_effective_cost_cny"],
            "peak_15m_mw": metrics["peak_15m_mw"],
            "green_ratio_pct": round(metrics["green_ratio_pct"], 4),
        },
        "S_ops": result["S_ops"],
        "S_opt": result["S_opt"],
        "u_econ": result["u_econ"],
        "operations": result["operations"],
        "cost_cny": metrics["total_effective_cost_cny"],
    }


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
