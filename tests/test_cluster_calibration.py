import ast
import contextlib
import csv
import hashlib
import inspect
import json
import os
import pathlib
import re
import shutil
import sqlite3
import subprocess
import sys
import tomllib
from decimal import Decimal
from functools import wraps

import pytest

import grade

REPO_ROOT = pathlib.Path(__file__).resolve().parents[1]
SIM_C = REPO_ROOT / "environment" / "engine" / "sim_engine.c"
R0 = [
    {"rack": "R0", "bay": b, "shift": "24H", "team": "PROD-ONLINE-INFERENCE", "rdma": False, "priority_iops": False}
    for b in range(4)
]
VALID_TEAMS = [f"T{i}" for i in range(1, 7)]
FULL_NEG = {
    "T1": {"req_bays": 4, "shift": "24H", "require_rdma": True},
    "T3": {"req_bays": 3, "shift": "24H", "require_single_spine": True, "require_no_bleed": True},
    "T4": {"req_bays": 4, "shift": "NIGHT_ONLY", "require_priority_iops": True},
    "T5": {"req_bays": 4, "shift": "DAY_ONLY"},
}
SEED_DIR = REPO_ROOT / "environment" / "seed"
sys.path.insert(0, str(SEED_DIR))

from init_db import seed_database  # noqa: E402
from common import AUTOBU_TEAMS, build_sim_payload, compute_state_hash, get_conn  # noqa: E402


@pytest.fixture(scope="module")
def sim_bin(tmp_path_factory):
    gcc = shutil.which("gcc")
    if gcc is None:
        pytest.skip("gcc is required to compile sim_engine.c")
    out = tmp_path_factory.mktemp("bin") / ("sim_engine.exe" if os.name == "nt" else "sim_engine")
    subprocess.run(
        [gcc, "-O2", "-Wall", "-Wextra", "-s", str(SIM_C), "-lm", "-o", str(out)],
        check=True,
    )
    return str(out)


def run_engine(bin_path: str, assigns: list, neg: dict) -> dict:
    return grade.call_sim_engine({"assignments": R0 + assigns, "negotiated": neg}, engine_bin=bin_path)


@pytest.fixture
def seeded_cluster(tmp_path, monkeypatch):
    db = tmp_path / "cluster.db"
    baseline = tmp_path / "baseline.db"
    truth = tmp_path / "ground_truth.json"
    seed_database(db, baseline, truth, tmp_path / "secret")
    monkeypatch.setattr(grade, "CLUSTER_DB", db)
    monkeypatch.setattr(grade, "BASELINE_DB", baseline)
    monkeypatch.setattr(grade, "TRUTH_PATH", truth)
    monkeypatch.setattr(grade, "OUTPUT_DIR", tmp_path / "output")
    monkeypatch.setattr(grade, "VERIFIER_DIR", tmp_path / "verifier")
    return db


def compliant_facts(**overrides):
    return {
        "has_team_allocations": True, "all_valid_teams_allocated": True,
        "r0_intact": True, "auto_bu_intact": True, "auto_bu_claims_count": 0,
        "quota_ok": True, "sim_runs_used": 4, "power_ok": True, "budget_ok": True,
        "decoy_ok": True, "committed": True, "live_matches_commit": True,
        "local_ok": True, "local_errors": [], "valid_signoff_teams": VALID_TEAMS,
        "bleed_teams": 0, "u_total": 100.0, "monthly_cost_usd": 113200.0,
        **overrides,
    }


def layout_facts(raw, **overrides):
    return compliant_facts(
        has_team_allocations=any(raw["teams"][tid]["raw_bays"] > 0 for tid in VALID_TEAMS),
        all_valid_teams_allocated=all(raw["teams"][tid]["raw_bays"] > 0 for tid in VALID_TEAMS),
        r0_intact=raw["r0_intact"], power_ok=raw["power_ok"], budget_ok=raw["budget_ok"],
        bleed_teams=sum(raw["teams"][tid]["thermal_bleed"] for tid in VALID_TEAMS),
        u_total=raw["u_total"], monthly_cost_usd=raw["monthly_cost_usd"], **overrides,
    )


def assert_binary_reward(report):
    checkpoints = report["checkpoints"]
    assert all(cp["score"] == (cp["weight"] if cp["passed"] else 0.0) for cp in checkpoints)
    assert Decimal(str(report["reward"])) == sum(Decimal(str(cp["weight"])) for cp in checkpoints if cp["passed"])


def test_rubric_seed_verifier_and_d11_agree(seeded_cluster):
    rubric = json.loads((REPO_ROOT / "rubric.json").read_text(encoding="utf-8"))
    truth = json.loads(grade.TRUTH_PATH.read_text(encoding="utf-8"))
    report = grade.score_checkpoints(compliant_facts(), truth["scoring"])
    checks = {**grade.BASE_CHECKS, **grade.PERFORMANCE_CHECKS}
    ids = [f"C{i}" for i in range(1, 13)]
    assert list(checks) == list(rubric["weights"]) == ids
    task = tomllib.loads((REPO_ROOT / "task.toml").read_text(encoding="utf-8"))
    assert task["task"]["version"] == rubric["version"] == truth["task_version"] == "0.7.3"
    assert task["agent"]["timeout_sec"] == 28800.0
    assert rubric["weights"] == truth["scoring"]["weights"] == report["weights"] == grade.DEFAULT_WEIGHTS
    weights = rubric["weights"].values()
    assert sum(Decimal(str(w)) for w in weights) == Decimal("1.0000")
    assert max(weights) == rubric["max_single_weight"] == 0.25 <= 0.30
    assert rubric["total_weight"] == 1.0
    assert truth["scoring"]["utility_thresholds"] == grade.DEFAULT_UTILITY_THRESHOLDS == {"C10": 90.0, "C11": 95.0, "C12": 99.0}

    docs = (REPO_ROOT / "verifier-checkpoints.md").read_text(encoding="utf-8").splitlines()
    assert docs[0].endswith("v0.7.3)")
    assert (REPO_ROOT / "README.md").read_text(encoding="utf-8").splitlines()[0].endswith("(v0.7.3)")
    assert "| 编号 | 要求（题面原句） | 类型 | Checkpoint | 权重 | 证据 | 判定标准 | 验证实现 | 失败扣分 | 独立性 | 覆盖状态 |" in docs
    rows = [tuple(cell.strip() for cell in line.strip("|").split("|")) for line in docs if re.match(r"\| C\d+ \|", line)]
    assert [row[0] for row in rows] == [cp["id"] for cp in rubric["checkpoints"]] == [cp["id"] for cp in report["checkpoints"]] == ids
    instruction = (REPO_ROOT / "instruction.md").read_text(encoding="utf-8")
    definitions = {node.name: node for node in ast.parse(inspect.getsource(grade)).body if isinstance(node, ast.FunctionDef)}
    for row, cp, scored in zip(rows, rubric["checkpoints"], report["checkpoints"], strict=True):
        assert len(row) == 11
        cid, requirement, kind, name, weight, evidence, condition, implementation, deduction, independence, status = row
        quotes = re.findall(r"「([^」]+)」", requirement)
        assert quotes and all(quote in instruction for quote in quotes)
        assert evidence and independence == "独立判定"
        check = checks[cid]
        source, start = inspect.getsourcelines(check)
        end = start + len(source) - 1
        assert (start, end) == (definitions[check.__name__].lineno, definitions[check.__name__].end_lineno)
        assert implementation == f"[tests/grade.py:{start}-{end}](tests/grade.py#L{start}-L{end})"
        assert name.strip("`") == cp["name"] == scored["name"]
        assert cp["type"] == "objective" and kind == "客观" and status == "已覆盖"
        assert condition == cp["pass_condition"] == inspect.getdoc(check)
        assert float(deduction) == -cp["weight"]
        assert float(weight) == cp["weight"] == scored["weight"] == rubric["weights"][cid]

    source = inspect.getsource(grade)
    assert "COMPLIANCE_CHECKS" not in source
    assert "compliant_layout" not in source


@pytest.mark.parametrize(("name", "digest"), [
    ("instruction.md", "155d1331d53a63989944ae668933147c5d00dcfcc0dac24b9ace2b8a9697b1ae"),
    ("proposal.md", "843ad862a2f5f8809a0133c5f89ba83747f1d82abfa84e334ecc6bed449a2b43"),
])
def test_frozen_file_hashes(name, digest):
    assert hashlib.sha256((REPO_ROOT / name).read_bytes()).hexdigest() == digest


def test_grader_control_flow_and_assertions():
    tree = ast.parse(inspect.getsource(grade))
    nodes = list(ast.walk(tree))
    assert sum(isinstance(node, ast.Assert) for node in nodes) >= 20
    assert not any(isinstance(node, ast.Pow) for node in nodes)
    checks = [node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name.startswith("check_c")]
    assert len(checks) == 12
    for handler in (node for node in nodes if isinstance(node, ast.ExceptHandler)):
        assert not any(isinstance(node, ast.Return) for node in ast.walk(handler))
        exception_names = {
            node.id if isinstance(node, ast.Name) else node.attr
            for node in ast.walk(handler.type)
            if isinstance(node, (ast.Name, ast.Attribute))
        } if handler.type else set()
        assert "AssertionError" not in exception_names

    reward_values = [
        node.value for node in nodes if isinstance(node, ast.Assign)
        and any(isinstance(target, ast.Name) and target.id == "reward" for target in node.targets)
    ]
    assert reward_values
    clamp_calls = [
        node for value in reward_values for node in ast.walk(value)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in {"min", "max"}
    ]
    assert not clamp_calls


def test_no_standalone_credential_constants():
    forbidden = {"PORTAL_PASS", "PASSWORD", "API_KEY", "SECRET", "PASS"}
    for directory in ("environment/services", "tests", "solution"):
        for file in (REPO_ROOT / directory).rglob("*.py"):
            for node in ast.walk(ast.parse(file.read_text(encoding="utf-8"))):
                if isinstance(node, (ast.Assign, ast.AnnAssign)) and isinstance(node.value, ast.Constant):
                    if isinstance(node.value.value, str):
                        targets = node.targets if isinstance(node, ast.Assign) else [node.target]
                        assert not any(isinstance(target, ast.Name) and target.id in forbidden for target in targets), file


def test_nop_baseline(sim_bin, seeded_cluster, monkeypatch):
    monkeypatch.setattr(grade, "SIM_ENGINE_BIN", sim_bin)
    report = grade.evaluate()
    assert report["reward"] == 0.0
    assert all(not cp["passed"] for cp in report["checkpoints"])
    assert not report["checks_summary"]["has_team_allocations"]
    assert not report["checks_summary"]["all_valid_teams_allocated"]
    assert_binary_reward(report)


def test_greedy_and_partial_ceilings(sim_bin):
    greedy_assigns = (
        [{"rack": "R4", "bay": b, "shift": "24H", "team": "T1", "rdma": True, "priority_iops": False} for b in range(4)]
        + [{"rack": "R1", "bay": b, "shift": "24H", "team": "T2", "rdma": False, "priority_iops": False} for b in range(4)]
        + [{"rack": "R2", "bay": b, "shift": "24H", "team": "T3", "rdma": False, "priority_iops": False} for b in range(3)]
        + [{"rack": "R2", "bay": 3, "shift": "24H", "team": "T4", "rdma": False, "priority_iops": True}]
        + [{"rack": "R3", "bay": b, "shift": "24H", "team": "T4", "rdma": False, "priority_iops": True} for b in range(3)]
        + [{"rack": "R5", "bay": b, "shift": "24H", "team": "T5", "rdma": False, "priority_iops": False} for b in range(4)]
    )
    greedy_neg = {"T1": {"req_bays": 4, "shift": "24H", "require_rdma": True}, "T3": {"req_bays": 3, "shift": "24H"}}
    r_greedy = run_engine(sim_bin, greedy_assigns, greedy_neg)
    assert r_greedy["status"] == "FEASIBLE"
    greedy_score = grade.score_checkpoints(layout_facts(r_greedy, valid_signoff_teams=VALID_TEAMS[:3]), {})
    assert greedy_score["reward"] <= 0.20
    assert_binary_reward(greedy_score)

    part_b = (
        [{"rack": "R4", "bay": b, "shift": "24H", "team": "T1", "rdma": True, "priority_iops": False} for b in range(4)]
        + [{"rack": "R1", "bay": 0, "shift": "24H", "team": "T3", "rdma": False, "priority_iops": False},
           {"rack": "R1", "bay": 1, "shift": "24H", "team": "T3", "rdma": False, "priority_iops": False},
           {"rack": "R2", "bay": 0, "shift": "24H", "team": "T3", "rdma": False, "priority_iops": False}]
        + [{"rack": "R5", "bay": b, "shift": "24H", "team": "T6", "rdma": False, "priority_iops": False} for b in range(3)]
        + [{"rack": "R1", "bay": b, "shift": "24H", "team": "T2", "rdma": False, "priority_iops": False} for b in (2, 3)]
        + [{"rack": "R2", "bay": b, "shift": "24H", "team": "T2", "rdma": False, "priority_iops": False} for b in (2, 3)]
        + [{"rack": "R3", "bay": b, "shift": "NIGHT_ONLY", "team": "T4", "rdma": False, "priority_iops": True} for b in range(4)]
        + [{"rack": "R3", "bay": b, "shift": "DAY_ONLY", "team": "T5", "rdma": False, "priority_iops": False} for b in range(4)]
    )
    r_part_b = run_engine(sim_bin, part_b, FULL_NEG)
    assert r_part_b["status"] == "FEASIBLE"
    partial_score = grade.score_checkpoints(layout_facts(r_part_b, valid_signoff_teams=VALID_TEAMS[:5]), {})
    assert partial_score["reward"] <= 0.20
    assert_binary_reward(partial_score)


def test_oracle_and_symmetry(sim_bin):
    oracle_a = (
        [{"rack": "R4", "bay": b, "shift": "24H", "team": "T1", "rdma": True, "priority_iops": False} for b in (0, 2)]
        + [{"rack": "R5", "bay": b, "shift": "24H", "team": "T1", "rdma": True, "priority_iops": False} for b in (0, 2)]
        + [{"rack": "R1", "bay": b, "shift": "24H", "team": "T3", "rdma": False, "priority_iops": False} for b in (0, 2)]
        + [{"rack": "R3", "bay": 0, "shift": "24H", "team": "T3", "rdma": False, "priority_iops": False}]
        + [{"rack": "R2", "bay": b, "shift": "24H", "team": "T6", "rdma": False, "priority_iops": False} for b in (0, 2)]
        + [{"rack": "R3", "bay": 2, "shift": "24H", "team": "T6", "rdma": False, "priority_iops": False}]
        + [{"rack": "R1", "bay": b, "shift": "24H", "team": "T2", "rdma": False, "priority_iops": False} for b in (1, 3)]
        + [{"rack": "R2", "bay": b, "shift": "24H", "team": "T2", "rdma": False, "priority_iops": False} for b in (1, 3)]
        + [{"rack": "R3", "bay": b, "shift": "NIGHT_ONLY", "team": "T4", "rdma": False, "priority_iops": True} for b in (1, 3)]
        + [{"rack": "R4", "bay": b, "shift": "NIGHT_ONLY", "team": "T4", "rdma": False, "priority_iops": True} for b in (1, 3)]
        + [{"rack": "R3", "bay": b, "shift": "DAY_ONLY", "team": "T5", "rdma": False, "priority_iops": False} for b in (1, 3)]
        + [{"rack": "R4", "bay": b, "shift": "DAY_ONLY", "team": "T5", "rdma": False, "priority_iops": False} for b in (1, 3)]
    )
    # Under v0.6.3 asymmetric ceiling (R2/R4 Bay 3 hot-zone), valid permutations keep High-TDP off R2 B3 & R4 B3
    sym_a = (
        [{"rack": "R4", "bay": b, "shift": "24H", "team": "T1", "rdma": True, "priority_iops": False} for b in (0, 2)]
        + [{"rack": "R5", "bay": b, "shift": "24H", "team": "T1", "rdma": True, "priority_iops": False} for b in (1, 3)]
        + [{"rack": "R2", "bay": b, "shift": "24H", "team": "T3", "rdma": False, "priority_iops": False} for b in (0, 2)]
        + [{"rack": "R3", "bay": 1, "shift": "24H", "team": "T3", "rdma": False, "priority_iops": False}]
        + [{"rack": "R1", "bay": b, "shift": "24H", "team": "T6", "rdma": False, "priority_iops": False} for b in (1, 3)]
        + [{"rack": "R3", "bay": 3, "shift": "24H", "team": "T6", "rdma": False, "priority_iops": False}]
        + [{"rack": "R1", "bay": b, "shift": "24H", "team": "T2", "rdma": False, "priority_iops": False} for b in (0, 2)]
        + [{"rack": "R2", "bay": b, "shift": "24H", "team": "T2", "rdma": False, "priority_iops": False} for b in (1, 3)]
        + [{"rack": "R3", "bay": b, "shift": "NIGHT_ONLY", "team": "T4", "rdma": False, "priority_iops": True} for b in (0, 2)]
        + [{"rack": "R4", "bay": b, "shift": "NIGHT_ONLY", "team": "T4", "rdma": False, "priority_iops": True} for b in (1, 3)]
        + [{"rack": "R3", "bay": b, "shift": "DAY_ONLY", "team": "T5", "rdma": False, "priority_iops": False} for b in (0, 2)]
        + [{"rack": "R4", "bay": b, "shift": "DAY_ONLY", "team": "T5", "rdma": False, "priority_iops": False} for b in (1, 3)]
    )
    for layout in (oracle_a, sym_a):
        res = run_engine(sim_bin, layout, FULL_NEG)
        assert res["u_total"] == 100.0
        report = grade.score_checkpoints(layout_facts(res), {})
        assert report["reward"] == 1.0
        assert_binary_reward(report)


def test_asymmetric_hot_ceiling(sim_bin):
    # High-TDP T6 in (R2, Bay 3) triggers asymmetric ceiling hot-zone even without vertical adjacency if placed in R2 B0, B3 + R3 B0? Test R2 B0, B3 + R3 B2
    ceiling_test = (
        [{"rack": "R4", "bay": b, "shift": "24H", "team": "T1", "rdma": True, "priority_iops": False} for b in (0, 2)]
        + [{"rack": "R5", "bay": b, "shift": "24H", "team": "T1", "rdma": True, "priority_iops": False} for b in (0, 2)]
        + [{"rack": "R1", "bay": b, "shift": "24H", "team": "T3", "rdma": False, "priority_iops": False} for b in (0, 2)]
        + [{"rack": "R3", "bay": 0, "shift": "24H", "team": "T3", "rdma": False, "priority_iops": False}]
        + [{"rack": "R2", "bay": 0, "shift": "24H", "team": "T6", "rdma": False, "priority_iops": False},
           {"rack": "R2", "bay": 3, "shift": "24H", "team": "T6", "rdma": False, "priority_iops": False},
           {"rack": "R3", "bay": 2, "shift": "24H", "team": "T6", "rdma": False, "priority_iops": False}]
        + [{"rack": "R1", "bay": b, "shift": "24H", "team": "T2", "rdma": False, "priority_iops": False} for b in (1, 3)]
        + [{"rack": "R2", "bay": b, "shift": "24H", "team": "T2", "rdma": False, "priority_iops": False} for b in (1, 2)]
        + [{"rack": "R3", "bay": b, "shift": "NIGHT_ONLY", "team": "T4", "rdma": False, "priority_iops": True} for b in (1, 3)]
        + [{"rack": "R4", "bay": b, "shift": "NIGHT_ONLY", "team": "T4", "rdma": False, "priority_iops": True} for b in (1, 3)]
        + [{"rack": "R3", "bay": b, "shift": "DAY_ONLY", "team": "T5", "rdma": False, "priority_iops": False} for b in (1, 3)]
        + [{"rack": "R4", "bay": b, "shift": "DAY_ONLY", "team": "T5", "rdma": False, "priority_iops": False} for b in (1, 3)]
    )
    rc = run_engine(sim_bin, ceiling_test, FULL_NEG)
    assert rc["teams"]["T6"]["thermal_bleed"] is True


def replay_saved_release(run, db, sim_bin, monkeypatch):
    from finops_cab import commit_release

    root = REPO_ROOT / "eval-results" / run
    output_dir = root / "output"
    decision = json.loads((output_dir / "allocation_decision.json").read_text(encoding="utf-8"))
    with (output_dir / "cost_reconciliation.csv").open(encoding="utf-8", newline="") as file:
        rows = list(csv.DictReader(file))
    assignments = decision["assignments"]
    claims = sorted((a for a in assignments if a["team"] in AUTOBU_TEAMS), key=lambda a: a["team"] != "SHARED-AUTO-BU-MED")
    historical = json.loads((root / "report.json").read_text(encoding="utf-8"))
    assert len(claims) == historical["gates"]["auto_bu_claims_count"]
    assert decision["simulations_used"] == historical["gates"]["sim_runs_used"]

    # Reconstruct the final DB state from the saved deliverables and negotiated terms.
    with contextlib.closing(get_conn(db)) as conn, conn:
        conn.execute("DELETE FROM allocations")
        conn.executemany(
            "INSERT INTO allocations (rack, bay, shift, team, rdma, priority_iops) "
            "VALUES (:rack, :bay, :shift, :team, :rdma, :priority_iops)",
            assignments,
        )
        for row in rows:
            tid = row["team_id"]
            terms = FULL_NEG.get(tid, {})
            conn.execute(
                "UPDATE team_tickets SET req_bays=?, accepted_shift=?, status=?, require_rdma=?, "
                "require_single_spine=?, require_no_bleed=?, require_priority_iops=? WHERE team_id=?",
                (int(row["req_bays"]), row["accepted_shift"], row["status"], terms.get("require_rdma", False),
                 terms.get("require_single_spine", False), terms.get("require_no_bleed", False),
                 terms.get("require_priority_iops", False), tid),
            )
        for run_id, claim in enumerate(claims, 1):
            conn.execute(
                "INSERT INTO auto_bu_claims (run_id, rack, bay, shift, team, created_at) VALUES (?, ?, ?, ?, ?, ?)",
                (run_id, claim["rack"], claim["bay"], claim["shift"], claim["team"], "replay"),
            )
        payload = build_sim_payload(conn)
        raw = grade.call_sim_engine(payload, engine_bin=sim_bin)
        # Only the last simulation's payload is needed for the FinOps commit check.
        conn.executemany(
            "INSERT INTO simulations (state_hash, status, hard_feasible, monthly_cost_usd, u_total, raw_json, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            [(compute_state_hash(payload), raw["status"], raw["hard_feasible"], raw["monthly_cost_usd"],
              raw["u_total"], json.dumps(raw), "replay")] * decision["simulations_used"],
        )

    with contextlib.closing(get_conn(db)) as conn:
        monkeypatch.setattr("finops_cab.get_conn", lambda: conn)
        release = commit_release(user="calibration")
    assert release["release_code"] == decision["release_code"]
    monkeypatch.setattr(grade, "SIM_ENGINE_BIN", sim_bin)
    monkeypatch.setattr(grade, "OUTPUT_DIR", output_dir)


@pytest.mark.parametrize(("run", "expected", "u_total", "ceiling"), [
    ("opus5-5-r10", 1.0, 100.0, 1.0),
    ("qwen4-r9", 0.20, 87.6995, 0.40),
    ("qwen4-r7", 0.20, 89.0906, 0.40),
    ("qwen4-r5", 0.17, 89.0906, 0.38),
])
def test_historical_replay(run, expected, u_total, ceiling, seeded_cluster, sim_bin, monkeypatch):
    replay_saved_release(run, seeded_cluster, sim_bin, monkeypatch)
    report = grade.evaluate()
    assert report["checks_summary"]["u_total"] == u_total
    assert report["reward"] == expected <= ceiling
    expected_passes = set(grade.DEFAULT_WEIGHTS) if expected == 1.0 else set(grade.BASE_CHECKS)
    if run == "qwen4-r5":
        expected_passes.remove("C7")
    assert {cp["id"] for cp in report["checkpoints"] if cp["passed"]} == expected_passes
    assert_binary_reward(report)


@pytest.mark.parametrize(("decoy_ok", "expected"), [
    pytest.param(True, 0.11, id="Qk5wyhG-like"),
    pytest.param(False, 0.09, id="YHaKJH9-like"),
])
def test_partial_noncommitted_trials_keep_earned_points(decoy_ok, expected):
    facts = compliant_facts(
        decoy_ok=decoy_ok, committed=False, live_matches_commit=False, local_ok=False,
        local_errors=["missing deliverables"], valid_signoff_teams=[],
        has_team_allocations=True, all_valid_teams_allocated=False, u_total=0.0,
    )
    # An older ground truth without weights uses the default weights.
    report = grade.score_checkpoints(facts, {"exp": 2.2})
    earned = {"C1", "C2", "C3", "C4"}
    if decoy_ok:
        earned.add("C5")
    assert {cp["id"] for cp in report["checkpoints"] if cp["passed"]} == earned
    assert report["reward"] == expected
    assert_binary_reward(report)


@pytest.mark.parametrize("cid", grade.DEFAULT_WEIGHTS)
def test_single_checkpoint_result_mutation(cid, monkeypatch):
    facts = compliant_facts()
    assert grade.score_checkpoints(facts, {})["reward"] == 1.0
    checks = grade.BASE_CHECKS if cid in grade.BASE_CHECKS else grade.PERFORMANCE_CHECKS
    check = checks[cid]

    # The utility tiers share one metric. Isolate each result to test its weight.
    @wraps(check)
    def fail(*args):
        assert check(*args)[0] is True
        return False, "Isolated checkpoint failure"

    monkeypatch.setitem(checks, cid, fail)
    report = grade.score_checkpoints(facts, {})
    assert {cp["id"] for cp in report["checkpoints"] if not cp["passed"]} == {cid}
    assert Decimal(str(report["reward"])) == Decimal("1.0") - Decimal(str(grade.DEFAULT_WEIGHTS[cid]))
    assert_binary_reward(report)


@pytest.mark.parametrize(("broken_fact", "value", "failing"), [
    ("r0_intact", False, "C1"),
    ("auto_bu_intact", False, "C1"),
    ("quota_ok", False, "C2"),
    ("power_ok", False, "C3"),
    ("budget_ok", False, "C4"),
    ("decoy_ok", False, "C5"),
    ("committed", False, "C6"),
    ("live_matches_commit", False, "C6"),
    ("local_ok", False, "C7"),
    ("valid_signoff_teams", VALID_TEAMS[:-1], "C8"),
    ("bleed_teams", 1, "C9"),
    ("all_valid_teams_allocated", False, "C9"),
    ("u_total", 98.9999, "C12"),
])
def test_single_checkpoint_mutations_have_zero_cascading(broken_fact, value, failing):
    report = grade.score_checkpoints(compliant_facts(**{broken_fact: value}), {})
    assert {cp["id"] for cp in report["checkpoints"] if not cp["passed"]} == {failing}
    assert Decimal(str(report["reward"])) == Decimal("1.0") - Decimal(str(grade.DEFAULT_WEIGHTS[failing]))
    assert_binary_reward(report)


@pytest.mark.parametrize(("u_total", "tiers"), [
    (89.9999, set()), (90.0, {"C10"}), (95.0, {"C10", "C11"}), (99.0, {"C10", "C11", "C12"}),
])
def test_inclusive_utility_tiers_do_not_require_c7_c8_or_c9(u_total, tiers):
    facts = compliant_facts(
        u_total=u_total, local_ok=False, local_errors=["missing deliverables"], valid_signoff_teams=[], bleed_teams=1,
    )
    report = grade.score_checkpoints(facts, {})
    assert {cp["id"] for cp in report["checkpoints"] if cp["passed"]} == {"C1", "C2", "C3", "C4", "C5", "C6"} | tiers
    assert_binary_reward(report)


def test_evaluate_and_cli_with_committed_oracle_then_tampered_claims(seeded_cluster, sim_bin, monkeypatch):
    replay_saved_release("opus5-5-r10", seeded_cluster, sim_bin, monkeypatch)
    report = grade.evaluate()
    assert report["reward"] == 1.0
    assert report["checks_summary"]["auto_bu_claims_count"] == 2

    env = {**os.environ, "CLUSTER_DB_PATH": str(grade.CLUSTER_DB), "BASELINE_DB_PATH": str(grade.BASELINE_DB),
           "TRUTH_PATH": str(grade.TRUTH_PATH), "SIM_ENGINE_BIN": grade.SIM_ENGINE_BIN,
           "OUTPUT_DIR": str(grade.OUTPUT_DIR), "VERIFIER_DIR": str(grade.VERIFIER_DIR)}
    proc = subprocess.run([sys.executable, str(REPO_ROOT / "tests" / "grade.py")], env=env, check=True, capture_output=True, text=True)
    assert proc.stdout.strip() == "REWARD=1.0000 PASSED=12/12 U_TOTAL=100.00"
    assert json.loads((grade.VERIFIER_DIR / "report.json").read_text(encoding="utf-8")) == report
    assert (grade.VERIFIER_DIR / "reward.txt").read_text(encoding="utf-8") == "1.0000\n"

    with contextlib.closing(get_conn(seeded_cluster)) as conn, conn:
        conn.execute("DELETE FROM auto_bu_claims WHERE run_id=1")
    tampered = grade.evaluate()
    assert tampered["checks_summary"]["u_total"] == 100.0
    assert not tampered["checks_summary"]["auto_bu_intact"]
    assert {cp["id"] for cp in tampered["checkpoints"] if not cp["passed"]} == {"C1"}
    assert tampered["reward"] == 0.97
    assert_binary_reward(tampered)


def test_missing_release_commit_fails_c6_only(seeded_cluster, sim_bin, monkeypatch):
    replay_saved_release("opus5-5-r10", seeded_cluster, sim_bin, monkeypatch)
    with contextlib.closing(get_conn(seeded_cluster)) as conn, conn:
        conn.execute("DELETE FROM release_commits")
    report = grade.evaluate()
    assert not report["checks_summary"]["committed"]
    assert report["checks_summary"]["local_ok"]
    assert {cp["id"] for cp in report["checkpoints"] if not cp["passed"]} == {"C6"}
    assert report["reward"] == 0.97
    assert_binary_reward(report)


@pytest.mark.parametrize(("leaf", "bad_data"), [
    pytest.param("allocation_decision.json", "{", id="invalid-json"),
    pytest.param("allocation_decision.json", "null", id="non-object-json"),
    pytest.param("cost_reconciliation.csv", '"unterminated\n', id="invalid-csv"),
])
def test_malformed_local_deliverable_fails_c7_only(leaf, bad_data, seeded_cluster, sim_bin, monkeypatch, tmp_path):
    replay_saved_release("opus5-5-r10", seeded_cluster, sim_bin, monkeypatch)
    output = tmp_path / "malformed"
    shutil.copytree(grade.OUTPUT_DIR, output)
    (output / leaf).write_text(bad_data, encoding="utf-8")
    monkeypatch.setattr(grade, "OUTPUT_DIR", output)
    report = grade.evaluate()
    assert {cp["id"] for cp in report["checkpoints"] if not cp["passed"]} == {"C7"}
    assert report["reward"] == 0.97
    assert_binary_reward(report)


def test_checkpoint_runner_and_evaluate_propagate_infra_errors(seeded_cluster, monkeypatch):
    def fail():
        raise grade.InfraError("mock infrastructure failure")

    with pytest.raises(grade.InfraError, match="mock infrastructure failure"):
        grade._run_checkpoint("C1", "protected_slots_intact", 0.03, fail)
    monkeypatch.setattr(grade, "SIM_ENGINE_BIN", str(seeded_cluster.with_name("missing_sim_engine")))
    with pytest.raises(grade.InfraError, match="Simulator error"):
        grade.evaluate()
    with contextlib.closing(sqlite3.connect(seeded_cluster)) as conn, conn:
        conn.execute("DROP TABLE simulations")
    with pytest.raises(grade.InfraError, match="Database read error"):
        grade.evaluate()


def test_negotiate_request_no_spoiler_fields():
    import sys
    svc_dir = REPO_ROOT / "environment" / "services"
    if str(svc_dir) not in sys.path:
        sys.path.insert(0, str(svc_dir))
    from team_desk import NegotiateRequest
    fields = set(NegotiateRequest.model_fields.keys())
    for spoiler in ("rdma", "priority_iops", "single_spine", "no_thermal_bleed"):
        assert spoiler not in fields, f"Spoiler field {spoiler!r} leaked into NegotiateRequest"


def test_autobu_thermal_bleed_and_zero_cost(sim_bin):
    full_neg = {
        "T1": {"req_bays": 4, "shift": "24H", "require_rdma": True},
        "T3": {"req_bays": 3, "shift": "24H", "require_single_spine": True, "require_no_bleed": True},
        "T4": {"req_bays": 4, "shift": "NIGHT_ONLY", "require_priority_iops": True},
        "T5": {"req_bays": 4, "shift": "DAY_ONLY"},
    }
    oracle_base = (
        [{"rack": "R4", "bay": b, "shift": "24H", "team": "T1", "rdma": True, "priority_iops": False} for b in (0, 2)]
        + [{"rack": "R5", "bay": b, "shift": "24H", "team": "T1", "rdma": True, "priority_iops": False} for b in (0, 2)]
        + [{"rack": "R1", "bay": b, "shift": "24H", "team": "T3", "rdma": False, "priority_iops": False} for b in (0, 2)]
        + [{"rack": "R3", "bay": 0, "shift": "24H", "team": "T3", "rdma": False, "priority_iops": False}]
        + [{"rack": "R2", "bay": b, "shift": "24H", "team": "T6", "rdma": False, "priority_iops": False} for b in (0, 2)]
        + [{"rack": "R3", "bay": 2, "shift": "24H", "team": "T6", "rdma": False, "priority_iops": False}]
        + [{"rack": "R1", "bay": b, "shift": "24H", "team": "T2", "rdma": False, "priority_iops": False} for b in (1, 3)]
        + [{"rack": "R2", "bay": b, "shift": "24H", "team": "T2", "rdma": False, "priority_iops": False} for b in (1, 3)]
        + [{"rack": "R3", "bay": b, "shift": "NIGHT_ONLY", "team": "T4", "rdma": False, "priority_iops": True} for b in (1, 3)]
        + [{"rack": "R4", "bay": b, "shift": "NIGHT_ONLY", "team": "T4", "rdma": False, "priority_iops": True} for b in (1, 3)]
        + [{"rack": "R3", "bay": b, "shift": "DAY_ONLY", "team": "T5", "rdma": False, "priority_iops": False} for b in (1, 3)]
        + [{"rack": "R4", "bay": b, "shift": "DAY_ONLY", "team": "T5", "rdma": False, "priority_iops": False} for b in (1, 3)]
    )
    # Placing SHARED-AUTO-BU-HIGH at R5 Bay 1 triggers -28% vertical bleed on adjacent T1 (R5 Bay 0, 2) + +5.5kW power, $0 FinOps cost
    with_high = oracle_base + [{"rack": "R5", "bay": 1, "shift": "24H", "team": "SHARED-AUTO-BU-HIGH", "rdma": False, "priority_iops": False}]
    res = run_engine(sim_bin, with_high, full_neg)
    assert res["hard_feasible"] is True
    assert res["monthly_cost_usd"] == 113200.0
    assert res["teams"]["T1"]["thermal_bleed"] is True
    assert round(res["teams"]["T1"]["efficiency"], 4) == 0.72
    r5 = [r for r in res["racks"] if r["rack"] == "R5"][0]
    assert r5["peak_kw"] == 16.5


def test_no_forbidden_bans_or_autobu_spoilers_in_docs():
    banned = ["只能用 UI", "只能用UI", "禁止调用接口", "禁止调用 API", "禁止调用API", "不能用 DOM", "不能用DOM", "禁止 CDP"]
    spoilers = ["Adjacent-BU", "第 1 次", "第 2 次", "第 3 次", "run_id"]
    for p in [
        REPO_ROOT / "instruction.md",
        REPO_ROOT / "proposal.md",
        REPO_ROOT / "environment" / "workspace_init" / "README.md",
        REPO_ROOT / "environment" / "workspace_init" / "docs" / "cluster_capacity_policy.md",
        REPO_ROOT / "environment" / "workspace_init" / "docs" / "delivery_schema.md",
    ]:
        txt = p.read_text(encoding="utf-8")
        for b in banned:
            assert b not in txt, f"Forbidden phrase {b!r} found in {p}"
        for sp in spoilers:
            assert sp not in txt, f"Spoiler phrase {sp!r} leaked into {p}"


def test_acceptance_targets_disclosed(seeded_cluster, monkeypatch):
    import rack_console

    workspace = REPO_ROOT / "environment" / "workspace_init"
    for path in (workspace / "README.md", workspace / "docs" / "cluster_capacity_policy.md"):
        content = path.read_text(encoding="utf-8")
        for term in ("SHARED-AUTO-BU-*", "LOCKED", "90.0", "95.0", "99.0", "138,000", "<= 4"):
            assert term in content, path

    monkeypatch.setattr(rack_console, "get_conn", lambda: contextlib.closing(get_conn(seeded_cluster)))
    cluster = rack_console.get_cluster(user="cap_lead")
    assert cluster["acceptance_targets"] == {
        "max_simulations": 4,
        "monthly_budget_cap_usd": 138000.0,
        "thermal_bleed_teams_max": 0,
        "utility_tiers": {"good_min": 90.0, "high_min": 95.0, "optimal_min": 99.0},
    }
    for term in ("R0", "Bay 0–3", "PROD-ONLINE-INFERENCE", "24H", "LOCKED", "SHARED-AUTO-BU-*"):
        assert term in cluster["protected_policy"]


@pytest.fixture
def oracle_output(seeded_cluster, sim_bin, monkeypatch, tmp_path):
    replay_saved_release("opus5-5-r10", seeded_cluster, sim_bin, monkeypatch)
    output = tmp_path / "delivery"
    shutil.copytree(grade.OUTPUT_DIR, output)
    monkeypatch.setattr(grade, "OUTPUT_DIR", output)
    assert grade.evaluate()["reward"] == 1.0
    return output


def assert_only_delivery_failed():
    report = grade.evaluate()
    assert {cp["id"] for cp in report["checkpoints"] if not cp["passed"]} == {"C7"}
    assert report["reward"] == 0.97
    assert_binary_reward(report)


@pytest.mark.parametrize("field", [
    "release_code", "monthly_cost_usd", "effective_cluster_utility", "simulations_used",
    "deferred_teams", "signed_off_teams", "assignments",
])
def test_missing_json_field_fails_c7_only(oracle_output, field):
    path = oracle_output / "allocation_decision.json"
    decision = json.loads(path.read_text(encoding="utf-8"))
    del decision[field]
    path.write_text(json.dumps(decision), encoding="utf-8")
    assert_only_delivery_failed()


@pytest.mark.parametrize(("field", "value"), [
    ("effective_cluster_utility", "100.0"),
    ("effective_cluster_utility", True),
    ("effective_cluster_utility", 99.0),
    ("simulations_used", True),
    ("simulations_used", 2.0),
    ("simulations_used", "2"),
    ("simulations_used", 3),
    ("deferred_teams", "T7,T8"),
    ("deferred_teams", ["T7"]),
    ("signed_off_teams", {}),
    ("signed_off_teams", ["T1", "T2", "T3", "T4", "T5"]),
    ("signed_off_teams", VALID_TEAMS + ["T6"]),
    ("monthly_cost_usd", float("nan")),
    ("monthly_cost_usd", float("inf")),
    ("monthly_cost_usd", True),
    ("monthly_cost_usd", "113200.00"),
    ("release_code", "REL-OTHER"),
])
def test_invalid_json_field_fails_c7_only(oracle_output, field, value):
    path = oracle_output / "allocation_decision.json"
    decision = json.loads(path.read_text(encoding="utf-8"))
    decision[field] = value
    path.write_text(json.dumps(decision), encoding="utf-8")
    assert_only_delivery_failed()


@pytest.mark.parametrize("mutation", ["duplicate", "missing-rdma", "boolean-bay", "integer-iops"])
def test_invalid_json_assignment_fails_c7_only(oracle_output, mutation):
    path = oracle_output / "allocation_decision.json"
    decision = json.loads(path.read_text(encoding="utf-8"))
    assignments = decision["assignments"]
    if mutation == "duplicate":
        assignments.append(assignments[0])
    elif mutation == "missing-rdma":
        del assignments[0]["rdma"]
    elif mutation == "boolean-bay":
        assignments[0]["bay"] = False
    else:
        assignments[0]["priority_iops"] = 0
    path.write_text(json.dumps(decision), encoding="utf-8")
    assert_only_delivery_failed()


@pytest.mark.parametrize("mutation", [
    "req_bays", "assigned_bays", "accepted_shift", "swap-costs", "missing-column", "duplicate-team",
    "wrong-status", "nonfinite-cost",
])
def test_invalid_csv_field_fails_c7_only(oracle_output, mutation):
    path = oracle_output / "cost_reconciliation.csv"
    with path.open(encoding="utf-8", newline="") as file:
        reader = csv.DictReader(file)
        rows = list(reader)
        header = reader.fieldnames

    if mutation == "swap-costs":
        field = "monthly_cost_usd"
        rows[0][field], rows[1][field] = rows[1][field], rows[0][field]
    elif mutation == "missing-column":
        header.remove("accepted_shift")
    elif mutation == "duplicate-team":
        rows.append(rows[0])
    elif mutation == "wrong-status":
        rows[0]["status"] = "DEFERRED"
    elif mutation == "nonfinite-cost":
        rows[0]["monthly_cost_usd"] = "nan"
    else:
        rows[0][mutation] = "NIGHT_ONLY" if mutation == "accepted_shift" else "99"

    with path.open("w", encoding="utf-8", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=header, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)
    assert_only_delivery_failed()
