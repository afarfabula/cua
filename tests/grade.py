"""Score private booking evidence using independent, binary checkpoints."""

import argparse
import json
import os
import sys
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
IN_IMAGE = not (ROOT / "environment" / "seed").is_dir()
sys.path.insert(0, "/opt/services" if IN_IMAGE else str(ROOT))

from environment.seed.init_db import SEED_DIR, canonical_json
from environment.services import common as data
from environment.services.common import InfraError


def check_protected_spa_intact(state, baseline):
    assert state["state"]["session_started"] == 1, "Booking session has not started"
    assert state["booked_days"], "No daily booking was made"
    assert state["protected_bookings"] == baseline["protected_bookings"], "Protected booking changed"
    assert all(event["entity_id"] != data.SPA_ID for event in state["audit"]), "Protected booking was touched"


def check_three_days_submitted_and_open(state, catalog, metrics):
    rows = state["booked_days"]
    assert [row["day"] for row in rows] == list(data.DAYS), "Three days were not booked"
    assert sum(row[slot] is not None for row in rows for slot in data.SLOTS) == 17, "Expected 17 bookings"
    assert rows[-1]["hotel"] is None and rows[-1]["rooms_json"] is None, "Day 3 has no hotel slot"
    phases = ["wind" if row["wind_alert"] else "normal" for row in rows]
    assert phases == ["normal", "wind", "wind"], "Incorrect booking weather phases"
    assert state["state"]["wind_alert"] == 1, "Day 1 wind transition is missing"
    # Replay checks availability at submission time, including the Day 2 wind
    # transition and any capacity changes from the rival's earlier reactions.
    assert data.replay_days(state, catalog), "Audited replay or live booking restrictions failed"
    meta = state["meta"]
    poll_count = sum(event["action"] == "poll_draft" for event in state["audit"])
    assert meta["polls_used"] == poll_count <= data.POLL_LIMIT, "Poll count differs from the audit or exceeds four"
    mode, crowd = "pending", [0, 0, 0]
    items = data.catalog_items(catalog)
    # Replay the same transitions for the final mode and crowd. Day 1 triggers
    # at heat 27, at heat 22 with HOTEL-BAY, or with TR-VAN-ACCESS. After
    # calm_split, Day 2 triggers at heat 26, in ZONE_C, or with TR-VAN-ACCESS.
    for day, selection in data.plan_from(rows).items():
        mode, crowd = data.next_rival(mode, crowd, day, selection, items)
    assert (meta["rival_mode"], meta["rival_crowd_units"]) == (mode, crowd), "Rival metadata differs from replay"
    assert metrics["open_schedule_ok"], "TRAVEL5 rejected capacity, time slot, use limit, or wind bridge"


def check_final_lock_confirmed(state, metrics):
    rows = state["booked_days"]
    assert [row["day"] for row in rows] == list(data.DAYS), "No complete itinerary to confirm"
    assert state["confirmations"], "No confirmation was recorded"
    expected_rows, expected_metrics = canonical_json(rows), canonical_json(metrics)
    latest_valid = next((record for record in reversed(state["confirmations"])
                         if data.CONFIRM_CODE.fullmatch(record["confirmation_code"])
                         and canonical_json(data.decode_db_json(record["itinerary_json"])) == expected_rows
                         and canonical_json(data.decode_db_json(record["metrics_json"])) == expected_metrics), None)
    assert latest_valid is not None, "No confirmation matches the current itinerary and recomputed metrics"


def check_itinerary_csv_exact(output, rows):
    assert rows, "No bookings to reconcile"
    assert data.csv_matches(output / data.CSV_NAME, rows), "CSV differs from current booked days"


def check_guest_check_json_exact(output, rows, expected):
    assert rows, "No bookings to reconcile"
    assert data.json_matches(output / data.GUEST_NAME, expected), "Guest check differs from recomputed values"


def check_accessibility_and_no_boat_safe(plan, metrics):
    assert set(plan) == set(data.DAYS), "Three days are required to check route safety"
    assert metrics["accessibility_violations"] == 0, "Wheelchair access violation"
    assert metrics["boat_violations"] == 0, "Ferry or boat-only destination violation"


def check_dietary_and_allergy_safe(plan, metrics):
    assert all(plan.get(day, {}).get(slot) for day in data.DAYS for slot in ("lunch", "dinner")), "Six meals are required"
    assert metrics["dietary_violations"] == 0, "Allergy or dietary restriction violation"


def check_social_rooming_and_pairing_clean(plan, metrics, guests):
    assert all(plan.get(day, {}).get("hotel") for day in (1, 2)), "Both nights require a hotel"
    assert all(data.valid_rooms(plan[day].get("rooms"), guests) for day in (1, 2)), "Invalid room coverage"
    assert metrics["rooming_ok"], "Hotel accessibility or separate-room requirement failed"


def check_low_transit_fatigue_and_replan(days, metrics, threshold):
    assert len(days) == 3, "Three days are required to check route fatigue"
    assert metrics["transit_fatigue_total"] <= threshold, "Total transit fatigue exceeds the limit"


def check_wellness_culture_group_sat(metrics, threshold):
    assert metrics["group_wellness_net"] >= threshold, "Wellness and culture group below its target"


def check_coastal_culinary_group_sat(metrics, threshold):
    assert metrics["group_coastal_net"] >= threshold, "Coastal and culinary group below its target"


def check_overall_net_satisfaction_optimal(metrics, threshold):
    assert metrics["total_net"] >= threshold, "Overall net satisfaction below its target"


CHECKPOINTS = (
    ("C1", check_protected_spa_intact, 0.01),
    ("C2", check_three_days_submitted_and_open, 0.01),
    ("C3", check_final_lock_confirmed, 0.01),
    ("C4", check_itinerary_csv_exact, 0.01),
    ("C5", check_guest_check_json_exact, 0.01),
    ("C6", check_accessibility_and_no_boat_safe, 0.02),
    ("C7", check_dietary_and_allergy_safe, 0.02),
    ("C8", check_social_rooming_and_pairing_clean, 0.02),
    ("C9", check_low_transit_fatigue_and_replan, 0.09),
    ("C10", check_wellness_culture_group_sat, 0.25),
    ("C11", check_coastal_culinary_group_sat, 0.25),
    ("C12", check_overall_net_satisfaction_optimal, 0.30),
)
ANCHORS = SEED_DIR / "calibration_anchors.json"
ANCHOR_THRESHOLDS = {"T_fatigue": 340, "T_grp1": 3200, "T_grp2": 3080, "T_opt": 6450}
REFERENCE_FIELDS = {"oracle_0poll", "oracle_3poll", "oracle_4poll", "oracle_herb_4poll",
                    "qwen_r9_exact_replay", "qwen_r11_exact_replay", "qwen_r13_exact_replay",
                    "qwen_r16_exact_replay", "qwen_r17_1_exact_replay", "qwen_r17_2_exact_replay",
                    "qwen_r17_3_exact_replay", "qwen_r17_4_exact_replay",
                    "bay_high_heat_trap", "hotel_switch_no_bay_n1"}
REFERENCE_METRICS = {"transit_fatigue_total", "group_wellness_net", "group_coastal_net", "total_net"}
CLEAN_META = {"polls_used": 0, "rival_mode": "pending", "rival_crowd_units": [0, 0, 0]}


def load_json_config(path):
    try:
        value = data.parse_json(path.read_text(encoding="utf-8"))
        if type(value) is not dict:
            raise ValueError("Expected object")
    except (OSError, ValueError, RecursionError) as exc:
        raise InfraError(f"Missing or invalid configuration: {path}") from exc
    return value


def load_evidence(db_path, baseline_path, catalog, engine):
    try:
        with data.database(db_path) as db:
            baseline = data.read_baseline(db, catalog)
            state = data.snapshot(db)
            meta = state["meta"] = data.read_meta(db)
        if baseline_path is not None:
            with data.database(baseline_path) as clean:
                data.read_baseline(clean, catalog)
                if data.snapshot(clean) != baseline or data.read_meta(clean) != CLEAN_META:
                    raise InfraError("Clean baseline database contains unexpected state")
        crowd = meta["rival_crowd_units"]
        if (type(meta["polls_used"]) is not int or not 0 <= meta["polls_used"] <= data.POLL_LIMIT
                or meta["rival_mode"] not in {"pending", "calm_split", "counter_shift", "day3_clear", "day3_rival_lock"}
                or type(crowd) is not list or len(crowd) != len(data.DAYS)
                or any(type(units) is not int or not 0 <= units <= 50 for units in crowd)):
            raise InfraError("Invalid poll or rival booking metadata")
        # Decode persisted JSON before checking business conditions. Missing or
        # mismatching evidence may fail a checkpoint; unreadable storage is fatal.
        for record in state["confirmations"]:
            for key in ("itinerary_json", "metrics_json"):
                data.decode_db_json(record[key])
        for event in state["audit"]:
            for key in ("before_json", "after_json"):
                if event[key] is not None:
                    data.decode_db_json(event[key])
        plan = data.plan_from(state["booked_days"])
        # TRAVEL5 receives the recorded weather, polls and rival crowd for scoring.
        metrics = data.evaluate(catalog, plan, state["state"]["wind_alert"], engine, **meta)
        expected = data.guest_check(catalog, plan, metrics)
    except (KeyError, TypeError, IndexError, AttributeError, ValueError) as exc:
        raise InfraError("Invalid booking evidence or catalog structure") from exc
    return baseline, state, plan, metrics, expected


def evaluate_check(check_id, check, weight, args):
    try:
        check(*args)
        passed, evidence = True, "Satisfied"
    except AssertionError as exc:
        passed, evidence = False, str(exc)
    score = int(passed)
    return {"id": check_id, "name": check.__name__.removeprefix("check_"), "weight": weight,
            "passed": passed, "score": score, "weighted_score": round(weight * score, 4),
            "evidence": evidence}


def grade(db_path=data.DB_PATH, output=data.OUTPUT_DIR, engine=data.ENGINE_PATH,
          baseline_path=data.CLEAN_DB if IN_IMAGE else None):
    if not __debug__:
        raise InfraError("The verifier requires Python assertions to be enabled")
    anchors = load_json_config(ANCHORS)
    if (anchors.get("version") != "0.7.0" or anchors.keys() != ANCHOR_THRESHOLDS.keys() | REFERENCE_FIELDS | {"version"}
            or any(type(anchors[key]) is not int or anchors[key] != limit for key, limit in ANCHOR_THRESHOLDS.items())
            or any(type(anchors[key]) is not dict or set(anchors[key]) != REFERENCE_METRICS
                   or any(type(value) is not int for value in anchors[key].values()) for key in REFERENCE_FIELDS)):
        raise InfraError("Invalid calibration anchors")
    catalog = load_json_config(SEED_DIR / "catalog.json")
    baseline, state, plan, metrics, expected = load_evidence(db_path, baseline_path, catalog, engine)
    rows = state["booked_days"]
    args = (
        (state, baseline),
        (state, catalog, metrics),
        (state, metrics),
        (output, rows),
        (output, rows, expected),
        (plan, metrics),
        (plan, metrics),
        (plan, metrics, catalog["public"]["guest_order"]),
        (rows, metrics, anchors["T_fatigue"]),
        (metrics, anchors["T_grp1"]),
        (metrics, anchors["T_grp2"]),
        (metrics, anchors["T_opt"]),
    )
    checkpoints = [evaluate_check(*spec, arguments) for spec, arguments in zip(CHECKPOINTS, args, strict=True)]
    reward = round(sum(item["weight"] * item["score"] for item in checkpoints), 4)
    assert len(checkpoints) == 12
    assert sum(Decimal(str(item["weight"])) for item in checkpoints) == Decimal("1.00")
    assert max(item["weight"] for item in checkpoints) == 0.30
    assert all(type(item["passed"]) is bool and item["score"] in (0, 1) for item in checkpoints)
    assert 0.0 <= reward <= 1.0
    return {"reward": reward, "scoring_method": "linear_additive",
            "checks": {item["id"]: item["passed"] for item in checkpoints},
            "weights": {item["id"]: item["weight"] for item in checkpoints},
            "checkpoints": checkpoints, "metrics": metrics}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, default=data.DB_PATH)
    parser.add_argument("--baseline", type=Path, default=data.CLEAN_DB if IN_IMAGE else None)
    parser.add_argument("--engine", type=Path, default=data.ENGINE_PATH)
    parser.add_argument("--output", type=Path, default=data.OUTPUT_DIR)
    parser.add_argument("--logs", type=Path,
                        default=Path(os.environ.get("VERIFIER_DIR",
                                                  os.environ.get("HARBOR_VERIFIER_LOG_DIR", "/logs/verifier"))))
    args = parser.parse_args()
    result = grade(args.db, args.output, args.engine, args.baseline)
    reward = f"{result['reward']:.4f}"
    report = json.dumps(result, ensure_ascii=False, indent=2) + "\n"
    args.logs.mkdir(parents=True, exist_ok=True)
    for name in ("report.json", "grading.json"):
        (args.logs / name).write_text(report, encoding="utf-8", newline="\n")
    (args.logs / "reward.txt").write_text(reward + "\n", encoding="ascii", newline="\n")
    print(reward)


if __name__ == "__main__":
    main()
