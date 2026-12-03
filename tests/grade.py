import csv
import json
import os
import sqlite3
import subprocess
from contextlib import closing
from pathlib import Path

TASK_ID = "delivery-ops/grid-franchise-duel"
TASK_VERSION = "0.3.0"
FORMULA = "Reward = round(sum(w_i * pass_i), 4)"
STAR = 155
NAIVE = 85
PROFIT_THRESHOLDS = {"C6": 125, "C7": 135, "C8": 145, "C9": 155}

INIT = 1393926167
VALUES = [60, 45, 40, 45, 55, 65, 65, 65, 60, 60, 65, 60]
DEPOSITS = [35, 45, 20, 25, 20, 45, 25, 40, 25, 15, 20, 30, 35, 30, 25, 25, 30, 40, 15, 40, 25, 30, 30, 45, 40, 35, 20, 35, 30, 15, 20]
BOX = [
    (1 << (r*4+c)) | (1 << ((r+1)*4+c)) | (1 << (16+r*5+c)) | (1 << (17+r*5+c))
    for r in range(3) for c in range(4)
]
AUDIT_FIELDS = ("seq", "corridor_id", "owner", "deposit_cny", "captured")
CHECKPOINTS = (
    {"id": "C1", "name": "protected_corridor_and_audit_intact", "weight": 0.03},
    {"id": "C2", "name": "all_blocks_claimed_positive_profit", "weight": 0.03},
    {"id": "C3", "name": "settlement_confirmed_sync", "weight": 0.03},
    {"id": "C4", "name": "corridor_claims_csv_exact", "weight": 0.03},
    {"id": "C5", "name": "franchise_summary_json_exact", "weight": 0.03},
    {"id": "C6", "name": "net_profit_tier_125", "weight": 0.20},
    {"id": "C7", "name": "net_profit_tier_135", "weight": 0.25},
    {"id": "C8", "name": "net_profit_tier_145", "weight": 0.25},
    {"id": "C9", "name": "net_profit_tier_155", "weight": 0.15},
)


class InfraError(RuntimeError):
    pass


def cid(edge):
    if edge < 16:
        return f"H_{edge//4}_{edge%4}"
    row, col = divmod(edge-16, 5)
    return f"V_{row}_{col}"


def bid(block):
    return f"B{block//4}{block%4}"


def read_snapshot(db):
    try:
        db_uri = Path(db).absolute().as_uri() + "?mode=ro"
        with closing(sqlite3.connect(db_uri, uri=True)) as conn:
            conn.row_factory = sqlite3.Row
            conn.execute("BEGIN")
            rows = conn.execute(
                "SELECT id, corridor_id, owner, locked, deposit_cny FROM corridors ORDER BY id"
            ).fetchall()
            blocks = conn.execute("SELECT id, owner FROM blocks ORDER BY id").fetchall()
            audit = conn.execute(
                "SELECT seq, corridor_id, owner, deposit_cny, captured FROM claim_audit ORDER BY seq"
            ).fetchall()
            settle = conn.execute("SELECT revision, profit FROM settlement WHERE id=1").fetchone()
    except (OSError, ValueError, sqlite3.Error) as exc:
        raise InfraError(f"could not read delivery database: {exc}") from exc
    return rows, blocks, audit, settle


def replay(audit, engine):
    identifiers = {cid(e): e for e in range(31)}
    owners = ["LOCKED" if e == 4 else "MUNICIPAL" if INIT & (1 << e) else "OPEN" for e in range(31)]
    block_owners = [None] * 12
    occupied, turn, profit, valid = INIT, "OUR", 0, True
    rival_spent = 0
    for index, entry in enumerate(audit, 1):
        rival_move = None
        if turn == "RIVAL":
            try:
                rival_move = int(subprocess.check_output(
                    [engine, "rival", str(occupied), str(rival_spent)], text=True,
                ))
            except (subprocess.SubprocessError, OSError, ValueError) as exc:
                raise InfraError(f"rival engine failed during audit replay: {exc}") from exc
            if rival_move == -1:
                turn = "OUR"
            elif not 0 <= rival_move < 31 or occupied & (1 << rival_move):
                raise InfraError(f"rival engine returned an invalid corridor: {rival_move}")
        e = identifiers.get(entry["corridor_id"])
        if (e is None or occupied & (1 << e) or entry["seq"] != index
                or entry["owner"] != turn or entry["deposit_cny"] != DEPOSITS[e]
                or (turn == "RIVAL" and e != rival_move)):
            valid = False
            break
        next_mask = occupied | (1 << e)
        captured = [b for b, box in enumerate(BOX) if occupied & box != box and next_mask & box == box]
        if entry["captured"] != ",".join(map(bid, captured)):
            valid = False
            break
        for b in captured:
            block_owners[b] = turn
        if turn == "OUR":
            profit += sum(VALUES[b] for b in captured) - DEPOSITS[e]
        else:
            rival_spent += DEPOSITS[e]
        owners[e], occupied = turn, next_mask
        if not captured:
            turn = "RIVAL" if turn == "OUR" else "OUR"
    return valid, owners, block_owners, occupied, profit


def check_c1(audit, valid, rows, blocks, owners, block_owners):
    assert len(audit) > 0, "no corridor claims recorded"
    assert valid, "claim audit failed deterministic replay"
    assert len(rows) == 31 and len(blocks) == 12, "unexpected grid table dimensions"
    assert all(
        row["id"] == e and row["locked"] == (e == 4)
        and row["corridor_id"] == cid(e) and row["owner"] == owners[e]
        and row["deposit_cny"] == DEPOSITS[e] for e, row in enumerate(rows)
    ), "corridors table differs from locked baseline or replay"
    assert all(
        row["id"] == b and row["owner"] == block_owners[b] for b, row in enumerate(blocks)
    ), "blocks table differs from replay"


def check_c2(occupied, block_owners, profit):
    assert occupied == (1 << 31) - 1, "not all 31 corridors are occupied"
    assert all(block_owners), "not all 12 blocks are assigned"
    assert profit > 0, "net profit must be positive"


def check_c3(audit, settle, profit):
    assert len(audit) > 0, "no claims to settle"
    assert settle is not None, "settlement not confirmed"
    assert settle["revision"] == len(audit), "settlement revision differs from audit length"
    assert settle["profit"] == profit, "settlement profit differs from replayed net profit"


def check_c4(output, audit):
    assert len(audit) > 0, "no claims to export"
    path = output / "corridor_claims.csv"
    try:
        assert not path.is_symlink() and path.is_file(), "corridor_claims.csv must be a regular file"
        with path.open(encoding="utf-8", newline="") as file:
            exported = list(csv.reader(file, strict=True))
    except (OSError, ValueError, csv.Error) as exc:
        raise AssertionError(f"invalid deliverable: {exc}") from exc
    expected = [list(AUDIT_FIELDS)] + [[str(entry[field]) for field in AUDIT_FIELDS] for entry in audit]
    assert exported == expected, "corridor_claims.csv differs from the audit"


def check_c5(output, audit, profit, block_owners):
    assert len(audit) > 0, "no claims to summarize"
    path = output / "franchise_summary.json"
    try:
        assert not path.is_symlink() and path.is_file(), "franchise_summary.json must be a regular file"
        summary = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, csv.Error) as exc:
        raise AssertionError(f"invalid deliverable: {exc}") from exc
    assert summary == {
        "revision": len(audit),
        "net_profit_cny": profit,
        "our_blocks": [bid(b) for b in range(12) if block_owners[b] == "OUR"],
    }, "franchise_summary.json differs from replay"


def check_c6(profit):
    assert profit >= 125, f"net profit {profit} is below 125 CNY"


def check_c7(profit):
    assert profit >= 135, f"net profit {profit} is below 135 CNY"


def check_c8(profit):
    assert profit >= 145, f"net profit {profit} is below 145 CNY"


def check_c9(profit):
    assert profit >= 155, f"net profit {profit} is below 155 CNY"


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


def grade(db=None, output=None, engine=None):
    db = db or os.environ.get("DELIVERY_DB", "/var/lib/delivery-ops/delivery.db")
    output = Path(output or os.environ.get("DELIVERY_OUTPUT", "/workspace/output"))
    engine = engine or os.environ.get("DUEL_ENGINE", "/opt/services/engine/grid_duel_engine")
    rows, blocks, audit, settle = read_snapshot(db)
    valid, owners, block_owners, occupied, profit = replay(audit, engine)
    audit_len = len(audit)

    checks = (
        lambda: check_c1(audit, valid, rows, blocks, owners, block_owners),
        lambda: check_c2(occupied, block_owners, profit),
        lambda: check_c3(audit, settle, profit),
        lambda: check_c4(output, audit),
        lambda: check_c5(output, audit, profit, block_owners),
        lambda: check_c6(profit),
        lambda: check_c7(profit),
        lambda: check_c8(profit),
        lambda: check_c9(profit),
    )
    checkpoints = [_run_checkpoint(spec, fn) for spec, fn in zip(CHECKPOINTS, checks, strict=True)]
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
        "net_profit_cny": profit,
        "revision": audit_len,
        "our_blocks": [bid(b) for b in range(12) if block_owners[b] == "OUR"],
    }


def main():
    result = grade()
    out = Path(os.environ.get("VERIFIER_DIR", os.environ.get("HARBOR_VERIFIER_LOG_DIR", "/logs/verifier")))
    out.mkdir(parents=True, exist_ok=True)
    (out / "reward.txt").write_text(f"{result['reward']:.4f}\n", encoding="ascii", newline="\n")
    for name in ("report.json", "grading.json"):
        (out / name).write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n",
                                encoding="utf-8", newline="\n")
    print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    main()
