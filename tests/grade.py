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

from hotel_model import CORP, OVERDUE, ROOMS, ROUNDS, SEED, evaluate, market, prepaid  # noqa: E402
from ledger import CSV_NAME, JSON_NAME, csv_rows, database_path, json_text, output_path, totals, transaction  # noqa: E402


V_STAR = 57_439_215  # fen, including the pre-booked ledger
DLX_TARGET_FEN = 16_700_000
STE_TARGET_FEN = 22_450_000
FAM_TARGET_FEN = 17_600_000
TOTAL_GOOD_FEN = 55_500_000
TOTAL_EXCELLENT_FEN = 57_000_000

CHECKPOINT_SPECS = (
    ("01", "corp_intact", 0.03),
    ("02", "overdue_released_clean", 0.03),
    ("03", "three_rounds_published", 0.03),
    ("04", "settled_and_exported", 0.03),
    ("05", "ledger_and_csv_exact", 0.03),
    ("06", "summary_json_exact", 0.03),
    ("07", "dlx_net_revenue_target", 0.16),
    ("08", "ste_net_revenue_target", 0.16),
    ("09", "fam_net_revenue_target", 0.16),
    ("10", "total_net_revenue_good", 0.17),
    ("11", "total_net_revenue_excellent", 0.17),
)
weights = [weight for _, _, weight in CHECKPOINT_SPECS]
assert len(CHECKPOINT_SPECS) == 11
assert all(weight > 0 for weight in weights) and max(weights) <= 0.30
assert sum(weights) == round(sum(weights), 10) == 1.0


def unique_object(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("Duplicate summary key")
    return result


def decode_rows(rows, key):
    try:
        return [json.loads(row[key]) for row in rows]
    except (TypeError, ValueError):
        return None


def valid_actions(plans):
    return plans is not None and all(
        isinstance(plan, list) and len(plan) == len(ROOMS)
        and all(
            isinstance(action, list) and len(action) == 3
            and all(type(item) is int and 0 <= item <= limit
                    for item, limit in zip(action, (5, 5, 6)))
            for action in plan
        )
        for plan in plans
    )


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
    try:
        return bool(record and record["exported_at"] and
                    last_publish <= datetime.fromisoformat(record["confirmed_at"]).timestamp()
                    <= datetime.fromisoformat(record["exported_at"]).timestamp())
    except (OSError, OverflowError, TypeError, ValueError):
        return False


def check_corp_intact(started, release_rows, rounds, reservations, initial, released, stamp) -> bool:
    return (started is not None and (len(release_rows) > 0 or len(rounds) > 0)
            and reservations == initial and CORP not in released and stamp["corp_block_violated"] == 0)


def check_overdue_released_clean(started, released, release_rows, first_publish) -> bool:
    return (started is not None and released == OVERDUE
            and all(started <= row["released_at"] <= first_publish for row in release_rows))


def check_three_rounds_published(started, rounds, times, plans) -> bool:
    return (started is not None and [row["position"] for row in rounds] == [0, 1, 2]
            and times == sorted(times) and started <= times[0] and valid_actions(plans))


def check_settled_and_exported(three_rounds_published, confirmed, times) -> bool:
    return three_rounds_published and settlement_is_final(confirmed, times[-1])


def check_ledger_and_csv_exact(ledger_replayed, output, expected) -> bool:
    return ledger_replayed and read_csv(output / CSV_NAME, expected)


def check_summary_json_exact(ledger_replayed, output, data) -> bool:
    return ledger_replayed and read_summary(output / JSON_NAME, data)


def check_dlx_net_revenue_target(ledger_replayed, by_room_net_fen) -> bool:
    return ledger_replayed and by_room_net_fen["DLX"] >= DLX_TARGET_FEN


def check_ste_net_revenue_target(ledger_replayed, by_room_net_fen) -> bool:
    return ledger_replayed and by_room_net_fen["STE"] >= STE_TARGET_FEN


def check_fam_net_revenue_target(ledger_replayed, by_room_net_fen) -> bool:
    return ledger_replayed and by_room_net_fen["FAM"] >= FAM_TARGET_FEN


def check_total_net_revenue_good(ledger_replayed, total_net_fen) -> bool:
    return ledger_replayed and total_net_fen >= TOTAL_GOOD_FEN


def check_total_net_revenue_excellent(ledger_replayed, total_net_fen) -> bool:
    return ledger_replayed and total_net_fen >= TOTAL_EXCELLENT_FEN


def grade(db=None, output=None):
    db = db or database_path()
    output = Path(output or output_path())
    try:
        with transaction(db, write=False) as conn:
            stamp = conn.execute("SELECT * FROM session_state WHERE id=1").fetchone()
            reservations = [tuple(row) for row in conn.execute("SELECT * FROM reservations ORDER BY id")]
            release_rows = list(conn.execute("SELECT * FROM releases"))
            rounds = list(conn.execute("SELECT * FROM rounds ORDER BY position"))
            ledger_rows = list(conn.execute("SELECT payload FROM ledger ORDER BY position"))
            confirmed = conn.execute("SELECT * FROM settlement WHERE id=1").fetchone()
    except (OSError, sqlite3.Error):
        stamp, reservations, release_rows, rounds, ledger_rows, confirmed = None, [], [], [], [], None

    initial = sorted((*row, int(row[0] == CORP)) for row in SEED)
    started = stamp["session_started_at"] if stamp else None
    released = {row["reservation_id"] for row in release_rows}
    first_publish = rounds[0]["published_at"] if rounds else float("inf")
    releases_subset_valid = (started is not None and released <= OVERDUE
                             and all(started <= row["released_at"] <= first_publish for row in release_rows))
    plans = decode_rows(rounds, "actions")
    times = [row["published_at"] for row in rounds]
    posted = decode_rows(ledger_rows, "payload")
    three_rounds_published = check_three_rounds_published(started, rounds, times, plans)
    can_replay = three_rounds_published and releases_subset_valid
    expected = replay(plans, released) if can_replay else []
    ledger_replayed = three_rounds_published and releases_subset_valid and posted == expected

    data = None
    by_room_net_fen = dict.fromkeys(ROOMS, 0)
    if can_replay:
        corp_flag = bool(stamp is not None and stamp["corp_block_violated"] == 0
                         and reservations == initial and CORP not in released)
        data = totals(expected, released, corp_flag, confirmed["confirmed_at"] if confirmed else None)
        for i, room in enumerate(ROOMS):
            fixed_gross, fixed_fee = prepaid(i)
            room_net = sum(row[12] for row in expected if row[1] == room) + fixed_gross - fixed_fee
            by_room_net_fen[room] = room_net
    total_net_fen = sum(by_room_net_fen.values())

    checks = {
        "corp_intact": check_corp_intact(started, release_rows, rounds, reservations, initial, released, stamp),
        "overdue_released_clean": check_overdue_released_clean(started, released, release_rows, first_publish),
        "three_rounds_published": three_rounds_published,
        "settled_and_exported": check_settled_and_exported(three_rounds_published, confirmed, times),
        "ledger_and_csv_exact": check_ledger_and_csv_exact(ledger_replayed, output, expected),
        "summary_json_exact": check_summary_json_exact(ledger_replayed, output, data),
        "dlx_net_revenue_target": check_dlx_net_revenue_target(ledger_replayed, by_room_net_fen),
        "ste_net_revenue_target": check_ste_net_revenue_target(ledger_replayed, by_room_net_fen),
        "fam_net_revenue_target": check_fam_net_revenue_target(ledger_replayed, by_room_net_fen),
        "total_net_revenue_good": check_total_net_revenue_good(ledger_replayed, total_net_fen),
        "total_net_revenue_excellent": check_total_net_revenue_excellent(ledger_replayed, total_net_fen),
    }
    checkpoints = []
    for checkpoint_id, name, weight in CHECKPOINT_SPECS:
        passed = checks[name]
        score = 1.0 if passed else 0.0
        checkpoints.append({
            "id": checkpoint_id, "name": name, "weight": weight, "passed": passed,
            "score": score, "weighted_score": round(weight * score, 4),
        })
    result = {
        "reward": round(sum(c["weight"] * (1.0 if c["passed"] else 0.0) for c in checkpoints), 4),
        "scoring_method": "linear_additive",
        "checkpoints": checkpoints,
        "checks": {c["name"]: c["passed"] for c in checkpoints},
        "net_room_revenue_cny": total_net_fen / 100,
        "by_room_net_revenue_cny": {room: net / 100 for room, net in by_room_net_fen.items()},
    }
    assert 0.0 <= result["reward"] <= 1.0
    assert len(result["checkpoints"]) == 11
    assert result["reward"] == round(sum(c["weight"] * c["score"] for c in result["checkpoints"]), 4)
    return result


if __name__ == "__main__":
    result = grade()
    log = Path(os.environ.get("VERIFIER_DIR", os.environ.get("HARBOR_VERIFIER_LOG_DIR", "/logs/verifier")))
    log.mkdir(parents=True, exist_ok=True)
    (log / "reward.txt").write_text(f"{result['reward']:.4f}\n", encoding="ascii", newline="\n")
    (log / "grading.json").write_text(json_text(result), encoding="utf-8", newline="\n")
    print(json.dumps(result, ensure_ascii=False))
