"""Regenerate public camp records from the compiled engine and a fixed seed."""
import argparse
import json
import subprocess
import sys
from collections import Counter
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "solution"))
from solve import DAYS, SLOTS, GROUPS, candidates, compatible, congestion, signature

PROFILES = {
    "GRP-GLU": ({"STEAMED_LIGHT", "KONJAC_FIBER"}, 1450),
    "GRP-GOUT": ({"WARM_BROTH", "ROAST_SAVORY"}, 1455),
    "GRP-SLIM": ({"ROAST_SAVORY", "SPICY_TANGY"}, 1435),
    "GRP-PREG": ({"WARM_BROTH", "STEAMED_LIGHT"}, 1475),
}
def run(engine, state=None, *args):
    payload = json.dumps(state, ensure_ascii=False).encode() if state else None
    return json.loads(subprocess.check_output([str(engine), *args], input=payload))


def menus(data, engine, rng):
    supply = data["supply"]
    quotas = supply["phase1_quotas"]
    scheduled = set(supply["scheduled_outages"])
    pools = {c["group_id"]: candidates(data, c) for c in data["cohorts"]}
    rolling = {c["group_id"]: c["rolling_purine_max"] for c in data["cohorts"]}
    sodium = {g: [d for d in ds if d.sodium > 1400 and not scheduled.intersection(d.categories)]
              for g, ds in pools.items()}
    while True:
        plan, feedback, usage = {}, {}, Counter()
        for g in rng.permutation(GROUPS):
            g = str(g)
            path = []
            hot = rng.integers(2, 5) if rng.random() < .6 else 5
            for day in range(5):
                pool = sodium[g] if day >= hot else pools[g]
                for i in rng.integers(len(pool), size=120):
                    meal = pool[i]
                    if path and not compatible(path[-1], meal, rolling[g]):
                        continue
                    counts = Counter(meal.categories)
                    if day < 2 and any(usage[c] + counts[c] > q for c, q in quotas.items()):
                        continue
                    if day >= 2 and (scheduled.intersection(meal.categories)
                                     or feedback[g]["rejected_dish_id"] in meal.dishes):
                        continue
                    if day < 2:
                        usage.update(counts)
                    path.append(meal)
                    if day == 1:
                        prefix = {d: dict(zip(SLOTS, meal.dishes)) for d, meal in zip(DAYS, path)}
                        # Feedback is per cohort. Reuse this prefix for the other
                        # cohorts to supply the engine with a complete request.
                        sample = run(engine, {"plan": dict.fromkeys(GROUPS, prefix)}, "--phase1-feedback")
                        feedback[g] = sample["feedback"][g]
                    break
                else:
                    break
            if len(path) < 5:
                break
            plan[g] = path
        if len(plan) == 4:
            yield {g: plan[g] for g in GROUPS}, feedback


def generate(engine):
    data = run(engine, None, "--catalog")
    data["protected_meal"] = data["dishes"][-1]
    rows = {g: [] for g in GROUPS}
    boundaries = {g: {(35, True), (36, True), (35, False), (36, False),
                      ("low", 1), ("low", 2)} for g in GROUPS}
    records = []
    for plan, feedback in menus(data, engine, np.random.default_rng(311030)):
        kitchen = congestion(plan)
        signatures = {g: signature(path, feedback[g], kitchen[g], PROFILES[g]) for g, path in plan.items()}
        ranks = {g: int(np.linalg.matrix_rank(rows[g] + [signatures[g]])) for g in GROUPS}
        samples = {}
        for g, path in plan.items():
            warmth = path[0].warmth + path[1].warmth
            plants = path[0].plants + path[1].plants
            samples[g] = {(warmth, plants >= 2)} | ({("low", plants)} if warmth < 36 else set())
        if records and not (any(ranks[g] > np.linalg.matrix_rank(rows[g]) for g in GROUPS)
                            or any(boundaries[g] & samples[g] for g in GROUPS)
                            or (all(rank == 19 for rank in ranks.values()) and not any(boundaries.values()))):
            continue
        meals = {g: {day: dict(zip(SLOTS, meal.dishes)) for day, meal in zip(DAYS, path)}
                 for g, path in plan.items()}
        full_plan = {g: {d: slots | {"SNACK": "MEAL-BASE-01"} for d, slots in path.items()}
                     for g, path in meals.items()}
        outcome = run(engine, {"plan": full_plan}, "--phase1-feedback")
        assert outcome["feedback"] == feedback
        assert outcome["outage_categories"] == data["supply"]["scheduled_outages"]
        metrics = run(engine, {"plan": full_plan, "locked": True,
                               "protected_meal": data["protected_meal"], **outcome})
        assert not metrics["violations"]
        records.append({"record_id": f"CAMP-H{len(records)+1:02}", "plan": meals, "feedback": feedback,
                        "observed_total_satisfaction": metrics["total_satisfaction"],
                        "observed_cohort_satisfaction": metrics["cohort_satisfaction"]})
        for g in GROUPS:
            rows[g].append(signatures[g])
            boundaries[g].difference_update(samples[g])
        if len(records) == 30:
            assert all(rank == 19 for rank in ranks.values()) and not any(boundaries.values())
            return records


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("engine", type=Path)
    args = parser.parse_args()
    Path(__file__).with_name("history.json").write_text(
        json.dumps(generate(args.engine.resolve()), indent=2) + "\n", encoding="utf-8", newline="\n")
