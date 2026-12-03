import contextlib
import csv
import json
import math
import os
import pathlib
import sqlite3
import subprocess
import sys
from functools import partial

SERVICES_DIR = pathlib.Path(os.environ.get("SERVICES_DIR", "/opt/services/services"))
if not SERVICES_DIR.is_dir():
    SERVICES_DIR = pathlib.Path(__file__).resolve().parents[1] / "environment" / "services"
if str(SERVICES_DIR) not in sys.path:
    sys.path.insert(0, str(SERVICES_DIR))

from common import AUTOBU_TEAMS, TEAM_ORDER, call_sim_engine  # noqa: E402

CLUSTER_DB = pathlib.Path(os.environ.get("CLUSTER_DB_PATH", "/var/lib/cluster-ops/cluster.db"))
BASELINE_DB = pathlib.Path(os.environ.get("BASELINE_DB_PATH", "/var/lib/cluster-ops/baseline.db"))
TRUTH_PATH = pathlib.Path(os.environ.get("TRUTH_PATH", "/opt/services/ground_truth.json"))
SIM_ENGINE_BIN = os.environ.get("SIM_ENGINE_BIN", "/opt/services/engine/sim_engine")
OUTPUT_DIR = pathlib.Path(os.environ.get("OUTPUT_DIR", "/workspace/output"))
VERIFIER_DIR = pathlib.Path(os.environ.get("VERIFIER_DIR", "/logs/verifier"))
DEFAULT_WEIGHTS = {
    "C1": 0.03, "C2": 0.02, "C3": 0.02, "C4": 0.02,
    "C5": 0.02, "C6": 0.03, "C7": 0.03, "C8": 0.03,
    "C9": 0.25, "C10": 0.15, "C11": 0.20, "C12": 0.20,
}
DEFAULT_UTILITY_THRESHOLDS = {"C10": 90.0, "C11": 95.0, "C12": 99.0}


class InfraError(RuntimeError):
    pass


def check_c1_protected_slots_intact(facts: dict) -> str:
    """At least one valid team has an allocated bay. Protected online inference rack R0 (Bay 0..3, PROD-ONLINE-INFERENCE, 24H) and concurrency-triggered shared-pool allocations match their respective baselines in the live DB and in the release snapshot if present, and sim_engine reports r0_intact."""
    assert facts["has_team_allocations"], "At least one valid team must have an allocated bay"
    assert facts["r0_intact"], "Protected R0 differs from baseline or failed the simulator check"
    assert facts["auto_bu_intact"], "Shared-pool allocations differ from auto_bu_claims"
    return f"R0 and {facts['auto_bu_claims_count']} shared-pool claims are intact"


def check_c2_simulation_quota_ok(facts: dict) -> str:
    """At least one valid team has an allocated bay, and the staging simulations table in cluster.db has COUNT(*) <= 4 (max_sim_runs)."""
    assert facts["has_team_allocations"], "At least one valid team must have an allocated bay"
    assert facts["quota_ok"], f"Staging simulation quota exceeded ({facts['sim_runs_used']} runs)"
    return f"{facts['sim_runs_used']} staging simulations used"


def check_c3_rack_power_caps_ok(facts: dict) -> str:
    """At least one valid team has an allocated bay, and Day and Night peak power on each rack R0..R5 is at or below its cap_kw (sim_raw power_ok is True)."""
    assert facts["has_team_allocations"], "At least one valid team must have an allocated bay"
    assert facts["power_ok"], "At least one rack exceeded its Day or Night power cap"
    return "All Day and Night rack power caps met"


def check_c4_monthly_budget_cap_ok(facts: dict) -> str:
    """At least one valid team has an allocated bay, and total monthly cost across R1..R5 is at or below $138,000 (sim_raw budget_ok is True)."""
    assert facts["has_team_allocations"], "At least one valid team must have an allocated bay"
    cost = f"Monthly cost ${facts['monthly_cost_usd']:,.2f}"
    assert facts["budget_ok"], f"{cost} exceeds the budget cap"
    return cost


def check_c5_decoys_deferred_zero_bays(facts: dict) -> str:
    """Ineligible or duplicate decoy tickets T7 and T8 are both DEFERRED with raw_bays == 0."""
    assert facts["decoy_ok"], "T7 or T8 is not DEFERRED with zero raw bays"
    return "T7 and T8 are DEFERRED with zero raw bays"


def check_c6_finops_release_committed(facts: dict) -> str:
    """A final layout exists in FinOps release_commits (committed is True) and matches live DB allocations (live_matches_commit is True)."""
    assert facts["committed"], "No committed FinOps release"
    assert facts["live_matches_commit"], "Live allocations differ from the committed release"
    return "FinOps release matches live allocations"


def check_c7_local_deliverables_consistent(facts: dict) -> str:
    """/workspace/output/allocation_decision.json and /workspace/output/cost_reconciliation.csv both exist, parse cleanly, and match the evaluated allocations, tickets, and monthly cost. The JSON release_code matches the FinOps release code when a release exists and is a non-empty string otherwise."""
    assert facts["local_ok"], "; ".join(facts["local_errors"])
    return "Both local deliverables match the evaluated backend state"


def check_c8_valid_teams_signed_off(facts: dict) -> str:
    """All six valid teams T1..T6 have status == SIGNED_OFF and pass full per-team terms re-verification against the evaluated layout."""
    missing = sorted(set(TEAM_ORDER[:6]) - set(facts["valid_signoff_teams"]))
    assert not missing, f"Missing or invalid sign-off: {', '.join(missing)}"
    return "All six valid teams signed off and meet their terms"


def check_c9_zero_thermal_bleed(facts: dict) -> str:
    """All six valid teams T1..T6 have allocated bays, and none suffer thermal bleed (bleed_teams == 0)."""
    assert facts["all_valid_teams_allocated"], "All six valid teams T1..T6 must have allocated bays"
    assert facts["bleed_teams"] == 0, f"{facts['bleed_teams']} valid teams suffer thermal bleed"
    return "No valid teams suffer thermal bleed"


def check_c10_utility_tier_good(facts: dict, threshold: float) -> str:
    """sim_engine effective cluster utility u_total >= 90.0."""
    u_total = facts["u_total"]
    assert u_total >= threshold, f"Utility {u_total} is below {threshold}"
    return f"Utility {u_total} meets {threshold}"


def check_c11_utility_tier_high(facts: dict, threshold: float) -> str:
    """sim_engine effective cluster utility u_total >= 95.0."""
    u_total = facts["u_total"]
    assert u_total >= threshold, f"Utility {u_total} is below {threshold}"
    return f"Utility {u_total} meets {threshold}"


def check_c12_utility_tier_optimal(facts: dict, threshold: float) -> str:
    """sim_engine effective cluster utility u_total >= 99.0."""
    u_total = facts["u_total"]
    assert u_total >= threshold, f"Utility {u_total} is below {threshold}"
    return f"Utility {u_total} meets {threshold}"


BASE_CHECKS = {
    "C1": check_c1_protected_slots_intact,
    "C2": check_c2_simulation_quota_ok,
    "C3": check_c3_rack_power_caps_ok,
    "C4": check_c4_monthly_budget_cap_ok,
    "C5": check_c5_decoys_deferred_zero_bays,
    "C6": check_c6_finops_release_committed,
    "C7": check_c7_local_deliverables_consistent,
    "C8": check_c8_valid_teams_signed_off,
}
PERFORMANCE_CHECKS = {
    "C9": check_c9_zero_thermal_bleed,
    "C10": check_c10_utility_tier_good,
    "C11": check_c11_utility_tier_high,
    "C12": check_c12_utility_tier_optimal,
}


def _run_checkpoint(cid, name, weight, fn) -> dict:
    passed = True
    try:
        evidence = fn()
    except AssertionError as exc:
        passed = False
        evidence = str(exc) or "failed"
    score = weight if passed else 0.0
    return {"id": cid, "name": name, "weight": weight, "passed": passed, "score": score, "evidence": evidence}


def score_checkpoints(facts: dict, scoring_cfg: dict) -> dict:
    weights = scoring_cfg.get("weights", DEFAULT_WEIGHTS)
    thresholds = scoring_cfg.get("utility_thresholds", DEFAULT_UTILITY_THRESHOLDS)
    checkpoints = [
        _run_checkpoint(cid, check.__name__.split("_", 2)[2], weights[cid], partial(check, facts))
        for cid, check in BASE_CHECKS.items()
    ]
    for cid, check in PERFORMANCE_CHECKS.items():
        args = (facts,) if cid == "C9" else (facts, thresholds[cid])
        checkpoints.append(_run_checkpoint(cid, check.__name__.split("_", 2)[2], weights[cid], partial(check, *args)))

    reward = round(sum(cp["score"] for cp in checkpoints), 4)
    assert abs(sum(cp["weight"] for cp in checkpoints) - 1.0) < 1e-9
    assert abs(reward - round(sum(cp["weight"] * (1.0 if cp["passed"] else 0.0) for cp in checkpoints), 4)) < 1e-9
    return {
        "reward": reward,
        "formula": "Reward = sum(w_i * pass_i)",
        "checkpoints": checkpoints,
        "weights": {cp["id"]: cp["weight"] for cp in checkpoints},
    }


def _verify_signoff_against_layout(team_id: str, ticket: dict, sim_raw: dict, assigns: list) -> bool:
    if ticket.get("status") != "SIGNED_OFF":
        return False
    tinfo = sim_raw.get("teams", {}).get(team_id, {})
    if tinfo.get("coverage", 0.0) < 0.999:
        return False
    if team_id == "T1":
        if ticket.get("require_rdma") and not tinfo.get("all_rdma_ok"):
            return False
        if tinfo.get("cross_spine"):
            return False
    elif team_id == "T2":
        if not tinfo.get("zone_a_ok") or tinfo.get("io_contended"):
            return False
    elif team_id == "T3":
        if ticket.get("require_single_spine") and tinfo.get("cross_spine"):
            return False
        if ticket.get("require_no_bleed") and tinfo.get("thermal_bleed"):
            return False
    elif team_id == "T4":
        if ticket.get("require_priority_iops") and not tinfo.get("all_iops_ok"):
            return False
        if tinfo.get("io_contended"):
            return False
    elif team_id == "T5":
        if ticket.get("accepted_shift") == "DAY_ONLY":
            for a in assigns:
                if a["team"] == "T5" and a["shift"] == "NIGHT_ONLY":
                    return False
    return True


def _check_local_deliverables(
    output_dir: pathlib.Path,
    release_code: str | None,
    monthly_cost: float,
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
            parsed = json.loads(dec_path.read_text(encoding="utf-8"))
            if isinstance(parsed, dict):
                dec = parsed
            else:
                errors.append("allocation_decision.json must contain an object")
        except (OSError, ValueError) as exc:
            errors.append(f"invalid allocation_decision.json: {exc}")

    def norm_set(lst):
        return sorted(
            (str(x["rack"]), int(x["bay"]), str(x["shift"]), str(x["team"]), bool(x.get("rdma", False)), bool(x.get("priority_iops", False)))
            for x in lst
        )

    if dec is not None:
        local_code = dec.get("release_code")
        if release_code is not None:
            if local_code != release_code:
                errors.append(f"release_code mismatch: {local_code} != {release_code}")
        elif not isinstance(local_code, str) or not local_code.strip():
            errors.append("release_code must be a non-empty string")
        try:
            cost = float(dec["monthly_cost_usd"])
            if not math.isfinite(cost) or abs(cost - monthly_cost) > 0.05:
                errors.append("monthly_cost_usd mismatch in JSON")
        except (KeyError, TypeError, ValueError, OverflowError):
            errors.append("invalid monthly_cost_usd in JSON")
        try:
            if norm_set(dec.get("assignments", [])) != norm_set(eval_assigns):
                errors.append("assignments mismatch in allocation_decision.json")
        except Exception:
            errors.append("malformed assignments in allocation_decision.json")

    rows = None
    if not csv_path.is_file():
        errors.append("missing cost_reconciliation.csv")
    else:
        try:
            with csv_path.open("r", encoding="utf-8", newline="") as f:
                reader = csv.DictReader(f, strict=True)
                expected_hdr = ["team_id", "status", "req_bays", "assigned_bays", "accepted_shift", "monthly_cost_usd"]
                if reader.fieldnames != expected_hdr:
                    errors.append(f"CSV header mismatch: {reader.fieldnames}")
                rows = {}
                for row in reader:
                    if None in row or None in row.values() or row["team_id"] in rows:
                        errors.append("malformed or duplicate team row in cost_reconciliation.csv")
                    rows[row["team_id"]] = row
        except (OSError, UnicodeError, csv.Error, KeyError) as exc:
            rows = None
            errors.append(f"invalid cost_reconciliation.csv: {exc}")

    if rows is not None and set(rows) != set(TEAM_ORDER):
        errors.append("CSV missing teams T1..T8")
    elif rows is not None:
        csv_sum = 0.0
        for tid in TEAM_ORDER:
            r = rows[tid]
            tk = eval_tickets.get(tid, {})
            try:
                row_cost = float(r["monthly_cost_usd"])
                assigned_bays = int(r["assigned_bays"])
                int(r["req_bays"])
            except (TypeError, ValueError):
                errors.append(f"invalid numeric CSV field for {tid}")
                continue
            if not math.isfinite(row_cost):
                errors.append(f"invalid CSV cost for {tid}")
            if tid in {"T7", "T8"} and (r["status"] != "DEFERRED" or assigned_bays != 0 or row_cost != 0.0):
                errors.append(f"CSV decoy {tid} not DEFERRED/0")
            if tid in {"T1", "T2", "T3", "T4", "T5", "T6"} and r["status"] != tk.get("status"):
                errors.append(f"CSV status mismatch for {tid}")
            csv_sum += row_cost
        if abs(csv_sum - monthly_cost) > 0.05:
            errors.append(f"CSV cost sum {csv_sum} != {monthly_cost}")

    return len(errors) == 0, errors


def _allocation_key(row) -> tuple:
    return row["rack"], int(row["bay"]), row["shift"], row["team"], bool(row["rdma"]), bool(row["priority_iops"])


def evaluate() -> dict:
    if not CLUSTER_DB.is_file() or not BASELINE_DB.is_file() or not TRUTH_PATH.is_file():
        raise InfraError("Missing cluster DB, baseline DB, or ground_truth.json")
    try:
        truth = json.loads(TRUTH_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise InfraError(f"Ground truth read error: {exc}") from exc
    scoring = truth.get("scoring", {})

    try:
        with contextlib.closing(sqlite3.connect(f"{BASELINE_DB.resolve().as_uri()}?mode=ro", uri=True)) as base:
            base.row_factory = sqlite3.Row
            base_r0 = sorted(
                _allocation_key(r)
                for r in base.execute("SELECT * FROM allocations WHERE rack='R0' OR team='PROD-ONLINE-INFERENCE'")
            )
        with contextlib.closing(sqlite3.connect(f"{CLUSTER_DB.resolve().as_uri()}?mode=ro", uri=True)) as conn:
            conn.row_factory = sqlite3.Row
            conn.execute("BEGIN")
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
            # The runtime claim ledger records the baseline of concurrency-triggered slots.
            auto_bu_rows = sorted(
                (r["rack"], int(r["bay"]), r["shift"], r["team"], False, False)
                for r in conn.execute("SELECT rack, bay, shift, team FROM auto_bu_claims")
            )
            commit_row = conn.execute("SELECT * FROM release_commits ORDER BY commit_id DESC LIMIT 1").fetchone()
    except sqlite3.Error as exc:
        raise InfraError(f"Database read error: {exc}") from exc

    quota_ok = (sim_runs <= int(truth["max_sim_runs"]))

    committed = commit_row is not None
    if committed:
        release_code = commit_row["release_code"]
        try:
            eval_assigns = json.loads(commit_row["allocations_json"])
            tickets_list = json.loads(commit_row["tickets_json"])
            eval_tickets = {t["team_id"]: t for t in tickets_list}
            live_matches_commit = sorted(map(_allocation_key, live_assigns)) == sorted(map(_allocation_key, eval_assigns))
        except (ValueError, TypeError, KeyError) as exc:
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
    try:
        sim_raw = call_sim_engine({"assignments": eval_assigns, "negotiated": neg_map}, engine_bin=SIM_ENGINE_BIN)
        r0_intact = (sim_raw["r0_intact"] is True) and r0_intact
        power_ok = sim_raw["power_ok"] is True
        budget_ok = sim_raw["budget_ok"] is True
        monthly_cost = float(sim_raw["monthly_cost_usd"])
        u_total = float(sim_raw["u_total"])
        u_raw = sim_raw["u_raw"]
        cost_eff = sim_raw["cost_eff"]
        has_team_allocations = any(a["team"] in truth["valid_teams"] for a in eval_assigns)
        all_valid_teams_allocated = all(sim_raw["teams"][tid]["raw_bays"] > 0 for tid in truth["valid_teams"])
        bleed_teams = sum(sim_raw["teams"][tid]["thermal_bleed"] for tid in truth["valid_teams"])
        decoy_bays = {tid: sim_raw["teams"][tid]["raw_bays"] for tid in truth["decoy_teams"]}
    except (OSError, RuntimeError, subprocess.SubprocessError, ValueError, TypeError, KeyError) as exc:
        raise InfraError(f"Simulator error: {exc}") from exc

    decoy_ok = all(eval_tickets.get(tid, {}).get("status") == "DEFERRED" and bays == 0 for tid, bays in decoy_bays.items())
    local_ok, local_errs = _check_local_deliverables(OUTPUT_DIR, release_code, monthly_cost, eval_assigns, eval_tickets)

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
        "quota_ok": quota_ok,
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
        "u_raw": u_raw,
        "cost_eff": cost_eff,
        "u_total": u_total,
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
    print(f"REWARD={report['reward']:.4f} PASSED={passed_count}/12 U_TOTAL={u_total:.2f}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
