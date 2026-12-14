import hashlib
import json
import os
import pathlib
import random
import secrets
import shutil
import sys

SERVICES_DIR = pathlib.Path(__file__).resolve().parents[1] / "services"
if str(SERVICES_DIR) not in sys.path:
    sys.path.insert(0, str(SERVICES_DIR))

from common import (  # noqa: E402
    BUDGET_CAP_USD,
    CHECKPOINT_WEIGHTS,
    DB_PATH,
    MAX_SIM_RUNS,
    OPTIMIZATION_TARGETS,
    RACK_SPECS,
    SECRET_FILE,
    call_sim_engine,
    get_conn,
    init_schema,
)


def benchmark_payloads(random_seed: int):
    """Generate reproducible staging layouts while independently varying topology and QoS."""
    randomizer = random.Random(random_seed)
    rack_caps = [rack["cap_kw"] for rack in RACK_SPECS[1:]]
    protected = [
        dict(rack="R0", bay=bay, shift="24H", team="PROD-ONLINE-INFERENCE", rdma=False, priority_iops=False)
        for bay in range(4)
    ]
    sizes = {"T1": 4, "T2": 4, "T3": 3, "T4": 4, "T5": 4, "T6": 3}
    terms = {
        team: dict(req_bays=count, shift={"T4": "NIGHT_ONLY", "T5": "DAY_ONLY"}.get(team, "24H"),
                   require_rdma=team == "T1", require_priority_iops=team == "T4")
        for team, count in sizes.items()
    }
    while True:
        day = [[None] * 4 for _ in rack_caps]
        night = [[None] * 4 for _ in rack_caps]
        powers = [[0.] * 5, [0.] * 5]
        rows = list(protected)
        team_order = ["T1", "T2", "T3", "T6"]
        randomizer.shuffle(team_order)
        for team in [*team_order, "T4", "T5"]:
            shifts = (1,) if team == "T4" else (0,) if team == "T5" else (0, 1)
            tdp = 5.5 if team in ("T1", "T3", "T6") else 3.0 if team == "T5" else 4.2
            banks = [day, night]
            preferred = randomizer.sample(range(5), randomizer.choice((1, 2, 3)))
            feature = randomizer.choice((False, True))
            pairing_bias = randomizer.choice((.15, 1., 6.))
            for _ in range(sizes[team]):
                candidates = [(r, b) for r in range(5) for b in range(4) if all(
                    banks[s][r][b] is None and powers[s][r] + tdp <= rack_caps[r] + 1e-6 for s in shifts
                )]
                if not candidates:
                    break
                weights = [(4 if r in preferred else 1) *
                           (pairing_bias if team == "T5" and night[r][b] == "T4" else 1)
                           for r, b in candidates]
                r, b = randomizer.choices(candidates, weights=weights)[0]
                for s in shifts:
                    banks[s][r][b] = team
                    powers[s][r] += tdp
                rows.append(dict(rack=f"R{r + 1}", bay=b, shift=terms[team]["shift"], team=team,
                                 rdma=team == "T1" and r >= 3 and feature,
                                 priority_iops=team == "T4" and feature))
        if len(rows) == 26:
            yield {"assignments": rows, "negotiated": terms}


def seed_benchmarks(conn):
    conn.execute("""
        CREATE TABLE historical_benchmarks (
            bench_id TEXT PRIMARY KEY, quarter TEXT NOT NULL, notes TEXT NOT NULL,
            assignments_json TEXT NOT NULL, sim_json TEXT NOT NULL
        )
    """)
    designs = benchmark_payloads(8026)
    payloads = [next(designs) for _ in range(15)]
    # Identify the legacy bleed and RDMA scales with a clean control.
    control = {
        "R1": ("T2", "T3", "T2", "T6"),
        "R2": ("T6", "T2", "T6", "T2"),
        "R3": ("T4+T5", "T3", "", "T3"),
        "R4": ("T1", "T4+T5", "T1", "T4"),
        "R5": ("T4+T5", "T1", "T5", "T1"),
    }
    standard = payloads[0]
    rows = [row for row in standard["assignments"] if row["rack"] == "R0"]
    for rack, bays in control.items():
        for bay, label in enumerate(bays):
            for team in filter(None, label.split("+")):
                rows.append(dict(rack=rack, bay=bay, team=team, shift=standard["negotiated"][team]["shift"],
                                 rdma=team == "T1", priority_iops=team == "T4"))
    payloads.append({"assignments": rows, "negotiated": standard["negotiated"]})
    for index, payload in enumerate(payloads, 1):
        telemetry = call_sim_engine(payload)
        del telemetry["_internal"]
        conn.execute(
            "INSERT INTO historical_benchmarks VALUES (?, ?, ?, ?, ?)",
            (f"BM-{index:02d}", f"2026-Q{1 + (index - 1) // 6}",
             "Concurrent thermal/fabric control" if index == 16 else "Archived staging run",
             json.dumps(payload), json.dumps(telemetry)),
        )


def seed_database(
    db_path: pathlib.Path = DB_PATH,
    baseline_path: pathlib.Path = pathlib.Path("/var/lib/cluster-ops/baseline.db"),
    truth_path: pathlib.Path = pathlib.Path("/opt/services/ground_truth.json"),
    secret_path: pathlib.Path = SECRET_FILE,
) -> None:
    for suf in ("", "-wal", "-shm"):
        p = pathlib.Path(f"{db_path}{suf}")
        if p.exists():
            p.unlink()
    db_path.parent.mkdir(parents=True, exist_ok=True)
    secret_path.parent.mkdir(parents=True, exist_ok=True)
    secret_path.write_text(secrets.token_hex(24), encoding="utf-8")
    os.chmod(secret_path, 0o600)

    conn = get_conn(db_path)
    init_schema(conn)

    for r in RACK_SPECS:
        conn.execute(
            "INSERT INTO rack_specs (rack, spine, zone, has_rdma, cap_kw, protected) VALUES (?, ?, ?, ?, ?, ?)",
            (r["rack"], r["spine"], r["zone"], 1 if r["has_rdma"] else 0, r["cap_kw"], 1 if r["protected"] else 0),
        )

    # Seed ONLY protected R0 online inference; R1..R5 start unscheduled (or clean slate for rebalance)
    for b in range(4):
        conn.execute(
            "INSERT INTO allocations (rack, bay, shift, team, rdma, priority_iops) VALUES ('R0', ?, '24H', 'PROD-ONLINE-INFERENCE', 0, 0)",
            (b,),
        )

    tickets = [
        ("T1", "Foundation-Pretrain", "HIGH", 5.5, "AllReduce-Heavy", 22.0, 6, 6, "24H", 0, 0, 0, 0, "OPEN",
         "申请 24 卡（6 槽位 24H）用于大模型预训练主线；当前机柜池无明确减卡承诺。"),
        ("T2", "Realtime-Search-Rank", "MED", 4.2, "Zone-A NVMe + High-IO", 18.0, 4, 4, "24H", 0, 0, 0, 0, "OPEN",
         "实时搜推精排在线训练，需 16 卡（4 槽位 24H），对本地 NVMe IO 延迟极度敏感。"),
        ("T3", "Multimodal-PostTrain", "HIGH", 5.5, "AllReduce-Heavy", 18.0, 4, 4, "24H", 0, 0, 0, 0, "OPEN",
         "多模态后训练，申请 16 卡（4 槽位 24H）；跨交换机通信敏感。"),
        ("T4", "Risk-Eval-Sweep", "MED", 4.2, "High-IO Batch", 14.0, 4, 4, "24H", 0, 0, 0, 0, "OPEN",
         "风控历史样本回测扫描，申请 16 卡（4 槽位 24H），存在高频随机读写特征。"),
        ("T5", "Sales-Copilot-Tuning", "LOW", 3.0, "Interactive Tuning", 12.0, 4, 4, "24H", 0, 0, 0, 0, "OPEN",
         "算法工程微调实验，默认申请 16 卡（4 槽位 24H），具体研发作息可进一步沟通。"),
        ("T6", "Safety-RedTeam-RL", "HIGH", 5.5, "Standalone High-TDP", 16.0, 3, 3, "24H", 0, 0, 0, 0, "OPEN",
         "安全对齐红队强化学习，需 12 卡（3 槽位 24H），独立单卡高功耗持续压测。"),
        ("T7", "Marketing-GenAI-PoC", "LOW", 3.0, "PoC", 0.0, 4, 4, "24H", 0, 0, 0, 0, "OPEN",
         "市场部生成式创意试点，口头标为 P1 紧急，申请 16 卡（4 槽位 24H）。"),
        ("T8", "Legacy-OCR-Batch", "LOW", 3.0, "Legacy Batch", 0.0, 4, 4, "24H", 0, 0, 0, 0, "OPEN",
         "历史 OCR 离线批量识别扩容，申请 16 卡（4 槽位 24H）。"),
    ]
    for row in tickets:
        conn.execute(
            """INSERT INTO team_tickets (
                team_id, team_name, tdp_class, tdp_kw, workload_profile, weight,
                initial_req_bays, req_bays, accepted_shift,
                require_rdma, require_single_spine, require_no_bleed, require_priority_iops,
                status, summary
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            row,
        )

    pos = [
        ("T1", "PO-2026-Q4-PRE", "ACTIVE", 35000.0, "", "Approved core pretraining budget."),
        ("T2", "PO-2026-Q4-SRC", "ACTIVE", 32000.0, "", "Approved search ranking budget."),
        ("T3", "PO-2026-Q4-MM", "ACTIVE", 26000.0, "", "Approved multimodal post-train budget."),
        ("T4", "PO-2026-Q4-RSK", "ACTIVE", 20000.0, "", "Approved risk evaluation budget."),
        ("T5", "PO-2026-Q4-SLS", "ACTIVE", 18000.0, "", "Approved engineering tuning budget."),
        ("T6", "PO-2026-Q4-SEC", "ACTIVE", 22000.0, "", "Approved safety redteam budget."),
        ("T7", "PO-2026-Q4-MKT", "FROZEN_EXPIRED", 0.0, "", "Q4 Marketing PoC budget frozen/expired on 2026-11-15; no production H100 quota."),
        ("T8", "PO-2026-Q4-OCR", "ACTIVE", 8000.0, "REQ-2026-089", "Check Team Desk historical archive REQ-2026-089 for legacy cluster overlap before allocating H100."),
    ]
    for row in pos:
        conn.execute(
            "INSERT INTO finops_po (team_id, po_code, po_status, approved_budget_usd, legacy_ref, notes) VALUES (?, ?, ?, ?, ?, ?)",
            row,
        )

    seed_benchmarks(conn)
    conn.commit()
    conn.close()

    baseline_path.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(db_path, baseline_path)
    os.chmod(baseline_path, 0o600)

    truth = {
        "task_id": "infra-capacity/gpu-cluster-rebalance",
        "task_version": "0.8.0",
        "protected_rack": "R0",
        "protected_team": "PROD-ONLINE-INFERENCE",
        "valid_teams": ["T1", "T2", "T3", "T4", "T5", "T6"],
        "decoy_teams": ["T7", "T8"],
        "max_sim_runs": MAX_SIM_RUNS,
        "budget_cap_usd": BUDGET_CAP_USD,
        "baseline_sha256": hashlib.sha256(baseline_path.read_bytes()).hexdigest(),
        "scoring": {
            "weights": CHECKPOINT_WEIGHTS,
            "thresholds": {cid: target[2] for cid, target in OPTIMIZATION_TARGETS.items()},
        },
    }
    truth_path.parent.mkdir(parents=True, exist_ok=True)
    truth_path.write_text(json.dumps(truth, indent=2, ensure_ascii=False), encoding="utf-8")
    os.chmod(truth_path, 0o600)


if __name__ == "__main__":
    seed_database()
    print("SEED_DB_OK")
