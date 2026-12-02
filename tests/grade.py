#!/usr/bin/env python3
"""Independently replay locks and verify the two delivery files."""

import json
import os
import sqlite3
import subprocess
import sys
from contextlib import closing
from pathlib import Path

SERVICE_ROOT = Path(os.environ.get("SMT_SERVICE_ROOT", "/opt/services"))
sys.path.insert(0, str(SERVICE_ROOT if SERVICE_ROOT.is_dir() else Path(__file__).resolve().parents[1]))

from environment.services.engine import market, pilot, settle
from environment.services.store import actions, current_quotes, locked_windows, pilot_runs, state, transaction, delivery_path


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


def delivered(name, expected):
    try:
        return strict_equal(read_json(delivery_path() / name), expected)
    except (OSError, ValueError):
        return False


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
    windows, confirms, exports, pilot_actions = [], [], [], []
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
            if len(batch) != len(payload["orders"]) or (w == 1 and voids != abnormal_ids):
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
        elif action == "export":
            exports.append((len(windows), len(confirms), len(pilot_actions), payload))
        elif action != "strike":
            bad_order = True

    # G1: the lifecycle/IQC classification and cleanup are checked against the clean state.
    gates = {"G1": voids == abnormal_ids and not bad_void and not (used & abnormal_ids)
             and {q["quote_id"] for q in db_quotes if q["status"] == "VOIDED"} == abnormal_ids}
    # G2: verify the protected component, serial commits, paid pilot quota, and replayed market.
    gates["G2"] = (not protected and not bad_order and [w["window"] for w in windows] == [1, 2, 3, 4]
                   and session["current_window"] == 5 and session["strikes"] < 3
                   and session["strikes"] == sum(kind == "strike" for kind, _ in journal)
                   and len(pilots) <= instance["max_pilots"] == 3
                   and strict_equal(pilot_actions, pilots) and replay_pilots(instance, pilots)
                   and strict_equal(saved, windows) and strict_equal(db_quotes, quotes))

    orders = [order for w in windows for order in w["orders"]]
    realized = settle(orders, instance["targets"], instance["bom"], instance["curves"],
                      instance["finance"], instance["rules"], pilot_count=len(pilots))
    cost = {"schema_version": "2.0", "currency": "CNY", **realized, "total_cny": realized["total_cents"] / 100}
    costs_by_pilot_count = {len(pilots): cost}

    def cost_at(pilot_count):
        if pilot_count not in costs_by_pilot_count:
            pilot_cents = pilot_count * instance["finance"]["pilot_fee_cents"]
            total_cents = cost["total_cents"] - cost["pilot_cents"] + pilot_cents
            costs_by_pilot_count[pilot_count] = {**cost, "pilot_cents": pilot_cents,
                                                "total_cents": total_cents, "total_cny": total_cents / 100}
        return costs_by_pilot_count[pilot_count]

    # G3: confirmation must follow W4 and match the newly computed settlement.
    gates["G3"] = (0 < len(confirms) == session["confirms"] <= 2 and session["confirmed"] is not None
                   and all(w == 4 and strict_equal(c, cost_at(n)) for w, n, c in confirms)
                   and confirms[-1][1] == len(pilots)
                   and strict_equal(json.loads(session["confirmed"]), cost))

    # G4: compare exported voids, paid pilots, and each replayed window order.
    fields = ("quote_id", "component_id", "supplier_id", "role", "qty", "unit_price_cny", "lead_time_days")
    pilot_fields = ("pilot_id", "ratios", "fee_cny")
    plan = {"schema_version": "2.0", "voided_quotes": sorted(voids),
            "pilot_runs": [{field: run[field] for field in pilot_fields} for run in pilots], "windows": [
        {"window": w["window"], "orders": [{k: q[k] for k in fields} for q in w["orders"]]} for w in windows
    ]}
    exported = (0 < len(exports) == session["exports"] <= 3
                and all(w == 4 and n > 0 and confirms[n - 1][1] == count
                        and strict_equal(p, {"window_count": 4}) for w, n, count, p in exports)
                and exports[-1][2] == len(pilots))
    gates["G4"] = exported and len(windows) == 4 and delivered("purchase_plan.json", plan)
    # G5: exact cost schema and equality to the C99 settlement of the replayed orders.
    gates["G5"] = exported and delivered("cost_summary.json", cost)
    return gates, cost["total_cents"]


def grade():
    anchors_path = Path(os.environ.get("SMT_TRUTH", SERVICE_ROOT / "clean_state" / "ground_truth.json"))
    anchors = read_json(anchors_path)
    instance = initial_inputs()
    with transaction() as db:
        gates, total = evaluate(instance, actions(db), locked_windows(db), current_quotes(db), pilot_runs(db), state(db))
    return {"score": score(total, anchors, all(gates.values())), "hard_gates": gates,
            "total_cents": total, "anchors": anchors}


def score(total_cents, anchors, hard=True):
    if not hard:
        return 0.0
    improvement = 100 * (anchors["C_naive"] - total_cents) / (anchors["C_naive"] - anchors["C_opt"])
    normalized = (improvement + anchors["FLOOR"]) / (100 + anchors["FLOOR"])
    return min(1.0, max(0.0, normalized)) ** anchors["EXP"]


def main():
    log = Path(os.environ.get("SMT_VERIFIER_LOG", "/logs/verifier"))
    log.mkdir(parents=True, exist_ok=True)
    try:
        result = grade()
    except (OSError, ValueError, TypeError, KeyError, sqlite3.Error, RuntimeError, subprocess.SubprocessError) as exc:
        result = {"score": 0.0, "hard_gates": {f"G{i}": False for i in range(1, 6)},
                  "error": f"{type(exc).__name__}: {exc}"}
    (log / "reward.txt").write_text(f"{result['score']:.12f}\n", encoding="utf-8", newline="\n")
    (log / "grading.json").write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n",
                                     encoding="utf-8", newline="\n")
    print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    main()
