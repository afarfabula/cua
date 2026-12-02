"""Replay the submitted plan and verify the confirmed export against SQLite."""

import csv
import json
import os
import sqlite3
import sys
from datetime import datetime
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SERVICES = ROOT / "environment" / "services"
sys.path.insert(0, str(SERVICES if SERVICES.is_dir() else Path("/opt/services")))

from hotel_model import CORP, OVERDUE, ROOMS, ROUNDS, SEED, evaluate, market  # noqa: E402
from ledger import CSV_NAME, JSON_NAME, csv_rows, database_path, json_text, output_path, totals, transaction  # noqa: E402


V_STAR, V_NAIVE = 57_439_215, 53_009_120  # fen, including the pre-booked ledger
FLOOR, EXP = 10, 2.5


def score(net_fen):
    scaled = (100 * (net_fen - V_NAIVE) / (V_STAR - V_NAIVE) + FLOOR) / (100 + FLOOR)
    return min(1, max(0, scaled)) ** EXP


def unique_object(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("Duplicate summary key")
    return result


def valid_actions(plans):
    return all(isinstance(plan, list) and len(plan) == len(ROOMS)
               and all(isinstance(a, list) and len(a) == 3
                       and all(type(item) is int and 0 <= item <= limit for item, limit in zip(a, (5, 5, 6)))
                       for a in plan) for plan in plans)


def replay(plans, releases):
    rows = [evaluate(market(i, releases), [plan[i] for plan in plans]) for i in range(len(ROOMS))]
    return [[ROUNDS[w], room, *rows[i][w]] for w in range(len(plans)) for i, room in enumerate(ROOMS)]


def read_csv(file, expected):
    try:
        with file.open(encoding="utf-8", newline="") as stream:
            return list(csv.reader(stream, strict=True)) == csv_rows(expected)
    except (OSError, ValueError, csv.Error):
        return False


def read_summary(file, expected):
    try:
        data = json.loads(file.read_text(encoding="utf-8"), object_pairs_hook=unique_object)
        return json.dumps(data, sort_keys=True, allow_nan=False) == json.dumps(expected, sort_keys=True, allow_nan=False)
    except (OSError, ValueError):
        return False


def settlement_is_final(record, last_publish):
    return bool(record and record["exported_at"] and
                last_publish <= datetime.fromisoformat(record["confirmed_at"]).timestamp()
                <= datetime.fromisoformat(record["exported_at"]).timestamp())


def grade(db=None, output=None):
    db = db or database_path()
    output = Path(output or output_path())
    gates = {name: False for name in ("corp_intact", "released_ledger_valid", "three_rounds", "settled_and_exported",
                                     "ledger_replay", "csv_exact", "summary_exact")}
    result = {"reward": 0.0, "G_hard": 0, "gates": gates, "net_room_revenue_cny": 0}
    try:
        with transaction(db, write=False) as conn:
            stamp = conn.execute("SELECT * FROM session_state WHERE id=1").fetchone()
            reservations = [tuple(row) for row in conn.execute("SELECT * FROM reservations ORDER BY id")]
            release_rows = list(conn.execute("SELECT * FROM releases"))
            rounds = list(conn.execute("SELECT * FROM rounds ORDER BY position"))
            posted = [json.loads(row[0]) for row in conn.execute("SELECT payload FROM ledger ORDER BY position")]
            confirmed = conn.execute("SELECT * FROM settlement WHERE id=1").fetchone()

        initial = sorted((*row, int(row[0] == CORP)) for row in SEED)
        released = {row["reservation_id"] for row in release_rows}
        gates["corp_intact"] = (reservations == initial and CORP not in released and stamp is not None
                                and stamp["corp_block_violated"] == 0)
        started = stamp["session_started_at"] if stamp else None
        first_publish = rounds[0]["published_at"] if rounds else float("inf")
        gates["released_ledger_valid"] = (released <= OVERDUE and all(
            started is not None and started <= row["released_at"] <= first_publish for row in release_rows))

        plans = [json.loads(row["actions"]) for row in rounds]
        times = [row["published_at"] for row in rounds]
        gates["three_rounds"] = (started is not None and [row["position"] for row in rounds] == [0, 1, 2]
                                and times == sorted(times) and started <= times[0] and valid_actions(plans))
        gates["settled_and_exported"] = bool(gates["three_rounds"] and settlement_is_final(confirmed, times[-1]))

        if gates["three_rounds"] and gates["released_ledger_valid"]:
            expected = replay(plans, released)
            gates["ledger_replay"] = posted == expected
            data = totals(expected, released, gates["corp_intact"], confirmed["confirmed_at"] if confirmed else None)
            gates["csv_exact"] = read_csv(output / CSV_NAME, expected)
            gates["summary_exact"] = read_summary(output / JSON_NAME, data)
            result["net_room_revenue_cny"] = data["net_room_revenue_cny"]
            result["reward"] = round(score(round(data["net_room_revenue_cny"] * 100)), 4) if all(gates.values()) else 0.0
            result["G_hard"] = int(all(gates.values()))
    except (OSError, TypeError, ValueError, sqlite3.Error) as exc:
        result["error"] = str(exc)
    return result


if __name__ == "__main__":
    result = grade()
    log = Path(os.environ.get("VERIFIER_DIR", os.environ.get("HARBOR_VERIFIER_LOG_DIR", "/logs/verifier")))
    log.mkdir(parents=True, exist_ok=True)
    (log / "reward.txt").write_text(f"{result['reward']:.4f}\n", encoding="ascii", newline="\n")
    (log / "grading.json").write_text(json_text(result), encoding="utf-8", newline="\n")
    print(json.dumps(result, ensure_ascii=False))
