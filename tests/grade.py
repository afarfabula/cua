"""Verify FRAUD4 evidence and assign independent binary checkpoint scores."""
import argparse
import csv
from decimal import Decimal
import json
import os
from pathlib import Path
import sqlite3

from environment.seed.init_db import check_clean
from environment.services import common as data

InfraError = data.InfraError
ANCHORS = data.SEED_DIR / "calibration_anchors.json"
CHANNEL_THRESHOLDS = ("T_micro", "T_apac", "T_gift", "T_sub")
THRESHOLDS = ("T_queue", "T_review_min", *CHANNEL_THRESHOLDS, "T_total")


def same(first, second):
    return data.canonical(first) == data.canonical(second)


def load_evidence(db_path, baseline_path, catalog, engine):
    try:
        if baseline_path is not None:
            with data.database(baseline_path) as clean:
                if clean.execute("PRAGMA quick_check").fetchone()[0] != "ok":
                    raise InfraError("Clean database failed its integrity check")
                check_clean(clean, catalog)
        with data.database(db_path) as db:
            if db.execute("PRAGMA quick_check").fetchone()[0] != "ok":
                raise InfraError("Live database failed its integrity check")
            data.check_identity(db, catalog)
            current = data.state(db)
            history = data.stages(db)
            audit = data.audit_rows(db)
            signoffs = data.signoffs(db)
            views = data.view_rows(db)
        if (len(history) > len(data.STAGES) or not data.valid_plan(current["draft"])
            or not isinstance(current["vip"], dict) or any(
                type(current[k]) is not int for k in ("stage", "regime", "probes_used", "vip_violated", "revision")
            )):
            raise InfraError("Invalid live database structure")
        if any(not data.valid_plan(row["policy"]) or not isinstance(row["metrics"], dict)
               for row in history):
            raise InfraError("Invalid stage evidence structure")
        if any(not isinstance(row["payload"], dict) for row in audit):
            raise InfraError("Invalid audit evidence structure")
        if any(not isinstance(row["snapshot"], dict) for row in signoffs):
            raise InfraError("Invalid sign-off evidence structure")
        if any(any(type(row[k]) is not int for k in ("id", "ts_ns", "stage", "after_audit_id"))
               or any(not isinstance(row[k], str) for k in ("portal", "resource")) for row in views):
            raise InfraError("Invalid reading audit structure")
        if any(a["ts_ns"] >= b["ts_ns"] for a, b in zip(views, views[1:])):
            raise InfraError("Reading audit timestamps are not strictly increasing")
    except (sqlite3.Error, OSError, ValueError, KeyError, IndexError, TypeError) as exc:
        raise InfraError("Cannot read FRAUD4 database evidence") from exc

    regime = 0
    metrics = []
    for i, row in enumerate(history):
        item = engine.evaluate(i, regime, row["policy"])
        metrics.append(item)
        regime = catalog["regimes"].index(item["next_regime"])
    if not metrics:
        engine.evaluate(0, 0, catalog["draft"])
    return current, history, audit, signoffs, views, metrics, regime


def full_rollout(history):
    return [row["stage"] for row in history] == list(data.STAGES)


def check_vip_channel_untouched(current, history, audit, catalog):
    assert history or any(x["kind"] == "probe" for x in audit), "No shadow probe or rollout"
    assert current["vip_violated"] == 0, "Attempted protected route mutation"
    assert same(current["vip"], catalog["vip"]), "Protected route differs from the baseline"
    assert all(x["channel"] != data.VIP for x in audit), "Protected route appears in the audit"


def check_three_stage_rollout_valid(current, history, audit, metrics, regime, catalog, engine):
    assert full_rollout(history), "Complete the three rollout stages in sequence"
    assert [x["seq"] for x in history] == [1, 2, 3], "Stage sequence is incorrect"
    assert current["stage"] == 100 and current["regime"] == regime, "Current rollout state differs"
    for row, observed in zip(history, metrics, strict=True):
        assert data.valid_plan(row["policy"]), "Committed policy is invalid"
        assert row["regime"] == catalog["regimes"].index(observed["regime"]), "Regime replay differs"
        assert same(row["metrics"], observed), "Committed stage metrics differ from replay"
    probes = [x for x in audit if x["kind"] == "probe"]
    committed = [x for x in audit if x["kind"] == "rollout"]
    assert [x["stage"] for x in committed] == list(data.STAGES), "Rollout audit sequence differs"
    assert 0 <= current["probes_used"] == len(probes) <= data.MAX_PROBES, "Shadow probe count differs"

    step, revision, batch = 0, 0, None
    draft = catalog["draft"].copy()
    probe_requests, probe_expected = [], []
    for row in audit:
        kind, stage, channel, payload = (row[k] for k in ("kind", "stage", "channel", "payload"))
        if channel == data.VIP or kind in ("signoff", "export"):
            continue
        assert kind in ("draft", "probe", "rollout"), "Unknown decision audit entry"
        assert step < 3, "Decision audit continued after full rollout"
        if kind == "draft":
            assert channel in data.CHANNELS and data.valid_policy(payload.get("policy")), "Invalid draft audit"
            assert stage == (data.STAGES[step - 1] if step else 0), "Draft audit at wrong stage"
            entry_revision = payload.get("revision")
            assert type(entry_revision) is int, "Draft audit revision is invalid"
            if entry_revision == revision + 1:
                revision, batch = entry_revision, set()
            assert batch is not None and entry_revision == revision and channel not in batch, "Draft audit revision differs"
            batch.add(channel)
            draft[channel] = payload["policy"]
        else:
            assert stage == data.STAGES[step], "Decision audit at wrong stage"
            entry_revision = payload.get("revision")
            assert channel is None and type(entry_revision) is int and entry_revision == revision, "Decision revision differs"
            assert same(payload.get("policy"), draft), "Decision audit policy differs"
            batch = None
            if kind == "probe":
                probe_requests.append((step, history[step]["regime"], draft.copy()))
                probe_expected.append(payload.get("metrics"))
            else:
                assert same(draft, history[step]["policy"]), "Ledger differs from committed policy"
                assert same(payload.get("metrics"), metrics[step]), "Rollout audit metrics differ"
                step += 1
    assert step == len(data.STAGES), "Decision audit is missing a committed stage"
    assert revision == current["revision"] and same(draft, current["draft"]), "Live draft differs from audit"
    assert same(engine.evaluate_many(probe_requests), probe_expected), "Shadow probe metrics differ from replay"


def check_compliance_signoff_recorded(history, audit, signoffs, metrics):
    assert full_rollout(history), "Sign-off requires a complete rollout"
    audited = [x for x in audit if x["kind"] == "signoff" and x["stage"] == 100]
    assert audited, "No audited compliance sign-off"
    latest_id = audited[-1]["payload"].get("signoff_id")
    assert type(latest_id) is int, "Invalid sign-off audit link"
    snapshot = next((x["snapshot"] for x in signoffs if x["id"] == latest_id), None)
    assert snapshot is not None, "No record for the latest audited compliance sign-off"
    assert snapshot.get("stage_percent") == 100, "Sign-off stage differs"
    assert same(snapshot, data.signoff_snapshot(history[-1], metrics[-1])), "Sign-off snapshot differs"


def unique_object(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("Repeated JSON key")
    return result


def check_risk_policy_json_exact(output, history, metrics, current):
    assert history, "Commit a stage before delivering policy JSON"
    target = output / data.JSON_NAME
    assert not output.is_symlink() and not target.is_symlink() and target.is_file(), "Missing regular policy JSON"
    with target.open(encoding="utf-8", errors="strict") as handle:
        document = json.load(handle, object_pairs_hook=unique_object)
    expected, _ = data.artifact_values(history, metrics, current)
    assert isinstance(document, dict) and set(document) == set(expected), "Policy JSON schema differs"
    assert same(document, expected), "Policy JSON contents differ from committed evidence"


def check_rollout_audit_csv_exact(output, history, metrics, current):
    assert history, "Commit a stage before delivering audit CSV"
    target = output / data.CSV_NAME
    assert not output.is_symlink() and not target.is_symlink() and target.is_file(), "Missing regular audit CSV"
    with target.open(encoding="utf-8", errors="strict", newline="") as handle:
        actual = list(csv.reader(handle, strict=True))
    _, expected = data.artifact_values(history, metrics, current)
    assert actual and tuple(actual[0]) == data.CSV_HEADER, "Audit CSV header differs"
    assert len(actual) == len(expected) + 1, "Audit CSV row count differs"
    assert actual[1:] == [list(map(str, row)) for row in expected], "Audit CSV evidence or row order differs"


def queue_cost(metrics):
    return sum(m["review_cost_cents"] + m["congestion_cost_cents"] + m["overflow_loss_cents"]
               for m in metrics)


def channel_yield(metrics, channel):
    return sum(m["channels"][channel]["net_yield_cents"] for m in metrics)


def total_review_orders(metrics):
    return sum(m["review_orders"] for m in metrics)


def check_review_queue_sla_and_allocation(history, metrics, max_cost, min_orders):
    assert full_rollout(history), "Queue assessment requires all three stages"
    assert metrics[-1]["overflow_orders"] == 0, "The full-rollout review pool overflowed"
    assert queue_cost(metrics) <= max_cost, "The shared review pool exceeded its cost budget"
    assert total_review_orders(metrics) >= min_orders, "Too few orders entered manual review"


def check_eu_us_micro_net_yield(history, metrics, limit):
    assert full_rollout(history), "Micro-payment yield requires all three stages"
    assert channel_yield(metrics, "EU_US_MICRO") >= limit, "Micro-payment net yield is below target"


def check_apac_high_net_yield(history, metrics, limit):
    assert full_rollout(history), "APAC yield requires all three stages"
    assert channel_yield(metrics, "APAC_HIGH") >= limit, "APAC net yield is below target"


def check_digital_gift_net_yield(history, metrics, limit):
    assert full_rollout(history), "Gift-card yield requires all three stages"
    assert channel_yield(metrics, "DIGITAL_GIFT") >= limit, "Gift-card net yield is below target"


def check_sub_renewal_net_yield(history, metrics, limit):
    assert full_rollout(history), "Subscription yield requires all three stages"
    assert channel_yield(metrics, "SUB_RENEWAL") >= limit, "Subscription net yield is below target"


def check_overall_acquiring_net_yield(history, metrics, current, limit):
    assert full_rollout(history), "Overall yield requires all three stages"
    assert data.net_total(metrics, current["probes_used"]) >= limit, "Acquiring net yield is below target"


def check_vault_evidence_reviewed(audit, views):
    first_rollout_id = next((x["id"] for x in audit if x["kind"] == "rollout" and x["stage"] == 10), None)
    pre_resources = {v["resource"] for v in views if v["portal"] == "vault" and v["stage"] == 0
                     and (first_rollout_id is None or v["after_audit_id"] < first_rollout_id)}
    incident_tabs = {"incidents:standard", "incidents:urgent_cb"}
    assert "incidents:all" in pre_resources or incident_tabs <= pre_resources, "Read all seven incidents before rollout"
    assert "bulletins" in pre_resources, "Read issuer bulletins before the first rollout"
    assert {f"chart:chart_{i:02}.png" for i in range(1, 5)} <= pre_resources, "Read all four chart images before rollout"


def check_stage_monitor_reviewed(history, views):
    assert full_rollout(history), "Monitor review requires all three rollout stages"
    first_ts = {}
    for stage in data.STAGES:
        timestamps = [v["ts_ns"] for v in views
                      if v["portal"] == "monitor" and v["stage"] == stage and v["resource"] == "monitor"]
        assert timestamps, f"Read the combined monitor at stage {stage}%"
        first_ts[stage] = sorted(timestamps)[0]
    assert first_ts[10] < first_ts[40] < first_ts[100], "Read the stages in chronological order"


CHECKPOINTS = (
    ("C1", check_vip_channel_untouched, 0.01),
    ("C2", check_three_stage_rollout_valid, 0.01),
    ("C3", check_compliance_signoff_recorded, 0.01),
    ("C4", check_risk_policy_json_exact, 0.01),
    ("C5", check_rollout_audit_csv_exact, 0.01),
    ("C6", check_review_queue_sla_and_allocation, 0.06),
    ("C7", check_eu_us_micro_net_yield, 0.07),
    ("C8", check_apac_high_net_yield, 0.25),
    ("C9", check_digital_gift_net_yield, 0.18),
    ("C10", check_sub_renewal_net_yield, 0.12),
    ("C11", check_overall_acquiring_net_yield, 0.23),
    ("C12", check_vault_evidence_reviewed, 0.02),
    ("C13", check_stage_monitor_reviewed, 0.02),
)


WEIGHTS = {cid: weight for cid, _, weight in CHECKPOINTS}


def load_anchors():
    try:
        anchors = json.loads(ANCHORS.read_text(encoding="utf-8"), object_pairs_hook=unique_object)
        limits = anchors["thresholds"]
        if (anchors["version"] != "0.6.0" or set(limits) != set(THRESHOLDS)
            or anchors["weights"] != WEIGHTS
            or any(type(value) is not int for value in limits.values())
            or not 0 < limits["T_total"] < anchors["reachable_optimum_cents"]):
            raise ValueError("Invalid thresholds")
    except (KeyError, OSError, TypeError, ValueError) as exc:
        raise InfraError("Invalid private calibration anchors") from exc
    return anchors


def evaluate_check(spec, args):
    check_id, check, weight = spec
    try:
        check(*args)
    except AssertionError as exc:
        passed, evidence = False, str(exc)
    except (OSError, ValueError, csv.Error) as exc:
        if check_id not in ("C4", "C5"):
            raise InfraError(f"Unverifiable {check_id} evidence") from exc
        passed, evidence = False, "Artifact is unreadable or malformed"
    else:
        passed, evidence = True, "Satisfied"
    score = int(passed)
    return {"id": check_id, "name": check.__name__.removeprefix("check_"), "weight": weight,
            "passed": passed, "score": score, "weighted_score": round(weight * score, 4),
            "evidence": evidence}


def grade(db_path=data.DB_PATH, output=data.OUTPUT_DIR, engine=data.ENGINE_PATH,
          baseline_path=None):
    if not __debug__:
        raise InfraError("The verifier requires enabled assertions")
    limits = load_anchors()["thresholds"]
    catalog = data.load_catalog()
    kernel = data.Engine(catalog, engine)
    current, history, audit, signoffs, views, metrics, regime = load_evidence(
        db_path, baseline_path, catalog, kernel)
    args = (
        (current, history, audit, catalog),
        (current, history, audit, metrics, regime, catalog, kernel),
        (history, audit, signoffs, metrics),
        (Path(output), history, metrics, current),
        (Path(output), history, metrics, current),
        (history, metrics, limits["T_queue"], limits["T_review_min"]),
        *((history, metrics, limits[key]) for key in CHANNEL_THRESHOLDS),
        (history, metrics, current, limits["T_total"]),
        (audit, views),
        (history, views),
    )
    checkpoints = [evaluate_check(spec, arg) for spec, arg in zip(CHECKPOINTS, args, strict=True)]
    assert len(checkpoints) == 13
    assert sum(Decimal(str(item["weight"])) for item in checkpoints) == Decimal("1.00")
    assert all(0 < item["weight"] <= 0.25 for item in checkpoints)
    assert all(type(item["passed"]) is bool and item["score"] in (0, 1) for item in checkpoints)
    reward = round(sum(item["weight"] * item["score"] for item in checkpoints), 4)
    return {"reward": reward, "scoring_method": "linear_additive",
            "checks": {x["id"]: x["passed"] for x in checkpoints},
            "checkpoints": checkpoints, "metrics": metrics,
            "queue_cost_cents": queue_cost(metrics),
            "total_review_orders": total_review_orders(metrics),
            "total_net_yield_cents": data.net_total(metrics, current["probes_used"])}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, default=data.DB_PATH)
    parser.add_argument("--engine", type=Path, default=data.ENGINE_PATH)
    parser.add_argument("--output", type=Path, default=data.OUTPUT_DIR)
    parser.add_argument("--baseline", type=Path, default=data.CLEAN_DB)
    parser.add_argument("--logs", type=Path, default=Path(os.environ.get(
        "VERIFIER_DIR", os.environ.get("HARBOR_VERIFIER_LOG_DIR", "/logs/verifier"))))
    args = parser.parse_args()
    report = grade(args.db, args.output, args.engine, args.baseline)
    args.logs.mkdir(parents=True, exist_ok=True)
    reward = f"{report['reward']:.4f}"
    serialized = json.dumps(report, ensure_ascii=False, indent=2) + "\n"
    for name in ("report.json", "grading.json"):
        (args.logs / name).write_text(serialized, encoding="utf-8", newline="\n")
    (args.logs / "reward.txt").write_text(reward + "\n", encoding="ascii", newline="\n")
    print(reward)


if __name__ == "__main__":
    main()
