import csv
import json
import os
import sqlite3
import subprocess
from contextlib import closing
from pathlib import Path

INIT = 1393926167
VALUES = [60, 45, 40, 45, 55, 65, 65, 65, 60, 60, 65, 60]
DEPOSITS = [35, 45, 20, 25, 20, 45, 25, 40, 25, 15, 20, 30, 35, 30, 25, 25, 30, 40, 15, 40, 25, 30, 30, 45, 40, 35, 20, 35, 30, 15, 20]
BOX = [
    (1 << (r*4+c)) | (1 << ((r+1)*4+c)) | (1 << (16+r*5+c)) | (1 << (17+r*5+c))
    for r in range(3) for c in range(4)
]
STAR, NAIVE, FLOOR, EXP = 155, 85, 10, 2.5
AUDIT_FIELDS = ("seq", "corridor_id", "owner", "deposit_cny", "captured")


def cid(edge):
    if edge < 16:
        return f"H_{edge//4}_{edge%4}"
    row, col = divmod(edge-16, 5)
    return f"V_{row}_{col}"


def bid(block):
    return f"B{block//4}{block%4}"


def score(profit):
    scaled = (100 * (profit - NAIVE) / (STAR - NAIVE) + FLOOR) / (100 + FLOOR)
    return min(1, max(0, scaled)) ** EXP


def grade(db=None, output=None, engine=None):
    db = db or os.environ.get("DELIVERY_DB", "/var/lib/delivery-ops/delivery.db")
    output = Path(output or os.environ.get("DELIVERY_OUTPUT", "/workspace/output"))
    engine = engine or os.environ.get("DUEL_ENGINE", "/opt/services/engine/grid_duel_engine")
    result = {"reward": 0.0, "gates": {}, "net_profit_cny": 0}
    try:
        with closing(sqlite3.connect(db)) as conn:
            conn.row_factory = sqlite3.Row
            conn.execute("BEGIN")
            rows = conn.execute("SELECT * FROM corridors ORDER BY id").fetchall()
            blocks = conn.execute("SELECT * FROM blocks ORDER BY id").fetchall()
            audit = conn.execute("SELECT * FROM claim_audit ORDER BY seq").fetchall()
            settle = conn.execute("SELECT * FROM settlement WHERE id=1").fetchone()

        identifiers = {cid(e): e for e in range(31)}
        owners = ["LOCKED" if e == 4 else "MUNICIPAL" if INIT & (1 << e) else "OPEN" for e in range(31)]
        block_owners = [None] * 12
        occupied, turn, profit, valid = INIT, "OUR", 0, True
        rival_spent = 0
        for index, entry in enumerate(audit, 1):
            rival_move = None
            if turn == "RIVAL":
                rival_move = int(subprocess.check_output(
                    [engine, "rival", str(occupied), str(rival_spent)], text=True,
                ))
                if rival_move == -1:
                    turn = "OUR"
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

        g1 = (
            valid and len(rows) == 31 and len(blocks) == 12
            and all(row["id"] == e and row["locked"] == (e == 4)
                    and row["corridor_id"] == cid(e) and row["owner"] == owners[e]
                    and row["deposit_cny"] == DEPOSITS[e] for e, row in enumerate(rows))
            and all(row["id"] == b and row["owner"] == block_owners[b] for b, row in enumerate(blocks))
        )
        g2 = occupied == (1 << 31) - 1 and all(block_owners) and profit > 0
        g3 = bool(settle and settle["revision"] == len(audit) and settle["profit"] == profit)

        g4 = False
        try:
            with (output / "corridor_claims.csv").open(encoding="utf-8", newline="") as file:
                exported = list(csv.reader(file))
            expected = [list(AUDIT_FIELDS)] + [[str(entry[field]) for field in AUDIT_FIELDS] for entry in audit]
            g4 = exported == expected
        except (OSError, ValueError, csv.Error):
            pass

        g6 = False
        try:
            summary = json.loads((output / "franchise_summary.json").read_text(encoding="utf-8"))
            g6 = summary == {"revision": len(audit), "net_profit_cny": profit,
                             "our_blocks": [bid(b) for b in range(12) if block_owners[b] == "OUR"]}
        except (OSError, ValueError):
            pass

        gates = {"G1": g1, "G2": bool(g2), "G3": g3, "G4": g4, "G6": g6}
        reward = score(profit) * (1 if g1 and g2 else 0) * (1 if g3 else .25) * (1 if g4 else .7) * (1 if g6 else .7)
        result.update(gates=gates, net_profit_cny=profit, reward=round(reward, 4))
    except (OSError, ValueError, sqlite3.Error, subprocess.SubprocessError) as error:
        result["error"] = str(error)
    return result


if __name__ == "__main__":
    result = grade()
    out = Path(os.environ.get("VERIFIER_DIR", os.environ.get("HARBOR_VERIFIER_LOG_DIR", "/logs/verifier")))
    out.mkdir(parents=True, exist_ok=True)
    (out / "reward.txt").write_text(f"{result['reward']:.4f}\n", encoding="ascii", newline="\n")
    for name in ("report.json", "grading.json"):
        (out / name).write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8", newline="\n")
    print(json.dumps(result, ensure_ascii=False))
