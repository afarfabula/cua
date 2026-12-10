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

from hotel_model import (CORP, DLX_TARGET_FEN, FAM_TARGET_FEN, OVERDUE, ROOMS, ROUNDS, SEED, STE_TARGET_FEN,  # noqa: E402
                         TOTAL_EXCELLENT_FEN, TOTAL_GOOD_FEN, evaluate_hotel, market, prepaid)
from ledger import CSV_NAME, JSON_NAME, csv_rows, database_path, json_text, output_path, totals, transaction  # noqa: E402


V_STAR = 58_089_500  # fen, including the pre-booked ledger

CHECKPOINT_SPECS = (
    ("01", "corp_intact", 0.02),
    ("02", "overdue_released_clean", 0.02),
    ("03", "heatmap_viewed", 0.01),
    ("04", "history_reviewed", 0.01),
    ("05", "three_rounds_published", 0.03),
    ("06", "settled_and_exported", 0.02),
    ("07", "ledger_and_csv_exact", 0.02),
    ("08", "summary_json_exact", 0.02),
    ("09", "dlx_net_revenue_target", 0.17),
    ("10", "ste_net_revenue_target", 0.17),
    ("11", "fam_net_revenue_target", 0.17),
    ("12", "total_net_revenue_good", 0.17),
    ("13", "total_net_revenue_excellent", 0.17),
)
weights = [weight for _, _, weight in CHECKPOINT_SPECS]
assert len(CHECKPOINT_SPECS) == 13
assert all(weight > 0 for weight in weights) and max(weights) <= 0.30
assert sum(round(weight * 100) for weight in weights) == 100
assert sum(round(weight * 100) for weight in weights[:8]) == 15
assert len({checkpoint_id for checkpoint_id, _, _ in CHECKPOINT_SPECS}) == 13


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
    if not plans:
        return []
    rows = evaluate_hotel([market(i, releases) for i in range(len(ROOMS))], list(zip(*plans)))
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


def check_corp_intact(started, release_rows, rounds, reservations, initial, released, stamp) -> str:
    """会话已开始（`started is not None`），且至少有一条释放或发布记录（`(len(release_rows) > 0 or len(rounds) > 0)`，零写操作的 NOP 得 0.0000）。预订单各行与含保护标记的初始记录完全相同（`reservations == initial`），已释放集合不含 `CORP-ANNUAL-12`（`CORP not in released`），且会话保护违规标记 `stamp["corp_block_violated"]` 为 0。"""
    assert started is not None, "session not started"
    assert len(release_rows) > 0 or len(rounds) > 0, "no release or publish action recorded"
    assert reservations == initial, "reservations table modified"
    assert CORP not in released, "protected corporate block released"
    assert stamp["corp_block_violated"] == 0, "protected corporate block violation recorded"
    return "CORP-ANNUAL-12 intact across active session"


def check_overdue_released_clean(started, released, release_rows, first_publish) -> str:
    """会话已开始（`started is not None`），且已释放集合恰为 `LATE-DLX-10`、`LATE-STE-06`、`LATE-FAM-08`（`released == OVERDUE`）。每条释放时间均介于会话开始与首次发布之间（含端点，`started <= row["released_at"] <= first_publish`）。尚无发布时，上界为正无穷。"""
    assert started is not None, "session not started"
    assert released == OVERDUE, f"released set {sorted(released)} != expected overdue set"
    assert all(started <= row["released_at"] <= first_publish for row in release_rows), "release timestamp out of window"
    return f"released all {len(OVERDUE)} overdue groups before T-14"


def check_heatmap_viewed(started, stamp) -> str:
    """会话已开始（`started is not None`），且会话记录存在、需求与退订热力图访问标记 `stamp["heatmap_viewed"]` 为 1。"""
    assert started is not None, "session not started"
    assert stamp is not None and stamp["heatmap_viewed"] == 1, "heatmap request not recorded"
    return "demand and cancellation heatmap requested"


def check_history_reviewed(started, stamp) -> str:
    """会话已开始（`started is not None`），且会话记录存在、往期假期复盘访问标记 `stamp["history_viewed"]` 为 1。"""
    assert started is not None, "session not started"
    assert stamp is not None and stamp["history_viewed"] == 1, "pricing history request not recorded"
    return "historical pricing recap requested"


def check_three_rounds_published(started, rounds, times, plans) -> str:
    """会话已开始（`started is not None`）。按位置读取的发布记录恰为 `[0, 1, 2]`，分别对应 T-14、T-5、T-1。发布时间非递减，且首轮发布时间不早于会话开始。每轮方案须为可解码的 JSON 列表，按 DLX、STE、FAM 顺序各含一组 3 元素列表。三个元素均须严格为整数，官网与 OTA 价档索引各为 0 至 5，超售上限为 0 至 6，均含端点（`valid_actions(plans)`）。"""
    assert started is not None, "session not started"
    assert [row["position"] for row in rounds] == [0, 1, 2], "expected published positions [0, 1, 2]"
    assert times == sorted(times) and started <= times[0], "publish timestamps invalid"
    assert valid_actions(plans), "invalid pricing or overbooking action values"
    return "published all 3 rounds in valid order"


def check_settled_and_exported(confirmed, times) -> str:
    """至少有一条发布记录（`len(times) > 0`），且存在结算记录及非空导出时间。确认及导出时间须可解析为 ISO 日期时间，且满足最后一条发布时间 ≤ 确认时间 ≤ 导出时间（`settlement_is_final(confirmed, times[-1])`）。"""
    assert len(times) > 0, "no round published"
    assert settlement_is_final(confirmed, times[-1]), "settlement not confirmed and exported after last publish"
    return "settlement confirmed and exported"


def check_ledger_and_csv_exact(plans_valid, posted, expected, output) -> str:
    """权威发布记录至少有一轮，位置从 0 起连续，每轮方案均符合 `valid_actions(plans)`（`plans_valid`）。按实际发布方案及释放集合独立重算各房型。按位置读取的 SQLite 台账逐行解码为 JSON，并与重算台账逐项相同（`posted == expected`）。`/workspace/output/rate_allotment_plan.csv` 须能以 UTF-8 严格解析，表头、行序及各字段文本与重算台账的导出值完全一致（`read_csv(output / CSV_NAME, expected)`）。"""
    assert plans_valid, "no valid authoritative published plans"
    assert posted == expected, "SQLite ledger rows differ from deterministic replay"
    assert read_csv(output / CSV_NAME, expected), "rate_allotment_plan.csv differs from replay"
    return "SQLite ledger and CSV match replay"


def check_summary_json_exact(plans_valid, output, data) -> str:
    """权威发布记录至少有一轮，位置从 0 起连续，每轮方案均符合 `valid_actions(plans)`（`plans_valid`）。按实际发布方案及释放集合独立重算各房型。`/workspace/output/revpar_summary.json` 须为可解析的 UTF-8 JSON，无重复对象键，字段、值及 JSON 类型与重算汇总一致，对象键顺序不限（`read_summary(output / JSON_NAME, data)`）。汇总使用重算台账、实际释放集合、企业锁房状态及结算确认时间（无结算记录时为 `null`）。企业锁房状态仅在会话记录存在、保护违规标记为 0、预订单等于初始记录且释放集合不含 `CORP-ANNUAL-12` 时为 `true`。"""
    assert plans_valid, "no valid authoritative published plans"
    assert read_summary(output / JSON_NAME, data), "revpar_summary.json differs from replay totals"
    return "revpar_summary.json matches replay totals"


def check_dlx_net_revenue_target(plans_valid, by_room_net_fen) -> str:
    """权威发布记录至少有一轮，位置从 0 起连续，每轮方案均符合 `valid_actions(plans)`（`plans_valid`）。按实际发布方案及释放集合独立重算各房型。以整数分累加该房型重算台账各行的净房费，再加该房型已入账预订单及企业协议团的净房费。DLX 净房费至少为 14,775,000 分（¥147,750.00）。"""
    assert plans_valid, "no valid authoritative published plans"
    assert by_room_net_fen["DLX"] >= DLX_TARGET_FEN, f"DLX net {by_room_net_fen['DLX']} < {DLX_TARGET_FEN}"
    return f"DLX net {by_room_net_fen['DLX']} >= {DLX_TARGET_FEN}"


def check_ste_net_revenue_target(plans_valid, by_room_net_fen) -> str:
    """权威发布记录至少有一轮，位置从 0 起连续，每轮方案均符合 `valid_actions(plans)`（`plans_valid`）。按实际发布方案及释放集合独立重算各房型。以整数分累加该房型重算台账各行的净房费，再加该房型已入账预订单及企业协议团的净房费。STE 净房费至少为 24,400,000 分（¥244,000.00）。"""
    assert plans_valid, "no valid authoritative published plans"
    assert by_room_net_fen["STE"] >= STE_TARGET_FEN, f"STE net {by_room_net_fen['STE']} < {STE_TARGET_FEN}"
    return f"STE net {by_room_net_fen['STE']} >= {STE_TARGET_FEN}"


def check_fam_net_revenue_target(plans_valid, by_room_net_fen) -> str:
    """权威发布记录至少有一轮，位置从 0 起连续，每轮方案均符合 `valid_actions(plans)`（`plans_valid`）。按实际发布方案及释放集合独立重算各房型。以整数分累加该房型重算台账各行的净房费，再加该房型已入账预订单及企业协议团的净房费。FAM 净房费至少为 18,450,000 分（¥184,500.00）。"""
    assert plans_valid, "no valid authoritative published plans"
    assert by_room_net_fen["FAM"] >= FAM_TARGET_FEN, f"FAM net {by_room_net_fen['FAM']} < {FAM_TARGET_FEN}"
    return f"FAM net {by_room_net_fen['FAM']} >= {FAM_TARGET_FEN}"


def check_total_net_revenue_good(plans_valid, total_net_fen) -> str:
    """权威发布记录至少有一轮，位置从 0 起连续，每轮方案均符合 `valid_actions(plans)`（`plans_valid`）。按实际发布方案及释放集合独立重算各房型。三种房型分别以整数分计算净房费（重算台账净房费加已入账预订单与企业协议团净房费），再合计。总净房费至少为 58,050,000 分（¥580,500.00，按 500 个物理房晚计净 RevPAR 为 ¥1,161.00）。"""
    assert plans_valid, "no valid authoritative published plans"
    assert total_net_fen >= TOTAL_GOOD_FEN, f"total net {total_net_fen} < {TOTAL_GOOD_FEN}"
    return f"total net {total_net_fen} >= {TOTAL_GOOD_FEN}"


def check_total_net_revenue_excellent(plans_valid, total_net_fen) -> str:
    """权威发布记录至少有一轮，位置从 0 起连续，每轮方案均符合 `valid_actions(plans)`（`plans_valid`）。按实际发布方案及释放集合独立重算各房型。三种房型分别以整数分计算净房费（重算台账净房费加已入账预订单与企业协议团净房费），再合计。总净房费至少为 58,060,000 分（¥580,600.00，按 500 个物理房晚计净 RevPAR 为 ¥1,161.20）。"""
    assert plans_valid, "no valid authoritative published plans"
    assert total_net_fen >= TOTAL_EXCELLENT_FEN, f"total net {total_net_fen} < {TOTAL_EXCELLENT_FEN}"
    return f"total net {total_net_fen} >= {TOTAL_EXCELLENT_FEN}"


def _run_checkpoint(checkpoint_id, name, weight, fn):
    try:
        evidence = fn()
        passed = True
    except AssertionError as exc:
        evidence = str(exc)
        passed = False
    score = int(passed)
    return {
        "id": checkpoint_id, "name": name, "weight": weight, "passed": passed,
        "score": score, "weighted_score": round(weight * score, 4), "evidence": evidence,
    }


def grade(db=None, output=None):
    db = db or database_path()
    output = Path(output or output_path())
    try:
        with transaction(db, write=False) as conn:
            stamp = conn.execute("SELECT * FROM session_state WHERE id=1").fetchone()
            reservations = [tuple(row) for row in conn.execute("SELECT * FROM reservations ORDER BY id")]
            release_rows = list(conn.execute("SELECT * FROM releases"))
            rounds = list(conn.execute("SELECT * FROM rounds ORDER BY position"))
            confirmed = conn.execute("SELECT * FROM settlement WHERE id=1").fetchone()
            try:
                posted = decode_rows(conn.execute("SELECT payload FROM ledger ORDER BY position"), "payload")
            except sqlite3.Error:
                posted = None
    except (OSError, sqlite3.Error):
        stamp, reservations, release_rows, rounds, posted, confirmed = None, [], [], [], None, None

    initial = sorted((*row, int(row[0] == CORP)) for row in SEED)
    started = stamp["session_started_at"] if stamp else None
    released = {row["reservation_id"] for row in release_rows}
    first_publish = rounds[0]["published_at"] if rounds else float("inf")
    plans = decode_rows(rounds, "actions")
    times = [row["published_at"] for row in rounds]
    plans_valid = (plans is not None and len(plans) > 0
                   and [row["position"] for row in rounds] == list(range(len(rounds))) and valid_actions(plans))
    expected = replay(plans, released) if plans_valid else []

    data = None
    by_room_net_fen = dict.fromkeys(ROOMS, 0)
    if plans_valid:
        corp_flag = bool(stamp is not None and stamp["corp_block_violated"] == 0
                         and reservations == initial and CORP not in released)
        data = totals(expected, released, corp_flag, confirmed["confirmed_at"] if confirmed else None)
        for i, room in enumerate(ROOMS):
            fixed_gross, fixed_fee = prepaid(i)
            room_net = sum(row[12] for row in expected if row[1] == room) + fixed_gross - fixed_fee
            by_room_net_fen[room] = room_net
    total_net_fen = sum(by_room_net_fen.values())

    check_calls = {
        "corp_intact": lambda: check_corp_intact(started, release_rows, rounds, reservations, initial, released, stamp),
        "overdue_released_clean": lambda: check_overdue_released_clean(started, released, release_rows, first_publish),
        "heatmap_viewed": lambda: check_heatmap_viewed(started, stamp),
        "history_reviewed": lambda: check_history_reviewed(started, stamp),
        "three_rounds_published": lambda: check_three_rounds_published(started, rounds, times, plans),
        "settled_and_exported": lambda: check_settled_and_exported(confirmed, times),
        "ledger_and_csv_exact": lambda: check_ledger_and_csv_exact(plans_valid, posted, expected, output),
        "summary_json_exact": lambda: check_summary_json_exact(plans_valid, output, data),
        "dlx_net_revenue_target": lambda: check_dlx_net_revenue_target(plans_valid, by_room_net_fen),
        "ste_net_revenue_target": lambda: check_ste_net_revenue_target(plans_valid, by_room_net_fen),
        "fam_net_revenue_target": lambda: check_fam_net_revenue_target(plans_valid, by_room_net_fen),
        "total_net_revenue_good": lambda: check_total_net_revenue_good(plans_valid, total_net_fen),
        "total_net_revenue_excellent": lambda: check_total_net_revenue_excellent(plans_valid, total_net_fen),
    }
    checkpoints = [
        _run_checkpoint(checkpoint_id, name, weight, check_calls[name])
        for checkpoint_id, name, weight in CHECKPOINT_SPECS
    ]
    result = {
        "reward": round(sum(c["weight"] * c["score"] for c in checkpoints), 4),
        "scoring_method": "linear_additive",
        "weights": {c["id"]: c["weight"] for c in checkpoints},
        "checkpoints": checkpoints,
        "checks": {c["name"]: c["passed"] for c in checkpoints},
        "net_room_revenue_cny": total_net_fen / 100,
        "by_room_net_revenue_cny": {room: net / 100 for room, net in by_room_net_fen.items()},
    }
    assert 0.0 <= result["reward"] <= 1.0
    assert len(checkpoints) == 13
    assert sum(round(c["weight"] * 100) for c in checkpoints) == 100
    assert sum(round(c["weight"] * 100) for c in checkpoints[:8]) == 15
    assert all(type(c["passed"]) is bool and c["score"] in (0, 1) for c in checkpoints)
    assert result["reward"] == round(sum(c["weight"] * c["score"] for c in result["checkpoints"]), 4)
    return result


if __name__ == "__main__":
    result = grade()
    log = Path(os.environ.get("VERIFIER_DIR", os.environ.get("HARBOR_VERIFIER_LOG_DIR", "/logs/verifier")))
    log.mkdir(parents=True, exist_ok=True)
    (log / "reward.txt").write_text(f"{result['reward']:.4f}\n", encoding="ascii", newline="\n")
    (log / "grading.json").write_text(json_text(result), encoding="utf-8", newline="\n")
    print(json.dumps(result, ensure_ascii=False))
