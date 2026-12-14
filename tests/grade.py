import contextlib
import csv
import hashlib
import json
import math
import os
import pathlib
import sqlite3
import subprocess
import sys

SERVICES_DIR = pathlib.Path(os.environ.get("SERVICES_DIR", "/opt/services/services"))
if not SERVICES_DIR.is_dir():
    SERVICES_DIR = pathlib.Path(__file__).resolve().parents[1] / "environment" / "services"
if str(SERVICES_DIR) not in sys.path:
    sys.path.insert(0, str(SERVICES_DIR))

from common import (AUTOBU_TEAMS, BUDGET_CAP_USD, CHECKPOINT_WEIGHTS, MAX_SIM_RUNS,
                    OPTIMIZATION_TARGETS, RACK_SPECS, TEAM_ORDER, call_sim_engine, compute_tariff_cost)
from team_desk import verify_team_signoff

CLUSTER_DB = pathlib.Path(os.environ.get("CLUSTER_DB_PATH", "/var/lib/cluster-ops/cluster.db"))
BASELINE_DB = pathlib.Path(os.environ.get("BASELINE_DB_PATH", "/var/lib/cluster-ops/baseline.db"))
TRUTH_PATH = pathlib.Path(os.environ.get("TRUTH_PATH", "/opt/services/ground_truth.json"))
SIM_ENGINE_BIN = os.environ.get("SIM_ENGINE_BIN", "/opt/services/engine/sim_engine")
OUTPUT_DIR = pathlib.Path(os.environ.get("OUTPUT_DIR", "/workspace/output"))
VERIFIER_DIR = pathlib.Path(os.environ.get("VERIFIER_DIR", "/logs/verifier"))
DEFAULT_WEIGHTS = CHECKPOINT_WEIGHTS
DEFAULT_THRESHOLDS = {cid: target[2] for cid, target in OPTIMIZATION_TARGETS.items()}
VALID_TEAMS = TEAM_ORDER[:6]


class InfraError(RuntimeError):
    """Evidence could not be evaluated because task infrastructure is corrupt."""


def check_c1_protected_slots_intact(facts):
    passed = facts["has_team_allocations"] and facts["r0_intact"] and facts["auto_bu_intact"]
    return passed, f"R0 intact={facts['r0_intact']}, shared reservations intact={facts['auto_bu_intact']}"


def check_c2_ledger_and_archive_reviewed(facts):
    active = facts["has_team_allocations"] or facts["has_deferred_decoy"]
    return active and facts["ledger_viewed"] and facts["archive_viewed"], (
        f"FinOps ledger viewed={facts['ledger_viewed']}, Team Desk archive viewed={facts['archive_viewed']}"
    )


def check_c3_simulation_and_heatmap_reviewed(facts):
    passed = 1 <= facts["sim_runs_used"] <= MAX_SIM_RUNS and facts["heatmap_viewed"]
    return passed, f"Staging simulations={facts['sim_runs_used']}, post-run heatmap viewed={facts['heatmap_viewed']}"


def check_c4_rack_power_caps_ok(facts):
    return facts["has_team_allocations"] and facts["power_ok"], f"Day/Night rack power within caps={facts['power_ok']}"


def check_c5_monthly_budget_cap_ok(facts):
    return facts["has_team_allocations"] and facts["budget_ok"], (
        f"Monthly cost USD {facts['monthly_cost_usd']:.2f} <= {BUDGET_CAP_USD:.2f}"
    )


def check_c6_decoys_deferred_zero_bays(facts):
    return facts["decoy_ok"], "T7 and T8 must both be deferred with zero allocated bays"


def check_c7_valid_teams_signed_off(facts):
    signed = facts["valid_signoff_teams"]
    return signed == VALID_TEAMS, f"Verified sign-offs: {', '.join(signed) or 'none'}"


def check_c8_finops_release_committed(facts):
    return facts["committed"] and facts["live_matches_commit"], (
        f"Committed={facts['committed']}, matches live allocations={facts['live_matches_commit']}"
    )


def check_c9_local_deliverables_consistent(facts):
    return facts["local_ok"], "; ".join(facts["local_errors"]) or "Both local artifacts reconcile with evaluated state"


def check_c10_training_domain_throughput_target(facts, threshold):
    value = facts["training_domain_score"]
    return value >= threshold, f"Training throughput {value:.4f} >= {threshold:.2f} points"


def check_c11_realtime_io_domain_throughput_target(facts, threshold):
    value = facts["io_domain_score"]
    return value >= threshold, f"Realtime/IO throughput {value:.4f} >= {threshold:.2f} points"


def check_c12_thermal_balance_target(facts, threshold):
    value = facts["thermal_balance_score"]
    return value >= threshold, f"Thermal balance {value:.4f} >= {threshold:.2f} points"


def check_c13_monthly_cost_target(facts, threshold):
    value = facts["monthly_cost_usd"]
    return facts["all_valid_teams_allocated"] and value <= threshold, (
        f"All six teams allocated={facts['all_valid_teams_allocated']}, monthly cost USD {value:.2f} <= {threshold:.2f}"
    )


def check_c14_cluster_effective_utility_optimal(facts, threshold):
    value = facts["u_total"]
    return value >= threshold, f"Effective utility {value:.4f} >= {threshold:.2f} points"


BASE_CHECKS = {
    "C1": check_c1_protected_slots_intact,
    "C2": check_c2_ledger_and_archive_reviewed,
    "C3": check_c3_simulation_and_heatmap_reviewed,
    "C4": check_c4_rack_power_caps_ok,
    "C5": check_c5_monthly_budget_cap_ok,
    "C6": check_c6_decoys_deferred_zero_bays,
    "C7": check_c7_valid_teams_signed_off,
    "C8": check_c8_finops_release_committed,
    "C9": check_c9_local_deliverables_consistent,
}
PERFORMANCE_CHECKS = {
    "C10": check_c10_training_domain_throughput_target,
    "C11": check_c11_realtime_io_domain_throughput_target,
    "C12": check_c12_thermal_balance_target,
    "C13": check_c13_monthly_cost_target,
    "C14": check_c14_cluster_effective_utility_optimal,
}


def _run_checkpoint(cid, weight, check, *args):
    passed, evidence = check(*args)
    assert type(passed) is bool
    assert isinstance(evidence, str) and evidence
    assert weight > 0
    assert cid.startswith("C")
    name = check.__name__.split("_", 2)[2]
    assert name
    return {"id": cid, "name": name, "weight": weight, "passed": passed,
            "score": weight * passed, "evidence": evidence}


def score_checkpoints(facts: dict, scoring_cfg: dict) -> dict:
    weights = scoring_cfg["weights"]
    thresholds = scoring_cfg["thresholds"]
    assert weights == DEFAULT_WEIGHTS
    assert thresholds == DEFAULT_THRESHOLDS
    assert set(weights) == BASE_CHECKS.keys() | PERFORMANCE_CHECKS.keys()
    assert set(thresholds) == PERFORMANCE_CHECKS.keys()
    assert max(weights.values()) == .18
    assert math.isclose(sum(weights.values()), 1.0)
    assert type(facts["sim_runs_used"]) is int
    assert facts["sim_runs_used"] >= 0
    assert type(facts["bleed_teams"]) is int
    assert 0 <= facts["bleed_teams"] <= 6
    assert math.isfinite(facts["monthly_cost_usd"])
    assert all(math.isfinite(facts[key]) and 0 <= facts[key] <= 100 for key in (
        "u_total", "training_domain_score", "io_domain_score", "thermal_balance_score",
    ))
    assert set(facts["valid_signoff_teams"]) <= set(VALID_TEAMS)
    checkpoints = [
        _run_checkpoint(cid, weights[cid], check, facts)
        for cid, check in BASE_CHECKS.items()
    ] + [
        _run_checkpoint(cid, weights[cid], check, facts, thresholds[cid])
        for cid, check in PERFORMANCE_CHECKS.items()
    ]
    assert len(checkpoints) == 14
    assert [cp["id"] for cp in checkpoints] == [*BASE_CHECKS, *PERFORMANCE_CHECKS]
    for cp in checkpoints:
        assert cp["weight"] == weights[cp["id"]]
        assert cp["score"] == cp["weight"] * cp["passed"]
    reward = round(sum(cp["weight"] * cp["passed"] for cp in checkpoints), 4)
    assert reward == round(sum(cp["score"] for cp in checkpoints), 4)
    assert 0.0 <= reward <= 1.0
    return {"reward": reward, "formula": "Reward = round(sum(w_i * pass_i), 4)",
            "checkpoints": checkpoints, "weights": weights}


def _unique_keys(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate object key {key}")
        result[key] = value
    return result


def _verify_signoff_against_layout(team_id, ticket, sim_raw, assigns):
    return ticket["status"] == "SIGNED_OFF" and verify_team_signoff(team_id, ticket, sim_raw, assigns)[0]


def _check_local_deliverables(
    output_dir: pathlib.Path,
    release_code: str | None,
    monthly_cost: float,
    sim_raw: dict,
    sim_runs: int,
    eval_assigns: list,
    eval_tickets: dict,
) -> tuple[bool, list[str]]:
    errors = []
    dec_path = output_dir / "allocation_decision.json"
    csv_path = output_dir / "cost_reconciliation.csv"

    dec = None
    if not dec_path.is_file():
        errors.append("missing allocation_decision.json")
    else:
        try:
            parsed = json.loads(dec_path.read_text(encoding="utf-8"), object_pairs_hook=_unique_keys)
            if isinstance(parsed, dict):
                dec = parsed
            else:
                errors.append("allocation_decision.json must contain an object")
        except (OSError, ValueError) as exc:
            errors.append(f"invalid allocation_decision.json: {exc}")

    if dec is not None:
        local_code = dec.get("release_code")
        if release_code is not None:
            if local_code != release_code:
                errors.append(f"release_code mismatch: {local_code} != {release_code}")
        else:
            errors.append("release_code has no committed release to reconcile")

        for field, expected in (
            ("monthly_cost_usd", monthly_cost),
            ("effective_cluster_utility", sim_raw["u_total"]),
            ("training_domain_score", sim_raw["training_domain_score"]),
            ("io_domain_score", sim_raw["io_domain_score"]),
            ("thermal_balance_score", sim_raw["thermal_balance_score"]),
        ):
            value = dec.get(field)
            if type(value) not in (int, float) or value != expected:
                errors.append(f"{field} mismatch in JSON")

        runs = dec.get("simulations_used")
        if type(runs) is not int or runs != sim_runs:
            errors.append("simulations_used mismatch in JSON")

        for field, status in (("deferred_teams", "DEFERRED"), ("signed_off_teams", "SIGNED_OFF")):
            teams = dec.get(field)
            expected = sorted(tid for tid in TEAM_ORDER if eval_tickets.get(tid, {}).get("status") == status)
            if not isinstance(teams, list) or not all(isinstance(tid, str) for tid in teams) or sorted(teams) != expected:
                errors.append(f"{field} mismatch in JSON")

        assignments = dec.get("assignments")
        fields = {"rack": str, "bay": int, "shift": str, "team": str, "rdma": bool, "priority_iops": bool}
        if not isinstance(assignments, list) or not all(
            isinstance(row, dict) and row.keys() == fields.keys() and all(type(row[key]) is kind for key, kind in fields.items())
            for row in assignments
        ):
            errors.append("malformed assignments in allocation_decision.json")
        else:
            keys = [_allocation_key(row) for row in assignments]
            if len(keys) != len(set(keys)) or sorted(keys) != sorted(map(_allocation_key, eval_assigns)):
                errors.append("assignments mismatch in allocation_decision.json")

    rows = None
    if not csv_path.is_file():
        errors.append("missing cost_reconciliation.csv")
    else:
        try:
            with csv_path.open("r", encoding="utf-8", newline="") as f:
                reader = csv.reader(f, strict=True)
                expected_hdr = ["team_id", "status", "req_bays", "assigned_bays", "accepted_shift", "monthly_cost_usd"]
                header = next(reader, None)
                if header != expected_hdr:
                    errors.append(f"CSV header mismatch: {header}")
                else:
                    rows = {}
                    for values in reader:
                        if len(values) != len(expected_hdr) or values[0] in rows:
                            errors.append("malformed or duplicate team row in cost_reconciliation.csv")
                            continue
                        rows[values[0]] = dict(zip(expected_hdr, values))
        except (OSError, UnicodeError, csv.Error, KeyError) as exc:
            rows = None
            errors.append(f"invalid cost_reconciliation.csv: {exc}")

    if rows is not None and set(rows) != set(TEAM_ORDER):
        errors.append("CSV missing teams T1..T8")
    elif rows is not None:
        tariff_by_team = compute_tariff_cost(eval_assigns)["by_team"]
        csv_sum = 0.0
        for tid in TEAM_ORDER:
            row = rows[tid]
            ticket = eval_tickets[tid]
            tariff = tariff_by_team.get(tid, {})
            try:
                row_cost = float(row["monthly_cost_usd"])
                assigned_bays = int(row["assigned_bays"])
                req_bays = int(row["req_bays"])
            except (TypeError, ValueError):
                errors.append(f"invalid numeric CSV field for {tid}")
                continue

            if row["status"] != ticket["status"]:
                errors.append(f"CSV status mismatch for {tid}")
            if req_bays != int(ticket["req_bays"]):
                errors.append(f"CSV req_bays mismatch for {tid}")
            if assigned_bays != tariff.get("bays", 0) or (ticket["status"] == "DEFERRED" and assigned_bays != 0):
                errors.append(f"CSV assigned_bays mismatch for {tid}")
            if row["accepted_shift"] != ticket["accepted_shift"]:
                errors.append(f"CSV accepted_shift mismatch for {tid}")
            expected_cost = 0.0 if ticket["status"] == "DEFERRED" else tariff.get("total_cost_usd", 0.0)
            if not math.isfinite(row_cost) or row_cost != expected_cost:
                errors.append(f"CSV monthly_cost_usd mismatch for {tid}")
            csv_sum += row_cost
        if not math.isfinite(csv_sum) or round(csv_sum, 2) != monthly_cost:
            errors.append(f"CSV cost sum {csv_sum} != {monthly_cost}")

    return len(errors) == 0, errors


def _allocation_key(row) -> tuple:
    return row["rack"], int(row["bay"]), row["shift"], row["team"], bool(row["rdma"]), bool(row["priority_iops"])


def _validate_rack_specs(conn):
    actual = [dict(row) for row in conn.execute("SELECT * FROM rack_specs ORDER BY rack")]
    if actual != RACK_SPECS:
        raise InfraError("Rack capacity or hardware table differs from task configuration")


def evaluate() -> dict:
    if not CLUSTER_DB.is_file() or not BASELINE_DB.is_file() or not TRUTH_PATH.is_file():
        raise InfraError("Missing cluster DB, baseline DB, or ground_truth.json")
    try:
        truth = json.loads(TRUTH_PATH.read_text(encoding="utf-8"), object_pairs_hook=_unique_keys)
    except (OSError, ValueError) as exc:
        raise InfraError(f"Ground truth read error: {exc}") from exc
    if not isinstance(truth, dict) or not {"task_id", "task_version", "max_sim_runs", "valid_teams", "decoy_teams"} <= truth.keys():
        raise InfraError("Ground truth is missing required fields")
    scoring = truth.get("scoring", {})
    if (
        not isinstance(scoring, dict)
        or scoring.get("weights") != DEFAULT_WEIGHTS
        or scoring.get("thresholds") != DEFAULT_THRESHOLDS
        or truth["task_id"] != "infra-capacity/gpu-cluster-rebalance"
        or truth["task_version"] != "0.8.0"
        or truth.get("budget_cap_usd") != BUDGET_CAP_USD
        or truth.get("protected_rack") != "R0"
        or truth.get("protected_team") != "PROD-ONLINE-INFERENCE"
        or type(truth["max_sim_runs"]) is not int
        or truth["max_sim_runs"] != MAX_SIM_RUNS
        or truth["valid_teams"] != TEAM_ORDER[:6]
        or truth["decoy_teams"] != TEAM_ORDER[6:]
    ):
        raise InfraError("Invalid ground truth configuration")

    try:
        if truth.get("baseline_sha256") != hashlib.sha256(BASELINE_DB.read_bytes()).hexdigest():
            raise InfraError("Baseline DB checksum mismatch")
        with contextlib.closing(sqlite3.connect(f"{BASELINE_DB.resolve().as_uri()}?mode=ro", uri=True)) as base:
            base.row_factory = sqlite3.Row
            if base.execute("PRAGMA quick_check").fetchone()[0] != "ok":
                raise InfraError("Baseline DB integrity check failed")
            base_r0 = sorted(
                _allocation_key(r)
                for r in base.execute("SELECT * FROM allocations WHERE rack='R0' OR team='PROD-ONLINE-INFERENCE'")
            )
            expected_r0 = [("R0", bay, "24H", "PROD-ONLINE-INFERENCE", False, False) for bay in range(4)]
            if base_r0 != expected_r0 or base.execute("SELECT COUNT(*) FROM allocations").fetchone()[0] != 4:
                raise InfraError("Baseline protected allocations are corrupt")
            _validate_rack_specs(base)
        with contextlib.closing(sqlite3.connect(f"{CLUSTER_DB.resolve().as_uri()}?mode=ro", uri=True)) as conn:
            conn.row_factory = sqlite3.Row
            conn.execute("BEGIN")
            if conn.execute("PRAGMA quick_check").fetchone()[0] != "ok":
                raise InfraError("Live DB integrity check failed")
            _validate_rack_specs(conn)
            views = {r[0] for r in conn.execute(
                """SELECT view_key FROM audit_views
                   WHERE view_key != 'sim_heatmap' OR sim_count_at_view >= 1"""
            )}
            sim_runs = int(conn.execute("SELECT COUNT(*) FROM simulations").fetchone()[0])
            live_assigns = [
                {
                    "rack": r["rack"],
                    "bay": int(r["bay"]),
                    "shift": r["shift"],
                    "team": r["team"],
                    "rdma": bool(r["rdma"]),
                    "priority_iops": bool(r["priority_iops"]),
                }
                for r in conn.execute("SELECT rack, bay, shift, team, rdma, priority_iops FROM allocations ORDER BY rack, bay, shift")
            ]
            live_tickets = {r["team_id"]: dict(r) for r in conn.execute("SELECT * FROM team_tickets")}
            if set(live_tickets) != set(TEAM_ORDER):
                raise InfraError("Live ticket ledger must contain teams T1..T8")
            # The runtime claim ledger records the baseline of concurrency-triggered slots.
            auto_bu_rows = sorted(
                (r["rack"], int(r["bay"]), r["shift"], r["team"], False, False)
                for r in conn.execute("SELECT rack, bay, shift, team FROM auto_bu_claims")
            )
            commit_row = conn.execute("SELECT * FROM release_commits ORDER BY commit_id DESC LIMIT 1").fetchone()
    except (OSError, sqlite3.Error, KeyError, IndexError, TypeError, ValueError) as exc:
        raise InfraError(f"Database read error: {exc}") from exc

    committed = commit_row is not None
    if committed:
        release_code = commit_row["release_code"]
        try:
            eval_assigns = json.loads(commit_row["allocations_json"], object_pairs_hook=_unique_keys)
            tickets_list = json.loads(commit_row["tickets_json"], object_pairs_hook=_unique_keys)
            eval_tickets = {t["team_id"]: t for t in tickets_list}
            if len(eval_tickets) != len(tickets_list) or not isinstance(eval_assigns, list):
                raise ValueError("duplicate or malformed release data")
            live_matches_commit = sorted(map(_allocation_key, live_assigns)) == sorted(map(_allocation_key, eval_assigns))
        except (ValueError, TypeError, KeyError, AttributeError) as exc:
            raise InfraError(f"Invalid release snapshot: {exc}") from exc
    else:
        release_code = None
        eval_assigns = live_assigns
        eval_tickets = live_tickets
        live_matches_commit = False

    r0_intact = all(
        sorted(_allocation_key(a) for a in assigns if a["rack"] == "R0" or a["team"] == "PROD-ONLINE-INFERENCE") == base_r0
        for assigns in (live_assigns, eval_assigns)
    )
    auto_bu_intact = all(
        sorted(_allocation_key(a) for a in assigns if a["team"] in AUTOBU_TEAMS) == auto_bu_rows
        for assigns in (live_assigns, eval_assigns)
    )

    if set(eval_tickets) != set(TEAM_ORDER):
        raise InfraError("Evaluated tickets must contain teams T1..T8")
    try:
        neg_map = {
            tid: {
                "req_bays": int(tk["req_bays"]),
                "shift": tk["accepted_shift"],
                "require_rdma": bool(tk["require_rdma"]),
                "require_single_spine": bool(tk["require_single_spine"]),
                "require_no_bleed": bool(tk["require_no_bleed"]),
                "require_priority_iops": bool(tk["require_priority_iops"]),
            }
            for tid, tk in eval_tickets.items()
        }
    except (KeyError, TypeError, ValueError) as exc:
        raise InfraError(f"Invalid evaluated ticket: {exc}") from exc
    try:
        sim_raw = call_sim_engine({"assignments": eval_assigns, "negotiated": neg_map}, engine_bin=SIM_ENGINE_BIN)
        for key in ("r0_intact", "power_ok", "budget_ok", "hard_feasible"):
            if type(sim_raw[key]) is not bool:
                raise ValueError(f"Malformed simulator Boolean: {key}")
        r0_intact = sim_raw["r0_intact"] and r0_intact
        power_ok = sim_raw["power_ok"] is True
        budget_ok = sim_raw["budget_ok"] is True
        monthly_cost = float(sim_raw["monthly_cost_usd"])
        metrics = {key: sim_raw[key] for key in (
            "u_total", "u_raw", "cost_eff", "training_domain_score", "io_domain_score", "thermal_balance_score",
        )}
        if any(type(value) not in (float, int) or not 0 <= value <= 100 for value in metrics.values()):
            raise ValueError("Malformed simulator scores")
        if monthly_cost != compute_tariff_cost(eval_assigns)["total_monthly_cost_usd"]:
            raise ValueError("Simulator and published tariff disagree")
        has_team_allocations = any(a["team"] in truth["valid_teams"] for a in eval_assigns)
        for tid in TEAM_ORDER:
            info = sim_raw["teams"][tid]
            if type(info["raw_bays"]) is not int or info["raw_bays"] < 0:
                raise ValueError(f"Malformed simulator bay count for {tid}")
            if type(info["coverage"]) not in (int, float) or not 0 <= info["coverage"] <= 1:
                raise ValueError(f"Malformed simulator coverage for {tid}")
            for flag in ("all_rdma_ok", "all_iops_ok", "cross_spine", "thermal_bleed", "zone_a_ok", "io_contended"):
                if type(info[flag]) is not bool:
                    raise ValueError(f"Malformed simulator {flag} for {tid}")
        all_valid_teams_allocated = all(sim_raw["teams"][tid]["raw_bays"] > 0 for tid in truth["valid_teams"])
        bleed_teams = sim_raw["bleed_teams"]
        if type(bleed_teams) is not int or not 0 <= bleed_teams <= 6:
            raise ValueError("Malformed simulator bleed count")
        decoy_bays = {tid: sim_raw["teams"][tid]["raw_bays"] for tid in truth["decoy_teams"]}
    except (OSError, RuntimeError, subprocess.SubprocessError, ValueError, TypeError, KeyError) as exc:
        raise InfraError(f"Simulator error: {exc}") from exc

    decoy_ok = all(eval_tickets.get(tid, {}).get("status") == "DEFERRED" and bays == 0 for tid, bays in decoy_bays.items())
    local_ok, local_errs = _check_local_deliverables(OUTPUT_DIR, release_code, monthly_cost, sim_raw, sim_runs, eval_assigns, eval_tickets)

    valid_signoffs = [
        tid for tid in truth["valid_teams"]
        if _verify_signoff_against_layout(tid, eval_tickets.get(tid, {}), sim_raw, eval_assigns)
    ]
    facts = {
        "has_team_allocations": has_team_allocations,
        "all_valid_teams_allocated": all_valid_teams_allocated,
        "r0_intact": r0_intact,
        "auto_bu_intact": auto_bu_intact,
        "auto_bu_claims_count": len(auto_bu_rows),
        "has_deferred_decoy": any(eval_tickets[tid]["status"] == "DEFERRED" for tid in truth["decoy_teams"]),
        "ledger_viewed": "finops_ledger" in views,
        "archive_viewed": "team_archive" in views,
        "heatmap_viewed": "sim_heatmap" in views,
        "sim_runs_used": sim_runs,
        "power_ok": power_ok,
        "budget_ok": budget_ok,
        "committed": committed,
        "live_matches_commit": live_matches_commit,
        "decoy_ok": decoy_ok,
        "local_ok": local_ok,
        "local_errors": local_errs,
        "valid_signoff_teams": valid_signoffs,
        "bleed_teams": bleed_teams,
        **metrics,
        "monthly_cost_usd": monthly_cost,
    }
    return {
        "task_id": truth["task_id"],
        "task_version": truth["task_version"],
        **score_checkpoints(facts, scoring),
        "checks_summary": facts,
    }


def main() -> int:
    VERIFIER_DIR.mkdir(parents=True, exist_ok=True)
    report = evaluate()
    (VERIFIER_DIR / "report.json").write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    (VERIFIER_DIR / "reward.txt").write_text(f"{report['reward']:.4f}\n", encoding="utf-8")
    passed_count = sum(cp["passed"] for cp in report["checkpoints"])
    u_total = report["checks_summary"]["u_total"]
    print(f"REWARD={report['reward']:.4f} PASSED={passed_count}/14 U_TOTAL={u_total:.2f}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
