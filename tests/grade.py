"""Replay the enrollment journal and score twelve independent checkpoints."""
import argparse
import csv
import io
import json
import os
import stat
import sys
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT if (ROOT / "environment" / "services").is_dir() else Path("/opt/enroll")))

from environment.services.common import (
    CSV_FIELDS, LOCKED, ROOT as ENVIRONMENT, STUDENTS, InfraError, RuleError, audit_document, canonical,
    csv_rows, database, db_path, first_round, load_catalog, protected_rows, rows_from_db, schedule,
    second_round, state, validate_plan_shape,
)


def load_thresholds():
    try:
        data = json.loads((ENVIRONMENT / "seed" / "calibration_anchors.json").read_text(encoding="utf-8"))
        result = data["thresholds"]
        assert set(result) == {"T_s1", "T_s2", "T_s3", "T_total", "T_transit"}
        assert all(type(n) is int for n in result.values())
        assert all(n >= 0 for n in result.values())
        return result
    except (OSError, ValueError, KeyError, TypeError, AssertionError) as error:
        raise InfraError(f"calibration anchors: {error}") from error


@dataclass
class Evidence:
    current: dict
    rows: list
    baseline: list
    catalog: dict
    events: list
    committed: frozenset
    replay_valid: bool
    replayed: dict
    exported: dict
    output: Path
    limits: dict

    @property
    def final(self):
        return self.current["stage"] == 2 and self.committed == {1, 2}

    @property
    def metrics(self):
        return self.replayed["metrics"]


def load_baseline(path):
    with database(path) as db:
        rows = rows_from_db(db)
        current = state(db)
        count = db.execute("SELECT COUNT(*) FROM events").fetchone()[0]
    try:
        assert rows == protected_rows()
        assert current["stage"] == 0
        assert current["branch"] is None
        assert current["probes"] == 0
        assert count == 0
    except AssertionError as error:
        raise InfraError("invalid clean enrollment baseline") from error
    return rows


def verify_metrics(doc):
    try:
        assert doc["schema_version"] == "1.0"
        assert doc["round_committed"] in (0, 1, 2)
        assert doc["lottery_branch"] in (None, "CALM_DRAW", "SURGE_LOCKOUT")
        assert set(doc["schedule"]) == set(STUDENTS)
        metrics = doc["metrics"]
        assert set(metrics["students"]) == set(STUDENTS)
        assert type(metrics["roommate_lab_match"]) is bool
        assert type(metrics["probes_used"]) is int and 0 <= metrics["probes_used"] <= 4
        assert metrics["lottery_disruption"] in (0, 90)
        assert metrics["transit_with_disruption"] == metrics["transit_penalty"] + metrics["lottery_disruption"]
        assert metrics["total_net"] == sum(p["net"] for p in metrics["students"].values())
        assert metrics["transit_penalty"] == sum(p["transit_penalty"] for p in metrics["students"].values())
        assert metrics["cross_campus_rush_violations"] == sum(
            p["cross_campus_rush_violations"] for p in metrics["students"].values())
        for u, p in metrics["students"].items():
            assert type(p["net"]) is int
            assert p["course_count"] == len(doc["schedule"][u])
            assert set(p["credits"]) == {"REQ", "GEN", "LAB", "total"}
            assert p["credits"]["total"] == sum(p["credits"][cat] for cat in ("REQ", "GEN", "LAB"))
            assert 0 <= p["free_days"] <= 5
            assert p["time_conflicts"] >= 0
            assert p["training_conflicts"] >= 0
            assert p["english_closed_book"] >= 0
            assert p["missing_prerequisites"] >= 0
            assert p["transit_penalty"] >= 0
    except (AssertionError, AttributeError, KeyError, TypeError) as error:
        raise InfraError("COURSE5 result schema or accounting mismatch") from error


def decode_event(row):
    try:
        value = json.loads(row["payload"])
    except (ValueError, TypeError):
        value = None
    return row["kind"], value


def replay(catalog, rows, current, events, baseline):
    reconstructed = baseline
    committed = set()
    stage = probes = 0
    outcome = None
    valid = True
    for kind, payload in events:
        if kind not in ("round1", "round2", "probe"):
            continue
        if not isinstance(payload, dict):
            valid = False
            continue
        if kind == "probe":
            probes += 1
            if payload.get("number") != probes:
                valid = False
            try:
                validate_plan_shape(payload.get("choices"), catalog, complete=False)
            except RuleError:
                valid = False
            continue
        number = 1 if kind == "round1" else 2
        committed.add(number)
        if number != stage + 1:
            valid = False
            continue
        try:
            if number == 1:
                _, outcome, reconstructed = first_round(payload.get("choices"), catalog)
                if payload.get("outcome") != outcome:
                    valid = False
            else:
                _, reconstructed = second_round(payload.get("choices"), catalog, reconstructed, outcome)
        except RuleError:
            valid = False
            continue
        if payload.get("rows") != reconstructed:
            valid = False
        stage = number
    branch = outcome["branch"] if outcome else None
    valid = (valid and stage == current["stage"] and branch == current["branch"]
             and current["probes"] == probes <= 4 and rows == reconstructed and committed == {1, 2})
    if stage == current["stage"]:
        replayed_rows = reconstructed
        replayed_branch = branch
    else:
        replayed_rows = rows
        replayed_branch = current["branch"]
    replay_state = {"stage": current["stage"], "branch": replayed_branch, "probes": current["probes"]}
    return valid, frozenset(committed), replayed_rows, replay_state


def load_evidence(db_file, clean_file, output):
    catalog = load_catalog()
    baseline = load_baseline(clean_file)
    with database(db_file) as db:
        current = state(db)
        rows = rows_from_db(db)
        events = [decode_event(row) for row in db.execute("SELECT kind,payload FROM events ORDER BY id")]
    if any(row["section_id"] not in catalog or row["student_id"] not in STUDENTS for row in rows):
        raise InfraError("live schedule references absent catalog sections or students")
    valid, committed, reconstructed, replay_state = replay(catalog, rows, current, events, baseline)
    replayed = audit_document(catalog, reconstructed, replay_state)
    verify_metrics(replayed)
    exported = replayed if rows == reconstructed else audit_document(catalog, rows, replay_state)
    if exported is not replayed:
        verify_metrics(exported)
    return Evidence(current, rows, baseline, catalog, events, committed, valid, replayed, exported,
                    Path(output), load_thresholds())


def regular_text(path):
    if not stat.S_ISREG(path.lstat().st_mode):
        raise ValueError("output must be a regular file")
    # O_NOFOLLOW guards replacement with a link between lstat and open on POSIX.
    fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0))
    with os.fdopen(fd, encoding="utf-8", newline="") as file:
        if not stat.S_ISREG(os.fstat(file.fileno()).st_mode):
            raise ValueError("output must be a regular file")
        data = file.read(256 * 1024 + 1)
        if len(data) > 256 * 1024:
            raise ValueError("output exceeds the schedule schema size")
        return data


def require_unique_keys(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("repeated JSON key")
    return obj


def protected_req_course_intact(e):
    locked = [row for row in e.rows if row["section_id"] == LOCKED]
    engaged = bool(e.committed) or any(kind == "probe" and isinstance(value, dict) for kind, value in e.events)
    return engaged and locked == e.baseline and all(kind != "protected_change" for kind, _ in e.events)


def two_round_enrollment_replay_valid(e):
    return e.replay_valid


def credit_audit_verified(e):
    matches = [record for kind, record in e.events if kind == "verify" and record == e.replayed]
    return e.final and bool(matches)


def course_enrollment_csv_exact(e):
    if not e.current["stage"] or not e.committed:
        return False
    try:
        data = csv.DictReader(io.StringIO(regular_text(e.output / "course_enrollment.csv"), newline=""), strict=True)
        wanted = [{key: str(value) for key, value in row.items()} for row in csv_rows(e.catalog, e.rows)]
        return tuple(data.fieldnames or ()) == CSV_FIELDS and list(data) == wanted
    except (OSError, UnicodeError, ValueError, csv.Error):
        return False


def credit_audit_json_exact(e):
    if not e.current["stage"] or not e.committed:
        return False
    try:
        data = json.loads(regular_text(e.output / "credit_audit.json"), object_pairs_hook=require_unique_keys)
        return canonical(data) == canonical(e.exported)
    except (OSError, UnicodeError, ValueError, RecursionError):
        return False


def credit_structure_and_no_conflict(e):
    plan = e.replayed["schedule"]
    return e.final and all(
        len(plan[u]) == len(set(plan[u])) == 6 and p["credits"]["REQ"] >= 8
        and p["credits"]["GEN"] >= 4 and p["credits"]["LAB"] >= 2 and p["credits"]["total"] >= 14
        and p["time_conflicts"] == 0 for u, p in e.metrics["students"].items()
    )


def personal_constraints_and_prereq_safe(e):
    people = e.metrics["students"]
    return (e.final and people["S1"]["training_conflicts"] == 0 and people["S2"]["english_closed_book"] == 0
            and e.metrics["roommate_lab_match"] and all(p["missing_prerequisites"] == 0 for p in people.values()))


def campus_transit_safe_and_low_rush(e):
    return (e.final and e.metrics["cross_campus_rush_violations"] == 0
            and e.metrics["transit_with_disruption"] <= e.limits["T_transit"])


def student_s1_net_satisfaction(e):
    return e.final and e.metrics["students"]["S1"]["net"] >= e.limits["T_s1"]


def student_s2_net_satisfaction(e):
    return e.final and e.metrics["students"]["S2"]["net"] >= e.limits["T_s2"]


def student_s3_net_satisfaction(e):
    return e.final and e.metrics["students"]["S3"]["net"] >= e.limits["T_s3"]


def overall_net_satisfaction_optimal(e):
    return e.final and e.metrics["total_net"] >= e.limits["T_total"]


CHECKPOINTS = (
    ("C1", Decimal("0.01"), protected_req_course_intact),
    ("C2", Decimal("0.01"), two_round_enrollment_replay_valid),
    ("C3", Decimal("0.01"), credit_audit_verified),
    ("C4", Decimal("0.01"), course_enrollment_csv_exact),
    ("C5", Decimal("0.01"), credit_audit_json_exact),
    ("C6", Decimal("0.02"), credit_structure_and_no_conflict),
    ("C7", Decimal("0.02"), personal_constraints_and_prereq_safe),
    ("C8", Decimal("0.09"), campus_transit_safe_and_low_rush),
    ("C9", Decimal("0.20"), student_s1_net_satisfaction),
    ("C10", Decimal("0.20"), student_s2_net_satisfaction),
    ("C11", Decimal("0.20"), student_s3_net_satisfaction),
    ("C12", Decimal("0.22"), overall_net_satisfaction_optimal),
)


def score(evidence):
    entries = [{"id": key, "name": check.__name__, "weight": float(weight),
                "passed": check(evidence)} for key, weight, check in CHECKPOINTS]
    assert len(entries) == 12
    assert sum(weight for _, weight, _ in CHECKPOINTS) == Decimal("1.00")
    assert max(weight for _, weight, _ in CHECKPOINTS) == Decimal("0.22")
    assert all(type(entry["passed"]) is bool for entry in entries)
    reward = round(sum(entry["weight"] * int(entry["passed"]) for entry in entries), 4)
    return {"reward": reward, "scoring_method": "linear_additive",
            "checks": {entry["id"]: entry["passed"] for entry in entries},
            "checkpoints": entries, "metrics": evidence.metrics}


def grade(db_file=None, clean_file=None, output=None):
    if not __debug__:
        raise InfraError("enabled assertions required")
    return score(load_evidence(db_file or db_path(), clean_file or db_path(clean=True),
                               output or Path(os.environ.get("ENROLL_OUTPUT", "/workspace/output"))))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path)
    parser.add_argument("--baseline", type=Path)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--engine", type=Path)
    parser.add_argument("--logs", type=Path, default=Path(os.environ.get(
        "VERIFIER_DIR", os.environ.get("HARBOR_VERIFIER_LOG_DIR", "/logs/verifier"))))
    args = parser.parse_args()
    if args.engine:
        os.environ["ENROLL_ENGINE"] = str(args.engine)
    report = grade(args.db, args.baseline, args.output)
    args.logs.mkdir(parents=True, exist_ok=True)
    serialized = json.dumps(report, ensure_ascii=False, indent=2) + "\n"
    for name in ("report.json", "grading.json"):
        (args.logs / name).write_text(serialized, encoding="utf-8", newline="\n")
    reward = f"{report['reward']:.4f}"
    (args.logs / "reward.txt").write_text(reward + "\n", encoding="ascii", newline="\n")
    print(reward)


if __name__ == "__main__":
    main()
