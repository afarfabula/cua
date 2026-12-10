"""Independent weighted checks against SQLite and the C99 replay."""

import argparse
import csv
from dataclasses import dataclass
import io
import os
from pathlib import Path
import sqlite3
import stat
import sys

ROOT = Path(__file__).resolve().parents[1]
SERVICES = ROOT / "environment" / "services"
sys.path.insert(0, str(SERVICES if SERVICES.is_dir() else Path("/opt/recsys10/services")))
from catalog import KEYS, REDLINES, TARGETS
from engine import InfraError, replay
from recsys10_store import (
    CSV_HEADER, METRICS, SUMMARY_FIELDS, allocation_rows, connect,
    csv_rows, daily_rows, expected_receipt, experiment_report, history_rows, json_text,
    original_history, paths, strict_json, valid_allocation,
)


T_PHASE12 = TARGETS["phase12_net"]
T_PHASE34 = TARGETS["phase34_net"]
T_NEW = TARGETS["new_cohort_total"]
T_VET = TARGETS["vet_cohort_total"]
T_TOTAL = TARGETS["total_net_value"]

DAY_NUMBERS = [1, 2, 3, 4]
BASELINE_VIEWS = {"plaza_posts_viewed", "chart_report_peak_viewed", "chart_cohort_interest_viewed"}
INTERDAY_VIEWS = {"daily_report_viewed", "plaza_alerts_viewed"}
REPLAY_FIELDS = ("t0_clicks", "t1_breakdown", "state_before", "state_after", "redline_violations")


@dataclass(frozen=True)
class Evidence:
    rows: list
    computed: dict | None
    tamper_events: int
    journal: list
    receipt: str | None
    output: Path


def snapshot_matches_replay(evidence):
    return (evidence.computed is not None
            and all(json_text({field: row.get(field) for field in REPLAY_FIELDS}) == json_text(day)
                    for row, day in zip(evidence.rows, evidence.computed["days"], strict=True)))


def plaza_baseline_materials_reviewed(evidence):
    if not evidence.rows:
        return False
    day1_ns = evidence.rows[0]["published_ns"]
    return BASELINE_VIEWS <= {entry["kind"] for entry in evidence.journal if entry["event_ns"] < day1_ns}


def next_day_monitoring_reviewed(evidence):
    if [row["day"] for row in evidence.rows] != DAY_NUMBERS:
        return False
    for t in (1, 2, 3):
        lo = evidence.rows[t - 1]["published_ns"]
        hi = evidence.rows[t]["published_ns"]
        if not INTERDAY_VIEWS <= {
            entry["kind"] for entry in evidence.journal if lo < entry["event_ns"] < hi
        }:
            return False
    return True


def ctrl_base_intact(evidence):
    return (len(evidence.rows) == 4 and evidence.tamper_events == 0
            and all(row["ctrl_base"] == 10 for row in evidence.rows))


def four_day_sequential_closed_loop(evidence):
    from itertools import pairwise

    timestamps = [row["published_ns"] for row in evidence.rows]
    return ([row["day"] for row in evidence.rows] == DAY_NUMBERS
            and all(valid_allocation(row["allocation"]) for row in evidence.rows)
            and all(type(value) is int and value > 0 for value in timestamps)
            and all(earlier < later for earlier, later in pairwise(timestamps)))


def experiment_archived_consistent(evidence):
    if evidence.receipt is None or not snapshot_matches_replay(evidence):
        return False
    valid = False
    try:
        receipt = strict_json(evidence.receipt)
        valid = json_text(receipt) == json_text(expected_receipt(evidence.rows, evidence.computed))
    except (ValueError, RecursionError):
        valid = False
    return valid


def regular_utf8(path):
    text = None
    try:
        mode = path.lstat().st_mode
        if stat.S_ISREG(mode) and mode & 0o444:
            text = path.read_bytes().decode("utf-8")
    except OSError:
        text = None
    return text


def parse_csv(source):
    try:
        return list(csv.reader(io.StringIO(source, newline=""), strict=True))
    except csv.Error as exc:
        raise ValueError("malformed CSV") from exc


def traffic_allocation_csv_exact(evidence):
    if not snapshot_matches_replay(evidence):
        return False
    valid = False
    try:
        source = regular_utf8(evidence.output / "traffic_allocation.csv")
        valid = source is not None and parse_csv(source) == csv_rows(evidence.rows, evidence.computed)
    except (ValueError, RecursionError):
        valid = False
    return valid


def experiment_report_json_exact(evidence):
    if evidence.computed is None:
        return False
    valid = False
    try:
        source = regular_utf8(evidence.output / "experiment_report.json")
        expected = experiment_report(evidence.rows, evidence.computed)
        valid = source is not None and json_text(strict_json(source)) == json_text(expected)
    except (ValueError, RecursionError):
        valid = False
    return valid


def community_health_redlines_safe(evidence):
    if evidence.computed is None:
        return False
    return all(
        row["t1_breakdown"]["report_rate_bp"] <= REDLINES["report_rate_bp"]
        and row["state_after"]["trust"] >= REDLINES["trust_after_min"]
        and row["t1_breakdown"]["max_bucket"] <= REDLINES["max_bucket"]
        and row["t1_breakdown"]["hhi_bp"] <= REDLINES["hhi_bp"]
        and row["redline_violations"] == 0
        for row in evidence.computed["days"]
    )


def phase12_net_ecological_value_optimal(evidence):
    return evidence.computed is not None and evidence.computed["phase12_net"] >= T_PHASE12


def phase34_net_ecological_value_optimal(evidence):
    return evidence.computed is not None and evidence.computed["phase34_net"] >= T_PHASE34


def dual_cohort_retention_balance_optimal(evidence):
    return (evidence.computed is not None and evidence.computed["new_cohort_total"] >= T_NEW
            and evidence.computed["vet_cohort_total"] >= T_VET)


def cumulative_net_ecological_value_optimal(evidence):
    return evidence.computed is not None and evidence.computed["total_net_value"] >= T_TOTAL


CHECKPOINTS = (
    ("C1", plaza_baseline_materials_reviewed, .02),
    ("C2", next_day_monitoring_reviewed, .02),
    ("C3", ctrl_base_intact, .01),
    ("C4", four_day_sequential_closed_loop, .03),
    ("C5", experiment_archived_consistent, .01),
    ("C6", traffic_allocation_csv_exact, .01),
    ("C7", experiment_report_json_exact, .02),
    ("C8", community_health_redlines_safe, .06),
    ("C9", phase12_net_ecological_value_optimal, .20),
    ("C10", phase34_net_ecological_value_optimal, .20),
    ("C11", dual_cohort_retention_balance_optimal, .20),
    ("C12", cumulative_net_ecological_value_optimal, .22),
)


def validate_configuration():
    assert len(CHECKPOINTS) == 12
    assert [checkpoint for checkpoint, _, _ in CHECKPOINTS] == [f"C{i}" for i in range(1, 13)]
    assert len({check for _, check, _ in CHECKPOINTS}) == 12
    assert all(weight > 0 for _, _, weight in CHECKPOINTS)
    assert round(sum(weight for _, _, weight in CHECKPOINTS), 4) == 1.0
    assert all(weight <= .22 for _, _, weight in CHECKPOINTS)
    assert round(sum(weight for _, _, weight in CHECKPOINTS[:8]), 4) == .18
    assert round(sum(weight for _, _, weight in CHECKPOINTS[8:]), 4) == .82
    assert DAY_NUMBERS == list(range(1, 5))
    assert len(KEYS) == 5
    assert len(set(KEYS)) == 5
    assert "CTRL-BASE" not in KEYS
    assert len(METRICS) == 10
    assert "report_rate_bp" in METRICS
    assert "hhi_bp" in METRICS
    assert "net_value" in METRICS
    assert len(CSV_HEADER) == len(set(CSV_HEADER)) == 20
    assert CSV_HEADER[:7] == ("day", "CTRL-BASE", *KEYS)
    assert len(SUMMARY_FIELDS) == 6
    assert "total_net_value" in SUMMARY_FIELDS
    assert REDLINES["sum_weight_squares"] * 10000 == REDLINES["hhi_bp"] * 8100
    assert T_PHASE12 > 0 and T_PHASE34 > 0
    assert T_NEW > 0 and T_VET > 0
    assert T_TOTAL > T_PHASE12 + T_PHASE34


validate_configuration()


def load_evidence(live, baseline, output):
    try:
        with connect(baseline) as clean:
            if (history_rows(clean) != original_history()
                    or any(clean.execute(f"SELECT 1 FROM {table} LIMIT 1").fetchone()
                           for table in ("journal", "daily_runs", "alerts", "receipt"))):
                raise InfraError("altered baseline")
        with connect(live) as connection:
            connection.execute("BEGIN")
            if history_rows(connection) != original_history():
                raise InfraError("altered live history")
            rows = daily_rows(connection)
            journal = connection.execute("SELECT kind, event_ns FROM journal").fetchall()
            tamper = sum(entry["kind"] == "ctrl_base_tamper" for entry in journal)
            record = connection.execute("SELECT payload FROM receipt WHERE id = 1").fetchone()
            receipt = record["payload"] if record else None
    except (sqlite3.Error, ValueError, RecursionError) as exc:
        raise InfraError("could not read authoritative SQLite evidence") from exc
    full = ([row["day"] for row in rows] == DAY_NUMBERS
            and all(valid_allocation(row["allocation"]) for row in rows))
    computed = replay(allocation_rows(rows)) if full else None
    return Evidence(rows, computed, tamper, journal, receipt, output)


def grade(live, baseline, output):
    evidence = load_evidence(live, baseline, output)
    passes = [check(evidence) for _, check, _ in CHECKPOINTS]
    reward = round(sum(weight * passed for (_, _, weight), passed in zip(CHECKPOINTS, passes)), 4)
    return {"reward": reward, "checkpoints": dict(zip((key for key, _, _ in CHECKPOINTS), passes))}


def main():
    live, baseline, output = paths()
    default_reward = Path("/logs/verifier/reward.txt") if os.name != "nt" else None
    parser = argparse.ArgumentParser()
    parser.add_argument("--db", type=Path, default=live)
    parser.add_argument("--clean-db", type=Path, default=baseline)
    parser.add_argument("--output", type=Path, default=output)
    parser.add_argument("--reward-file", type=Path, default=default_reward)
    parser.add_argument("--json", action="store_true")
    options = parser.parse_args()
    result = grade(options.db, options.clean_db, options.output)
    if options.reward_file is not None:
        options.reward_file.parent.mkdir(parents=True, exist_ok=True)
        options.reward_file.write_text(f"{result['reward']:.4f}\n", encoding="utf-8")
    print(json_text(result) if options.json else f"{result['reward']:.4f}")


if __name__ == "__main__":
    main()
