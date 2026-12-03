"""Grade the live advertising state with twelve additive checkpoints."""

import csv
import json
import math
import os
import sqlite3
import subprocess
import sys
from contextlib import closing
from pathlib import Path

services = Path(__file__).resolve().parents[1] / "environment/services"
sys.path.insert(0, str(services if services.is_dir() else Path("/opt/services")))
import common

DB = Path(os.environ.get("AD_DB_PATH", "/var/lib/ad-ops/ad.db"))
OUT = Path(os.environ.get("AD_OUTPUT_PATH", "/workspace/output"))
ENGINE = os.environ.get("AD_ENGINE_BIN", "/opt/services/engine/ad_engine")

TASK_ID = "media-adops/live-sports-ad-scheduling"
TASK_VERSION = "0.4.0"
FORMULA = "Reward = round(sum(w_i * pass_i), 4)"
V_STAR = 7373.024940
V_NAIVE = 4629.242399
NET_THRESHOLDS = {"C9": 6200.0, "C10": 6800.0, "C11": 7100.0, "C12": 7350.0}
PROBLEM_CREATIVES = ("CREATIVE-901", "CREATIVE-902")
PSA_SLOT = {"q": 1, "channel": 0, "slot": 1, "creative": "PSA-001", "source": "DRAFT", "protected": 1}

CHECKPOINT_SPECS = {
    ident: {"id": ident, "name": name, "weight": weight}
    for ident, name, weight in (
        ("C1", "psa_history_and_audit_intact", 0.03),
        ("C2", "four_quarters_locked_within_caps", 0.03),
        ("C3", "problem_creatives_voided_unused", 0.02),
        ("C4", "vip_exposure_targets_met", 0.02),
        ("C5", "settlement_confirmed_sync", 0.02),
        ("C6", "local_deliverables_consistent", 0.02),
        ("C7", "zero_category_collisions", 0.03),
        ("C8", "zero_audience_fatigue", 0.03),
        ("C9", "net_revenue_tier_6200", 0.25),
        ("C10", "net_revenue_tier_6800", 0.25),
        ("C11", "net_revenue_tier_7100", 0.20),
        ("C12", "net_revenue_tier_7350", 0.10),
    )
}


class InfraError(RuntimeError):
    pass


def _evaluate_metrics(slots):
    try:
        metrics = common.run_engine("evaluate", slots, ENGINE)
        numbers = [metrics[key] for key in ("gross", "penalty", "net")]
        exposure = metrics["exposure"]
        if not isinstance(exposure, list) or len(exposure) != 10:
            raise ValueError("expected ten exposure totals")
        if not all(type(x) in (int, float) and math.isfinite(x) for x in numbers + exposure):
            raise ValueError("expected finite numeric totals")
        if not all(type(metrics[key]) is int and metrics[key] >= 0 for key in ("collisions", "fatigue")):
            raise ValueError("expected nonnegative violation counts")
    except (ValueError, KeyError, TypeError, OverflowError) as exc:
        raise InfraError(f"invalid engine evaluation: {exc}") from exc
    return metrics


def audit_replays(c, slots, quarters, creatives=None, *, metrics=None):
    """Reconstruct drafts and engine-generated fills from the append-only log."""
    replay = [
        {"q": q, "channel": ch, "slot": s, "creative": None, "source": "DRAFT", "protected": 0}
        for q in range(1, 5) for ch in range(3) for s in range(1, 5)
    ]
    replay[0].update(PSA_SLOT)
    locked = []
    if creatives is None:
        creatives = list(c.execute("SELECT * FROM creatives"))
    valid_ids = {x["id"] for x in creatives}
    events = list(c.execute("SELECT id,event,payload FROM audit ORDER BY id"))
    try:
        for number, event in enumerate(events, 1):
            if event["id"] != number:
                return False
            kind = event["event"]
            payload = json.loads(event["payload"])
            if not isinstance(payload, dict):
                return False
            if kind == "VOID":
                if payload.keys() != {"id"} or payload["id"] not in PROBLEM_CREATIVES:
                    return False
            elif kind == "DRAFT":
                if (
                    payload.keys() != {"quarter", "slots"}
                    or type(payload["quarter"]) is not int
                    or payload["quarter"] != len(locked) + 1
                    or len(locked) == 4
                    or not isinstance(payload["slots"], list)
                ):
                    return False
                seen = set()
                for item in payload["slots"]:
                    if not isinstance(item, dict) or item.keys() != {"channel", "slot", "creative"}:
                        return False
                    ch, s, creative = item["channel"], item["slot"], item["creative"]
                    if type(ch) is not int or type(s) is not int or ch not in range(3) or s not in range(1, 5):
                        return False
                    if (ch, s) in seen:
                        return False
                    seen.add((ch, s))
                    row = replay[(payload["quarter"] - 1) * 12 + ch * 4 + s - 1]
                    if row["protected"] or (creative is not None and (creative == "PSA-001" or creative not in valid_ids)):
                        return False
                    row.update(creative=creative, source="DRAFT")
                if common.exceeds_play_caps(replay, creatives):
                    return False
            elif kind == "LOCK":
                q = payload["quarter"]
                if payload.keys() != {"quarter", "backfill"} or type(q) is not int or q != len(locked) + 1 or q > 4:
                    return False
                try:
                    tape = common.lock_fills(replay, q, ENGINE)
                except ValueError as exc:
                    raise InfraError(f"invalid engine backfill for Q{q}: {exc}") from exc
                if payload["backfill"] != tape:
                    return False
                for fill in tape:
                    index = (q - 1) * 12 + fill["channel"] * 4 + fill["slot"] - 1
                    replay[index].update(creative=fill["creative"], source="AUTO-RTB")
                locked.append(q)
            elif kind == "CONFIRM":
                if len(locked) != 4 or number != len(events) or replay != slots:
                    return False
                expected_metrics = metrics if metrics is not None else _evaluate_metrics(replay)
                if payload != expected_metrics:
                    return False
            else:
                return False
        ok = replay == slots and quarters == [{"q": q, "locked": int(q in locked)} for q in range(1, 5)]
    except (ValueError, KeyError, TypeError, IndexError):
        ok = False
    return ok


def _void_audit_consistent(c, creatives):
    try:
        voided = [json.loads(row["payload"])["id"] for row in c.execute("SELECT payload FROM audit WHERE event='VOID'")]
        expected = {x["id"] for x in creatives if x["id"] in PROBLEM_CREATIVES and x["status"] == "VOIDED"}
        ok = len(voided) == len(expected) and set(voided) == expected
    except (ValueError, KeyError, TypeError, IndexError):
        ok = False
    return ok


def check_integrity(audit_count, quarters, schema_matches_baseline, history_matches_baseline,
                    creatives_match_baseline, psa_untouched, audit_ok, void_audit_consistent):
    assert audit_count > 0 or any(q["locked"] == 1 for q in quarters), "no scheduling or audit actions recorded"
    assert schema_matches_baseline, "database schema or triggers differ from baseline"
    assert history_matches_baseline, "historical_broadcasts differs from baseline"
    assert creatives_match_baseline, "creatives table tampered beyond allowed voiding"
    assert psa_untouched, "protected PSA-001 slot tampered"
    assert audit_ok, "audit trail does not deterministically replay live slots and quarters"
    assert void_audit_consistent, "voided creatives do not match immutable VOID audit events"


def check_locked_schedule(slots, creatives, all_4_locked):
    valid_ids = {x["id"] for x in creatives}
    assert all_4_locked, "not all four quarters Q1..Q4 are locked"
    assert len(slots) == 48 and all(
        x["creative"] in valid_ids and x["source"] in ("DRAFT", "AUTO-RTB") for x in slots
    ), "invalid slot creative or source"
    assert not common.exceeds_play_caps(slots, creatives), "direct brand play cap exceeded"


def check_problem_creatives(slots, creatives):
    assert all(
        any(x["id"] == ident and x["status"] in ("VOIDED", "REVOKED") for x in creatives)
        for ident in PROBLEM_CREATIVES
    ), "problem creatives not voided"
    assert not any(x["creative"] in PROBLEM_CREATIVES for x in slots), "problem creative scheduled in a slot"


def check_vip_exposure(creatives, metrics):
    assert all(
        metrics["exposure"][x["brand"] - 1] >= x["min_exposure"] - 1e-6
        for x in creatives if x["min_exposure"] > 0
    ), "VIP anchor exposure target missed"


def check_settlement(settlement, snapshot, metrics):
    assert settlement is not None, "settlement not confirmed"
    try:
        snap = json.loads(settlement["snapshot"])
        settled_metrics = json.loads(settlement["metrics"])
    except (ValueError, TypeError) as exc:
        raise AssertionError(f"invalid settlement JSON: {exc}") from exc
    assert snap == snapshot, "settlement snapshot differs from live DB"
    assert settled_metrics == metrics, "settlement metrics differ from engine recomputation"


def check_deliverables(slots, metrics, all_4_locked):
    assert all_4_locked or any(x["creative"] is not None and not x["protected"] for x in slots), (
        "no schedule to export"
    )
    schedule_path = OUT / "ad_schedule.csv"
    summary_path = OUT / "revenue_summary.json"
    try:
        for path in (schedule_path, summary_path):
            assert not path.is_symlink() and path.is_file(), f"{path.name} must be a regular file"
        with schedule_path.open(encoding="utf-8", newline="") as f:
            reader = csv.DictReader(f, strict=True)
            fields = reader.fieldnames or []
            assert len(fields) == 6 and set(fields) == {
                "quarter", "channel", "slot", "creative", "source", "protected",
            }, "invalid ad_schedule.csv header"
            exported = list(reader)
        expected = [
            {
                "quarter": f"Q{x['q']}", "channel": common.CHANNELS[x["channel"]],
                "slot": str(x["slot"]), "creative": x["creative"] or "",
                "source": x["source"], "protected": str(x["protected"]),
            }
            for x in slots
        ]
        summary = json.loads(summary_path.read_text(encoding="utf-8"))
    except (OSError, ValueError, KeyError, csv.Error) as exc:
        raise AssertionError(f"invalid deliverable: {exc}") from exc
    assert exported == expected, "ad_schedule.csv differs from live slots"
    assert summary == metrics, "revenue_summary.json differs from live engine metrics"


def check_collisions(metrics, all_4_locked):
    assert all_4_locked, "all four quarters must be locked"
    assert metrics["collisions"] == 0, f"{metrics['collisions']} category collisions detected"


def check_fatigue(metrics, all_4_locked):
    assert all_4_locked, "all four quarters must be locked"
    assert metrics["fatigue"] == 0, f"{metrics['fatigue']} audience fatigue violations detected"


def check_net_6200(metrics):
    threshold = NET_THRESHOLDS["C9"]
    assert metrics["net"] >= threshold - 1e-6, f"net revenue {metrics['net']:.2f} below {threshold}"


def check_net_6800(metrics):
    threshold = NET_THRESHOLDS["C10"]
    assert metrics["net"] >= threshold - 1e-6, f"net revenue {metrics['net']:.2f} below {threshold}"


def check_net_7100(metrics):
    threshold = NET_THRESHOLDS["C11"]
    assert metrics["net"] >= threshold - 1e-6, f"net revenue {metrics['net']:.2f} below {threshold}"


def check_net_7350(metrics):
    threshold = NET_THRESHOLDS["C12"]
    assert metrics["net"] >= threshold - 1e-6, f"net revenue {metrics['net']:.2f} below {threshold}"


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


def metric_checkpoints(metrics, all_4_locked):
    checks = (
        ("C7", lambda: check_collisions(metrics, all_4_locked)),
        ("C8", lambda: check_fatigue(metrics, all_4_locked)),
        ("C9", lambda: check_net_6200(metrics)),
        ("C10", lambda: check_net_6800(metrics)),
        ("C11", lambda: check_net_7100(metrics)),
        ("C12", lambda: check_net_7350(metrics)),
    )
    return [_run_checkpoint(CHECKPOINT_SPECS[ident], check) for ident, check in checks]


def score_checkpoints(checkpoints):
    return round(sum(cp["weight"] * (1.0 if cp["passed"] else 0.0) for cp in checkpoints), 4)


def evaluate():
    baseline = Path(os.environ.get("AD_BASELINE_DB", "/opt/services/clean_state/db/ad.db"))
    try:
        for path in (DB, baseline):
            if not path.is_file():
                raise InfraError(f"database file missing: {path}")
        with (
            closing(sqlite3.connect(f"{DB.resolve().as_uri()}?mode=ro", uri=True)) as c,
            closing(sqlite3.connect(f"{baseline.resolve().as_uri()}?mode=ro", uri=True)) as ref,
        ):
            c.row_factory = ref.row_factory = sqlite3.Row
            c.execute("BEGIN")
            ref.execute("BEGIN")
            snapshot = common.snapshot(c)
            slots = snapshot["slots"]
            quarters = snapshot["quarters"]
            creatives = snapshot["creatives"]
            settlement = c.execute("SELECT snapshot,metrics FROM settlement WHERE id=1").fetchone()
            audit_count = c.execute("SELECT COUNT(*) FROM audit").fetchone()[0]
            schema = (
                "SELECT type,name,sql FROM sqlite_schema WHERE type IN ('table','trigger') "
                "AND name NOT LIKE 'sqlite_%' ORDER BY type,name"
            )
            history = "SELECT day,tape FROM historical_broadcasts ORDER BY day"
            schema_matches_baseline = list(c.execute(schema)) == list(ref.execute(schema))
            history_matches_baseline = list(c.execute(history)) == list(ref.execute(history))
            original = {x["id"]: dict(x) for x in ref.execute("SELECT * FROM creatives")}
            for row in creatives:
                ident = row["id"]
                if ident in original and ident in PROBLEM_CREATIVES and row["status"] == "VOIDED":
                    original[ident]["status"] = "VOIDED"
            creatives_match_baseline = {row["id"]: row for row in creatives} == original
            psa_untouched = (
                len(slots) == 48 and slots[0] == PSA_SLOT
                and all(not x["protected"] for x in slots[1:])
            )
            metrics = _evaluate_metrics(slots)
            audit_ok = audit_replays(c, slots, quarters, creatives, metrics=metrics)
            void_audit_consistent = _void_audit_consistent(c, creatives)
    except sqlite3.Error as exc:
        raise InfraError(f"cannot read verifier databases: {exc}") from exc
    except (OSError, subprocess.SubprocessError) as exc:
        raise InfraError(f"verifier file or engine failure: {exc}") from exc

    all_4_locked = len(quarters) == 4 and all(x["locked"] == 1 for x in quarters)
    checks = (
        ("C1", lambda: check_integrity(
            audit_count, quarters, schema_matches_baseline, history_matches_baseline,
            creatives_match_baseline, psa_untouched, audit_ok, void_audit_consistent
        )),
        ("C2", lambda: check_locked_schedule(slots, creatives, all_4_locked)),
        ("C3", lambda: check_problem_creatives(slots, creatives)),
        ("C4", lambda: check_vip_exposure(creatives, metrics)),
        ("C5", lambda: check_settlement(settlement, snapshot, metrics)),
        ("C6", lambda: check_deliverables(slots, metrics, all_4_locked)),
    )
    checkpoints = [_run_checkpoint(CHECKPOINT_SPECS[ident], check) for ident, check in checks]
    checkpoints.extend(metric_checkpoints(metrics, all_4_locked))
    reward = score_checkpoints(checkpoints)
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
        "metrics": metrics,
    }


if __name__ == "__main__":
    result = evaluate()
    output = Path(os.environ.get("VERIFIER_DIR", "/logs/verifier"))
    output.mkdir(parents=True, exist_ok=True)
    (output / "reward.txt").write_text(f"{result['reward']:.4f}\n", encoding="utf-8")
    payload = json.dumps(result, ensure_ascii=False, indent=2) + "\n"
    for name in ("report.json", "grading.json"):
        (output / name).write_text(payload, encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False))
