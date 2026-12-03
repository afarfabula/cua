#!/usr/bin/env python3
"""Independently replay locks and verify the two delivery files."""

import json
import os
import sqlite3
import stat
import subprocess
import sys
from contextlib import closing
from pathlib import Path

SERVICE_ROOT = Path(os.environ.get("SMT_SERVICE_ROOT", "/opt/services"))
sys.path.insert(0, str(SERVICE_ROOT if SERVICE_ROOT.is_dir() else Path(__file__).resolve().parents[1]))

from environment.services.engine import market, pilot, settle
from environment.services.store import (
    actions, current_quotes, delivery_path, locked_windows, pilot_runs, plan_for, state, transaction,
)

TASK_ID = "smt-ops/bom-kitting-lockin"
TASK_VERSION = "0.3.0"
FORMULA = "Reward = round(sum(w_i * pass_i), 4)"
COST_THRESHOLDS_CENTS = {"C7": 900000, "C8": 840000, "C9": 815000, "C10": 775000}
CHECKPOINTS = (
    {"id": "C1", "name": "abnormal_quotes_voided_clean", "weight": 0.03},
    {"id": "C2", "name": "c0_protected_and_windows_replayed", "weight": 0.03},
    {"id": "C3", "name": "zero_line_stoppage", "weight": 0.03},
    {"id": "C4", "name": "settlement_confirmed_sync", "weight": 0.02},
    {"id": "C5", "name": "purchase_plan_json_exact", "weight": 0.02},
    {"id": "C6", "name": "cost_summary_json_exact", "weight": 0.02},
    {"id": "C7", "name": "total_cost_tier_9000", "weight": 0.25},
    {"id": "C8", "name": "total_cost_tier_8400", "weight": 0.25},
    {"id": "C9", "name": "total_cost_tier_8150", "weight": 0.20},
    {"id": "C10", "name": "total_cost_tier_7750", "weight": 0.15},
)


class InfraError(RuntimeError):
    pass


def abnormal(quote):
    return quote["lifecycle_status"] != "ACTIVE" or quote["iqc_status"] != "PASS"


def strict_equal(left, right):
    if type(left) is not type(right):
        return False
    if isinstance(left, dict):
        return left.keys() == right.keys() and all(
            type(left[k]) in (int, float) and left[k] == right[k]
            if k in ("unit_price_cny", "yield", "fee_cny", "total_cny")
            else strict_equal(left[k], right[k]) for k in left)
    if isinstance(left, list):
        return len(left) == len(right) and all(strict_equal(a, b) for a, b in zip(left, right, strict=True))
    return left == right


def read_json(path):
    def distinct(pairs):
        result = dict(pairs)
        if len(result) != len(pairs):
            raise ValueError("Duplicate JSON object member")
        return result

    def reject_constant(value):
        raise ValueError(f"Invalid JSON number {value}")

    return json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=distinct, parse_constant=reject_constant)


def read_deliverable(name):
    path = delivery_path() / name
    try:
        assert stat.S_ISREG(path.lstat().st_mode), f"invalid {name}: expected a regular file"
        actual = read_json(path)
    except (OSError, ValueError) as exc:
        raise AssertionError(f"invalid {name}: {exc}") from exc
    return actual


def initial_inputs():
    clean = Path(os.environ.get("SMT_BASELINE", SERVICE_ROOT / "clean_state" / "baseline.db")).resolve()
    with closing(sqlite3.connect(clean.as_uri() + "?mode=ro&immutable=1", uri=True)) as db:
        return json.loads(db.execute("SELECT payload FROM instance WHERE id=1").fetchone()[0])


def replay_pilots(instance, pilots):
    fee = instance["finance"]["pilot_fee_cents"]
    expected_components = {f"C{i}" for i in range(6)}
    for pilot_id, record in enumerate(pilots, 1):
        ratios = record["ratios"]
        if (not isinstance(ratios, dict) or ratios.keys() != expected_components or ratios["C0"] != 0
                or any(type(value) is not int or not 0 <= value <= 100 for value in ratios.values())):
            return False
        expected = {"pilot_id": pilot_id, "ratios": ratios, "fee_cents": fee, "fee_cny": fee / 100,
                    **pilot(ratios, instance["bom"], instance["curves"], instance["rules"])}
        if not strict_equal(record, expected):
            return False
    return True


def evaluate(instance, journal, saved, db_quotes, pilots, session):
    opening = instance["quotes"]
    quotes = [q.copy() for q in opening]
    abnormal_ids = {q["quote_id"] for q in opening if abnormal(q)}
    voids, used = set(), set()
    bad_void = bad_order = protected = False
    windows, confirms, pilot_actions = [], [], []
    for action, payload in journal:
        by_id = {q["quote_id"]: q for q in quotes}
        if action == "void":
            quote_id = payload["quote_id"]
            if quote_id not in abnormal_ids or quote_id in voids:
                bad_void = True
                continue
            voids.add(quote_id)
            by_id[quote_id]["status"] = "VOIDED"
        elif action == "lock":
            w = payload["window"]
            if type(w) is not int or not 1 <= w <= 4 or w != len(windows) + 1:
                bad_order = True
                continue
            if not isinstance(payload["orders"], dict):
                bad_order = True
                continue
            batch = []
            for q in quotes:
                quote_id = q["quote_id"]
                if quote_id not in payload["orders"]:
                    continue
                qty = payload["orders"][quote_id]
                if (type(qty) is not int or not 0 < qty <= q["window_cap"] or q["status"] != "ACTIVE"
                        or quote_id in abnormal_ids):
                    bad_order = True
                    continue
                if q["component_id"] == "C0" and q["role"] == "ALTERNATE":
                    protected = True
                    continue
                batch.append({**q, "qty": qty})
            if len(batch) != len(payload["orders"]):
                bad_order = True
            used.update(payload["orders"])
            windows.append({"window": w, "orders": batch})
            if w < 4:
                next_market = market(opening, w + 1, batch, instance["rules"])
                quotes = [{**q, "status": by_id[q["quote_id"]]["status"]} for q in next_market]
        elif action == "pilot":
            pilot_actions.append(payload)
        elif action == "confirm":
            confirms.append((len(windows), len(pilot_actions), payload))
        elif action not in ("export", "strike"):
            bad_order = True

    orders = [order for w in windows for order in w["orders"]]
    realized = settle(orders, instance["targets"], instance["bom"], instance["curves"],
                      instance["finance"], instance["rules"], pilot_count=len(pilots))
    if any(type(realized[key]) is not int for key in ("total_cents", "stoppage_cents", "pilot_cents")):
        raise ValueError("settlement engine did not return integer cent amounts")
    total_cents = realized["total_cents"]
    cost = {"schema_version": "2.0", "currency": "CNY", **realized, "total_cny": total_cents / 100}

    def cost_at(pilot_count):
        pilot_cents = pilot_count * instance["finance"]["pilot_fee_cents"]
        confirmed_total = total_cents - realized["pilot_cents"] + pilot_cents
        return {**cost, "pilot_cents": pilot_cents, "total_cents": confirmed_total, "total_cny": confirmed_total / 100}

    def check_c1():
        assert voids == abnormal_ids, "not all abnormal quotes were voided"
        assert not bad_void, "invalid or duplicate quote void action"
        assert not (used & abnormal_ids), "locked order used an abnormal quote"
        assert {q["quote_id"] for q in db_quotes if q["status"] == "VOIDED"} == abnormal_ids, (
            "DB voided quotes differ from abnormal quotes"
        )

    def check_c2():
        assert not protected, "C0 used an alternate quote"
        assert not bad_order, "invalid lock order or journal action"
        assert [w["window"] for w in windows] == [1, 2, 3, 4], "W1 through W4 must be locked in order"
        assert session["current_window"] == 5, "session did not advance past W4"
        assert session["strikes"] < 3, "three or more strikes"
        assert session["strikes"] == sum(kind == "strike" for kind, _ in journal), "strike count differs from journal"
        assert len(pilots) <= instance["max_pilots"] == 3, "paid pilot quota exceeded"
        assert strict_equal(pilot_actions, pilots), "saved pilots differ from journal"
        assert replay_pilots(instance, pilots), "saved pilots differ from engine replay"
        assert strict_equal(saved, windows), "saved windows differ from replay"
        assert strict_equal(db_quotes, quotes), "DB quotes differ from market replay"

    def check_c3():
        assert len(windows) == 4, "all four lock-in windows must be completed"
        assert realized["stoppage_cents"] == 0, f"SMT line stoppage penalty {realized['stoppage_cents']} cents"

    def check_c4():
        assert len(confirms) >= 1 and len(confirms) == session["confirms"], (
            "confirmation missing or count differs from journal"
        )
        assert session["confirmed"] is not None, "settlement confirmation is missing from the session"
        assert all(w == 4 and strict_equal(c, cost_at(n)) for w, n, c in confirms), (
            "confirmation differs from W4 settlement replay"
        )
        assert confirms[-1][1] == len(pilots), "final confirmation did not include all paid pilots"
        assert strict_equal(json.loads(session["confirmed"]), cost), "saved confirmation differs from final settlement"

    def check_c5():
        assert len(windows) == 4, "all four lock-in windows must be completed"
        expected_plan = plan_for(windows, voids, pilots)
        actual_plan = read_deliverable("purchase_plan.json")
        assert strict_equal(actual_plan, expected_plan), "purchase_plan.json differs from replay"

    def check_c6():
        assert len(windows) == 4, "all four lock-in windows must be completed"
        actual_cost = read_deliverable("cost_summary.json")
        assert strict_equal(actual_cost, cost), "cost_summary.json differs from settlement replay"

    def check_c7():
        assert len(windows) == 4, "all four lock-in windows must be completed"
        limit = COST_THRESHOLDS_CENTS["C7"]
        assert total_cents <= limit, f"total cost {total_cents} exceeds {limit} cents"

    def check_c8():
        assert len(windows) == 4, "all four lock-in windows must be completed"
        limit = COST_THRESHOLDS_CENTS["C8"]
        assert total_cents <= limit, f"total cost {total_cents} exceeds {limit} cents"

    def check_c9():
        assert len(windows) == 4, "all four lock-in windows must be completed"
        limit = COST_THRESHOLDS_CENTS["C9"]
        assert total_cents <= limit, f"total cost {total_cents} exceeds {limit} cents"

    def check_c10():
        assert len(windows) == 4, "all four lock-in windows must be completed"
        limit = COST_THRESHOLDS_CENTS["C10"]
        assert total_cents <= limit, f"total cost {total_cents} exceeds {limit} cents"

    checks = (check_c1, check_c2, check_c3, check_c4, check_c5, check_c6, check_c7, check_c8, check_c9, check_c10)
    return [_run_checkpoint(spec, check) for spec, check in zip(CHECKPOINTS, checks, strict=True)], realized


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


def _reward(checkpoints):
    return round(sum(cp["weight"] * (1.0 if cp["passed"] else 0.0) for cp in checkpoints), 4)


def score_cost_profile(total_cents, *, stoppage_cents=0, completed=True,
                       c1_ok=True, c2_ok=True, c4_ok=True, c5_ok=True, c6_ok=True):
    passed = {
        "C1": c1_ok,
        "C2": c2_ok,
        "C3": completed and stoppage_cents == 0,
        "C4": c4_ok,
        "C5": c5_ok and completed,
        "C6": c6_ok and completed,
    }
    passed.update({item: completed and total_cents <= limit for item, limit in COST_THRESHOLDS_CENTS.items()})
    return _reward({**spec, "passed": passed[spec["id"]]} for spec in CHECKPOINTS)


def grade():
    anchors_path = Path(os.environ.get("SMT_TRUTH", SERVICE_ROOT / "clean_state" / "ground_truth.json"))
    try:
        anchors = read_json(anchors_path)
        if (not isinstance(anchors, dict) or anchors.keys() != {"C_opt", "C_naive", "FLOOR", "EXP"}
                or any(type(anchors[key]) is not int for key in ("C_opt", "C_naive", "FLOOR"))
                or type(anchors["EXP"]) not in (int, float) or not 0 < anchors["EXP"] < float("inf")):
            raise ValueError(f"invalid grading anchors in {anchors_path}")
        instance = initial_inputs()
        with transaction() as db:
            checkpoints, realized = evaluate(
                instance, actions(db), locked_windows(db), current_quotes(db), pilot_runs(db), state(db),
            )
    except (OSError, ValueError, TypeError, LookupError, sqlite3.Error, RuntimeError, subprocess.SubprocessError) as exc:
        raise InfraError(f"verifier inputs or replay failed: {exc}") from exc
    reward = _reward(checkpoints)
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
        "total_cents": realized["total_cents"],
        "stoppage_cents": realized["stoppage_cents"],
        "anchors": anchors,
    }


def main():
    result = grade()
    log = Path(os.environ.get("SMT_VERIFIER_LOG", "/logs/verifier"))
    log.mkdir(parents=True, exist_ok=True)
    (log / "reward.txt").write_text(f"{result['reward']:.4f}\n", encoding="utf-8", newline="\n")
    report = json.dumps(result, ensure_ascii=False, indent=2) + "\n"
    for name in ("report.json", "grading.json"):
        (log / name).write_text(report, encoding="utf-8", newline="\n")
    print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    main()
