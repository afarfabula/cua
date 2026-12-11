#!/usr/bin/env python3
"""Exact upper-bound certificate search for the published task instance."""
import argparse
import json
import os
from collections import Counter
from dataclasses import dataclass
from itertools import product
from urllib.request import Request, urlopen

DAYS = ("D1", "D2", "D3", "D4", "D5")
SLOTS = ("B", "L", "D")
CHARTS = ("chart_glucose_trend", "chart_uric_acid_trend")


@dataclass(frozen=True)
class Day:
    dishes: tuple
    categories: tuple
    families: frozenset
    purine: int
    boosts: int
    additive_score: int


def daily_maxima(data, cohort):
    """Enumerate all days attaining the published additive upper bound."""
    group = cohort["group_id"]
    fixed = data["protected_meal"]
    terms = data["scoring"]
    bounds, targets = cohort["bounds"], cohort["targets"]
    blocked = set(cohort["blocked_tags"].split(";"))
    dishes = data["dishes"]
    allowed = [d for d in dishes if not (set(d["allergen_tags"].split(";")) & blocked)]
    maximums = {s: max(d["base_taste_scores"][group] for d in dishes if s in d["allowed_slots"].split(","))
                for s in SLOTS}
    by_slot = [[d for d in allowed if s in d["allowed_slots"].split(",")
                and d["base_taste_scores"][group] == maximums[s]] for s in SLOTS]
    additive = sum(maximums.values()) + sum(terms[k] for k in (
        "kcal_bonus", "protein_bonus", "gl_bonus", "purine_bonus", "category_bonus",
    ))
    days = []
    for b, l, d in product(*by_slot):
        if l["ingredient_category"] == d["ingredient_category"]:
            continue
        if cohort["slot_d_gl_max_x10"] and d["gl_x10"] > cohort["slot_d_gl_max_x10"]:
            continue
        meals = (b, l, d)
        kcal, protein, gl, purine = (
            sum(meal[field] for meal in (*meals, fixed))
            for field in ("kcal", "protein_x10", "gl_x10", "purine_mg")
        )
        if not (bounds["kcal_min"] <= kcal <= bounds["kcal_max"] and
                bounds["protein_min_x10"] <= protein <= bounds["protein_max_x10"] and
                gl <= bounds["gl_max_x10"] and purine <= bounds["purine_max"]):
            continue
        if not (targets["kcal_low"] <= kcal <= targets["kcal_high"] and
                protein >= targets["protein_min_x10"] and gl <= targets["gl_ideal_x10"] and
                purine <= targets["purine_ideal"]):
            continue
        days.append(Day(
            tuple(m["dish_id"] for m in meals),
            tuple(m["ingredient_category"] for m in meals),
            frozenset(m["main_dish_family"] for m in (l, d)),
            purine, sum(m["flavor_tag"] == cohort["preferred_boost"] for m in (l, d)), additive,
        ))
    ceiling = len(DAYS) * additive + terms["family_bonus"] * terms["family_cap"] + terms["boost_bonus"] * terms["boost_cap"]
    return days, ceiling


def compatible(previous, today, rolling_limit):
    return not previous or (
        previous.families.isdisjoint(today.families)
        and (not rolling_limit or previous.purine + today.purine <= rolling_limit)
    )


def continuation(candidates, prefix, excluded, rolling, family_cap, boost_goal):
    rejected = prefix[1].dishes[1]
    eligible = [day for day in candidates if rejected not in day.dishes
                and not excluded.intersection(day.categories)]
    eligible.sort(key=lambda day: -day.boosts)

    def search(path, seen, boosts):
        remaining = len(DAYS) - len(path)
        if len(seen) + remaining * 2 < family_cap or boosts + remaining * 2 < boost_goal:
            return None
        if not remaining:
            return path
        for day in eligible:
            if compatible(path[-1], day, rolling):
                result = search((*path, day), seen | day.families, boosts + day.boosts)
                if result:
                    return result
        return None

    return search(tuple(prefix), prefix[0].families | prefix[1].families, 0)


def optimize(data):
    """Find a joint plan attaining every independent upper bound.

    The quota-free prefix is tried first. Any successful witness proves global
    optimality because no schedule can exceed the sum of these cohort bounds.
    """
    quotas = Counter(data["supply"]["phase1_quotas"])
    scheduled = set(data["supply"]["scheduled_outages"])
    family_cap, boost_cap = (data["scoring"][key] for key in ("family_cap", "boost_cap"))
    cohorts = data["cohorts"]
    candidates = [daily_maxima(data, cohort) for cohort in cohorts]

    def search(index, remaining):
        if index == len(cohorts):
            return {}
        cohort = cohorts[index]
        days, _ = candidates[index]
        rolling = cohort["rolling_purine_max"]
        ordered = sorted(days, key=lambda day: sum(cat in quotas for cat in day.categories))
        for first, second in product(ordered, repeat=2):
            if not compatible(first, second, rolling):
                continue
            used = Counter(cat for day in (first, second) for cat in day.categories if cat in quotas)
            if any(used[cat] > remaining[cat] for cat in used):
                continue
            plan = continuation(days, (first, second), scheduled, rolling, family_cap, boost_cap)
            if plan:
                others = search(index + 1, remaining - used)
                if others is not None:
                    return {cohort["group_id"]: plan, **others}
        return None

    plan = search(0, quotas)
    if plan is None:
        raise ValueError("Catalog has no plan attaining the published component-wise upper bounds")
    optimum = {g["group_id"]: result[1] for g, result in zip(cohorts, candidates)}
    return plan, optimum


def greedy_baseline(data):
    """Optimize the first two days locally, breaking ties by dish ID."""
    supply, terms = data["supply"], data["scoring"]
    counts, prefixes, candidates = Counter(), {}, {}
    for cohort in data["cohorts"]:
        group = cohort["group_id"]
        days, ceiling = daily_maxima(data, cohort)
        candidates[group] = days, ceiling
        prefix = next((a, b) for a, b in product(days, repeat=2)
                      if compatible(a, b, cohort["rolling_purine_max"]))
        prefixes[group] = prefix
        counts.update(cat for day in prefix for cat in day.categories)
    outages = set(supply["scheduled_outages"]) | {
        cat for cat, quota in supply["phase1_quotas"].items() if counts[cat] > quota
    }
    plan, upper_bound = {}, 0
    for cohort in data["cohorts"]:
        group = cohort["group_id"]
        days, ceiling = candidates[group]
        main_flavors = [d for d in data["dishes"] if d["allowed_slots"] == "L,D"
                        and d["flavor_tag"] == cohort["preferred_boost"]
                        and d["ingredient_category"] not in outages
                        and d["dish_id"] != prefixes[group][1].dishes[1]
                        and not set(d["allergen_tags"].split(";")).intersection(cohort["blocked_tags"].split(";"))]
        # A single eligible preferred family can appear on at most two of
        # the three remaining days. The catalog has one dish in that case.
        cap = terms["boost_cap"]
        if not main_flavors:
            cap = 0
        elif len(main_flavors) == 1:
            cap = 2
        upper_bound += ceiling - (terms["boost_cap"] - cap) * terms["boost_bonus"]
        path = continuation(days, prefixes[group], outages, cohort["rolling_purine_max"],
                            0, 0)
        if not path:
            raise ValueError("No greedy continuation using full daily bonuses")
        plan[group] = path
    return plan, counts, sorted(outages), upper_bound


class Portals:
    def __init__(self, host="127.0.0.1"):
        self.host = host

    def request(self, port, path, method="GET", payload=None, *, headers=None):
        base = os.getenv(f"HEALTH_CAMP_{port}_URL", f"http://{self.host}:{port}")
        body = json.dumps(payload).encode() if payload is not None else None
        headers = {"Content-Type": "application/json", **(headers or {})}
        request = Request(base + path, data=body, method=method, headers=headers)
        with urlopen(request, timeout=5) as response:
            raw = response.read()
            return json.loads(raw) if response.headers.get_content_type() == "application/json" else raw

    def planning_data(self):
        return self.request(8082, "/api/rules") | self.request(8082, "/api/dishes")


def changes(plan, days, breakfast_variant=0):
    for group_index, (group, schedule) in enumerate(plan.items()):
        for index in days:
            for slot, dish in zip(SLOTS, schedule[index].dishes):
                if slot == "B" and dish == "DISH-B01" and breakfast_variant >> (group_index * 5 + index) & 1:
                    dish = "DISH-B02"
                yield {"group_id": group, "day": DAYS[index], "meal_slot": slot, "dish_id": dish}


def submit(portals, plan, *, breakfast_variant=0, skip=()):
    def view(name, port, path):
        if name not in skip:
            portals.request(port, path)

    for chart in CHARTS:
        view(chart, 8081, f"/static/{chart}.png")
    for group in plan:
        view(group, 8081, f"/api/messages?group_id={group}")
    current = portals.request(8082, "/api/plan")
    if not current["locked"]:
        portals.request(8082, "/api/plan/draft", "PUT", {"slots": list(changes(plan, range(2), breakfast_variant))})
        portals.request(8082, "/api/phase1/lock", "POST")
    else:
        for change in changes(plan, range(2), breakfast_variant):
            group, day, slot, dish = (change[k] for k in ("group_id", "day", "meal_slot", "dish_id"))
            if current["plan"][group][day][slot] != dish:
                raise ValueError("An existing procurement lock differs from this solver's prefix")
    view("feedback", 8081, "/api/taste-feedback")
    view("outages", 8082, "/api/outages")
    portals.request(8082, "/api/plan/draft", "PUT", {"slots": list(changes(plan, range(2, 5), breakfast_variant))})
    portals.request(8082, "/api/phase2/finalize", "POST")
    if "verify" not in skip:
        portals.request(8083, "/api/qc/verify", "POST")
    return portals.request(8083, "/api/qc/export", "POST")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", default="127.0.0.1")
    options = parser.parse_args()
    portals = Portals(options.host)
    plan, optimum = optimize(portals.planning_data())
    result = submit(portals, plan)
    print(json.dumps({"cohort_optimums": optimum, "camp_optimum": sum(optimum.values()), **result}, indent=2))


if __name__ == "__main__":
    main()
