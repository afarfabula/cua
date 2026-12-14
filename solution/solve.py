#!/usr/bin/env python3
"""Recover the camp model through public APIs and solve the five-day schedule."""
import argparse
import json
import os
from dataclasses import dataclass
from itertools import product
from urllib.request import Request, urlopen

import numpy as np

DAYS = ("D1", "D2", "D3", "D4", "D5")
SLOTS = ("B", "L", "D")
CHARTS = ("chart_glucose_trend", "chart_uric_acid_trend")
ANIMAL = {"WHITE_FISH", "LEAN_BEEF", "POULTRY"}
PLANT = {"SOY_EGG", "WHOLE_GRAIN"}
FEATURES = ("kcal", "protein_x10", "gl_x10", "fiber_x10", "sodium_mg", "warmth_index")
UNITS = (10, 5, 5, 5, 20, 1)
EMPTY = -100_000_000


@dataclass(frozen=True)
class Day:
    dishes: tuple
    categories: tuple
    families: frozenset
    flavors: tuple
    purine: int
    warmth: int
    sodium: int
    rejected: str
    features: tuple
    pairing: int
    target: int
    flavor_repeat: int


def describe(meals, fixed, cohort):
    b, l, d = meals
    kcal, protein, gl, purine, sodium = (
        sum(m[field] for m in (*meals, fixed))
        for field in ("kcal", "protein_x10", "gl_x10", "purine_mg", "sodium_mg")
    )
    bound, target = cohort["bounds"], cohort["targets"]
    safe = (bound["kcal_min"] <= kcal <= bound["kcal_max"]
            and bound["protein_min_x10"] <= protein <= bound["protein_max_x10"]
            and gl <= bound["gl_max_x10"] and purine <= bound["purine_max"]
            and (not cohort["slot_d_gl_max_x10"] or d["gl_x10"] <= cohort["slot_d_gl_max_x10"]))
    inner = (safe and target["kcal_low"] <= kcal <= target["kcal_high"]
             and protein >= target["protein_min_x10"] and gl <= target["gl_ideal_x10"]
             and purine <= target["purine_ideal"])
    categories = tuple(m["ingredient_category"] for m in meals)
    mains = set(categories[1:])
    flavors = (l["flavor_tag"], d["flavor_tag"])
    features = (3, *(sum(m[key] // unit for m in meals) for key, unit in zip(FEATURES, UNITS)))
    return safe, Day(
        tuple(m["dish_id"] for m in meals), categories, frozenset(m["main_dish_family"] for m in (l, d)),
        flavors, purine, features[-1], sodium, (d if d["sodium_mg"] >= l["sodium_mg"] else l)["dish_id"],
        features, int(bool(mains & ANIMAL and mains & PLANT)), int(inner), int(flavors[0] == flavors[1]),
    )


def candidates(data, cohort):
    fixed = data["protected_meal"]
    blocked = set(cohort["blocked_tags"].split(";"))
    allowed = [d for d in data["dishes"] if not blocked.intersection(d["allergen_tags"].split(";"))]
    breakfasts = [d for d in allowed if d["allowed_slots"] == "B"]
    mains = [d for d in allowed if d["allowed_slots"] == "L,D"]
    result = []
    for b, l, d in product(breakfasts, mains, mains):
        # A swap changes only dinner GL and which tied dish is rejected.
        if l is d or (l["dish_id"] > d["dish_id"] and l["sodium_mg"] != d["sodium_mg"]
                      and (not cohort["slot_d_gl_max_x10"] or
                           l["gl_x10"] <= cohort["slot_d_gl_max_x10"])):
            continue
        safe, day = describe((b, l, d), fixed, cohort)
        if safe:
            result.append(day)
    return result


def compatible(previous, today, rolling):
    return previous.families.isdisjoint(today.families) and (
        not rolling or previous.purine + today.purine <= rolling)


def hits(path, feedback):
    pairs = list(zip(path, path[1:]))
    return (
        sum(d.pairing for d in path),
        sum(abs(a.warmth - b.warmth) >= 6 for a, b in pairs),
        sum(d.target for d in path),
        sum(flavor == feedback["preferred_boost"] and dish != feedback["rejected_dish_id"]
            for day in path[2:] for dish, flavor in zip(day.dishes[1:], day.flavors)),
        sum(d.flavor_repeat for d in path),
        sum(a.sodium > 1400 and b.sodium > 1400 for a, b in pairs),
    )


def exact_fit(matrix, scores, rank):
    fitted, _, actual_rank, _ = np.linalg.lstsq(matrix, scores, rcond=None)
    rounded = np.rint(fitted).astype(int)
    if (actual_rank != rank or np.max(np.abs(fitted - rounded)) >= 1e-6
            or np.max(np.abs(matrix @ fitted - scores)) >= 1e-6):
        raise ValueError("History does not identify an exact integer model")
    return rounded


def infer(data):
    lookup = {d["dish_id"]: d for d in data["dishes"]}
    model = {}
    for cohort in data["cohorts"]:
        group = cohort["group_id"]
        features, nonlinear, scores, feedback_samples = [], [], [], []
        for record in data["history"]:
            path = [describe([lookup[record["plan"][group][day][slot]] for slot in SLOTS],
                             data["protected_meal"], cohort)[1] for day in DAYS]
            feedback = record["feedback"][group]
            features.append(np.sum([d.features for d in path], axis=0))
            nonlinear.append(hits(path, feedback))
            scores.append(record["observed_cohort_satisfaction"][group])
            feedback_samples.append((path[0].warmth + path[1].warmth, feedback["preferred_boost"]))
        x, h, y = np.array(features), np.array(nonlinear), np.array(scores)
        weights = exact_fit(x[:12], y[:12], 7)
        terms = exact_fit(h[12:], (y - x @ weights)[12:], 6)
        if np.any(h[:12]) or np.any(x @ weights + h @ terms != y):
            raise ValueError("History isolation or score reconstruction failed")
        # Find the discrete split, checking that the records identify it uniquely.
        splits = [(cut, next(iter(low)), next(iter(high))) for cut in range(7, 61)
                  if len(low := {f for w, f in feedback_samples if w < cut}) == 1
                  and len(high := {f for w, f in feedback_samples if w >= cut}) == 1
                  and low != high]
        if len(splits) != 1:
            raise ValueError("History does not identify the warmth split")
        model[group] = (weights, terms, splits[0])
    return model


def forecast(first, second, split, lookup):
    rejected = max((second.rejected, first.rejected), key=lambda dish: lookup[dish]["sodium_mg"])
    cut, low, high = split
    return rejected, high if first.warmth + second.warmth >= cut else low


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
        rules = self.request(8082, "/api/rules")
        dishes = self.request(8082, "/api/dishes")
        supply = self.request(8082, "/api/supply-rules")
        history = self.request(8081, "/api/history")
        glucose, uric = self.request(8081, "/api/charts")["charts"]
        for cohort in rules["cohorts"]:
            group = cohort["group_id"]
            series = glucose["series_x10"][group]
            sensitive = [slot for slot, values in series.items()
                         if sum(values) > len(values)*glucose["warning_line_x10"]]
            rolling = max(uric["series_umol_l"][group]) > uric["warning_line_umol_l"]
            if (sensitive not in ([], ["D"])
                    or cohort["slot_d_gl_max_x10"] != (glucose["slot_limit_gl_x10"] if sensitive else 0)
                    or cohort["rolling_purine_max"] != (uric["rolling_limit_mg"] if rolling else 0)):
                raise ValueError("Chart triggers and planner limits disagree")
        return rules | dishes | {"supply": supply, "history": history["records"]}


def changes(plan, days):
    for group, schedule in plan.items():
        for index in days:
            for slot, dish in zip(SLOTS, schedule[index].dishes):
                yield {"group_id": group, "day": DAYS[index], "meal_slot": slot, "dish_id": dish}


class CohortSearch:
    """Score all procurement pairs, using a relaxed suffix DP as an upper bound."""

    def __init__(self, data, cohort, parameters, *, linear_only=False, open_loop=False):
        self.lookup = {d["dish_id"]: d for d in data["dishes"]}
        days = candidates(data, cohort)
        self.weights, self.terms, self.split = parameters
        self.open_loop = open_loop
        if linear_only:
            self.terms = np.zeros(6, dtype=int)
        pairing, warmth, target, boost, flavor, sodium = self.terms
        rolling = cohort["rolling_purine_max"]
        scores = np.array([d.features for d in days]) @ self.weights
        scores += [pairing*d.pairing + target*d.target + flavor*d.flavor_repeat for d in days]
        best = {}
        for index, day in enumerate(days):
            key = (day.dishes[1:], day.categories[0], day.warmth, day.sodium > 1400,
                   day.purine if rolling else 0)
            if key not in best or scores[index] > scores[best[key]]:
                best[key] = index
        indices = list(best.values())
        self.days = [days[i] for i in indices]
        self.base = scores[indices].astype(np.int32)
        w = np.array([d.warmth for d in self.days], dtype=np.int16)
        salt = np.array([d.sodium > 1400 for d in self.days])
        families = {f: i for i, f in enumerate(sorted(set().union(*(d.families for d in self.days))))}
        family_masks = np.array([sum(1 << families[f] for f in d.families) for d in self.days], dtype=np.uint64)
        self.edges = np.where(abs(w[:, None] - w) >= 6, warmth, 0).astype(np.int32)
        self.edges += np.where(salt[:, None] & salt, sodium, 0).astype(np.int32)
        self.edges[family_masks[:, None] & family_masks != 0] = EMPTY
        if rolling := cohort["rolling_purine_max"]:
            purine = np.array([d.purine for d in self.days], dtype=np.int16)
            self.edges[purine[:, None] + purine > rolling] = EMPTY
        supply = data["supply"]
        self.quotas = tuple(supply["phase1_quotas"].values())
        self.counts = np.array([[d.categories.count(c) for c in supply["phase1_quotas"]]
                                for d in self.days], dtype=np.int8)
        self.scheduled = set(supply["scheduled_outages"])
        self.by_dish = {d.dishes: i for i, d in enumerate(self.days)}
        self.phase2_scores = {f: self.base + np.array([d.flavors.count(f) * boost for d in self.days], dtype=np.int32)
                              for f in (None, *self.split[1:])}
        self.warmth = w

    def tail(self, flavor, outages, rejected=None, preceding=None):
        """Backward DP, pruning days whose upper bound loses to a feasible suffix."""
        allowed = np.flatnonzero([rejected not in d.dishes and not outages.intersection(d.categories)
                                  for d in self.days])
        scores = self.phase2_scores[flavor]
        if preceding is None:
            preceding = np.arange(len(self.days))

        def layers(indices):
            score = scores[indices]
            edge = self.edges[np.ix_(indices, indices)]
            ix = np.arange(len(indices))
            pointers = []
            value = score
            for _ in range(2):
                joined = edge + value
                best = joined.argmax(axis=1)
                value = score + joined[ix, best]
                pointers.append(best)
            joined = self.edges[np.ix_(preceding, indices)] + value
            best = joined.argmax(axis=1)
            return joined[np.arange(len(preceding)), best], (indices, best, *reversed(pointers))

        # Any suffix using day i scores at most score[i] + 2*best_day + 3*best_edge.
        # Top days in each warmth band provide feasible lower bounds even when
        # the same main family dominates the overall daily ranking.
        shortlist = []
        for w in np.unique(self.warmth[allowed]):
            band = allowed[self.warmth[allowed] == w]
            shortlist.extend(band[np.argsort(scores[band])[-8:]])
        lower, _ = layers(np.array(shortlist))
        cutoff = lower.min() - 2*scores[allowed].max() - 3*max(0, self.terms[1])
        if self.terms[5] > 0:
            cutoff -= 3*self.terms[5]
        return layers(allowed[scores[allowed] >= cutoff])

    def recover(self, first, second, pointers, start_position):
        allowed, start, mid, end = pointers
        a = start[start_position]
        b = mid[a]
        c = end[b]
        return tuple(self.days[i] for i in (first, second, allowed[a], allowed[b], allowed[c]))

    def procurement_bound(self):
        valid = self.edges > EMPTY
        for counts, quota in zip(self.counts.T, self.quotas):
            valid &= counts[:, None] + counts <= quota
        cut, low, high = self.split
        if self.open_loop:
            low = high = None
        tail_low = self.tail(low, self.scheduled)[0]
        tail_high = tail_low if low == high else self.tail(high, self.scheduled)[0]
        warm = self.warmth[:, None]+self.warmth >= cut
        bound = self.edges + self.base[:, None] + self.base
        bound += np.where(warm, tail_high, tail_low)
        bound[~valid] = EMPTY
        return bound

    def options(self, bound, floor):
        n = len(self.days)
        valid = bound >= floor
        first, second = np.nonzero(valid)
        reject_ids = sorted({d.rejected for d in self.days})
        rejected = np.array([reject_ids.index(d.rejected) for d in self.days], dtype=np.int8)
        sodium = np.array([self.lookup[d.rejected]["sodium_mg"] for d in self.days], dtype=np.int16)
        rejection = np.where(sodium[first] > sodium[second], rejected[first], rejected[second])
        cut, low, high = self.split
        warm = self.warmth[first]+self.warmth[second] >= cut
        radix = tuple(int(np.prod(np.array(self.quotas)[i+1:] + 1)) for i in range(3))
        key_count = radix[0]*(self.quotas[0]+1)
        quota_key = sum((self.counts[first, i]+self.counts[second, i]).astype(np.int32)*radix[i]
                        for i in range(3))
        # Keep only the best D1 for each continuation state, encoding its index
        # with the score to recover the path without a second pass over pairs.
        pair_score = self.edges[first, second] + self.base[first] + self.base[second]
        keys = ((rejection.astype(np.int32)*2 + warm)*n + second)*key_count + quota_key
        reduced = np.full((len(reject_ids), 2, n, key_count), EMPTY, dtype=np.int32)
        np.maximum.at(reduced.ravel(), keys, pair_score*n + first)
        winners = {}
        for code, dish in enumerate(reject_ids):
            for is_warm, flavor in enumerate((low, high)):
                prefix = reduced[code, is_warm]
                preceding = np.flatnonzero(np.any(prefix != EMPTY, axis=1))
                if not len(preceding):
                    continue
                tail, pointers = self.tail(None if self.open_loop else flavor, self.scheduled,
                                           None if self.open_loop else dish, preceding)
                scores = prefix[preceding]//n + tail[:, None]
                scores[prefix[preceding] == EMPTY] = EMPTY
                best = scores.argmax(axis=0)
                for key, local in enumerate(best):
                    score = int(scores[local, key])
                    if score > EMPTY//2 and (key not in winners or score > winners[key][0]):
                        idx = preceding[local]
                        usage = (key//radix[0], key%radix[0]//radix[1], key%radix[1])
                        path = self.recover(prefix[idx, key]%n, idx, pointers, local)
                        winners[key] = (score, path, usage)
        return list(winners.values())

    def replan(self, prefix, feedback, outages):
        first, second = (self.by_dish[day.dishes] for day in prefix)
        scores, pointers = self.tail(feedback["preferred_boost"], set(outages), feedback["rejected_dish_id"], np.array([second]))
        if scores[0] <= EMPTY//2:
            raise ValueError("No safe continuation from the locked menu")
        return self.recover(first, second, pointers, 0)


def join_options(frontiers, quotas):
    states = {(0, 0, 0): (0, {}, {})}
    for group, frontier in frontiers.items():
        updated = {}
        for score, path, usage in frontier:
            for counts, (total, plan, scores) in states.items():
                used = tuple(a+b for a,b in zip(counts, usage))
                if any(n > q for n,q in zip(used, quotas)):
                    continue
                if used not in updated or total+score > updated[used][0]:
                    updated[used] = (total+score, plan | {group: path}, scores | {group: score})
        states = updated
    return max(states.values(), key=lambda item: item[0], default=None)


def optimize(data, model=None, **options):
    """Join cohort frontiers, pruning prefixes by a feasible camp-wide bound."""
    if model is None:
        model = infer(data)
    searches = {c["group_id"]: CohortSearch(data, c, model[c["group_id"]], **options)
                for c in data["cohorts"]}
    quotas = tuple(data["supply"]["phase1_quotas"].values())
    bounds = {g: search.procurement_bound() for g, search in searches.items()}
    ceilings = {g: int(bound.max()) for g, bound in bounds.items()}
    # A first pass looks for an incumbent, widening only if quotas prevent a
    # feasible join. The second pass certifies it with the relaxed upper bounds.
    incumbent = None
    for margin in (70, 180, 400, -EMPTY//2):
        first = {g: search.options(bounds[g], ceilings[g]-margin) for g, search in searches.items()}
        incumbent = join_options(first, quotas)
        if incumbent is not None:
            break
    if incumbent is None:
        raise ValueError("No menu satisfies the joint procurement quotas")
    lower, _, _ = incumbent
    gap = sum(ceilings.values()) - lower
    if gap <= margin:
        return incumbent[1:]
    exact = {g: search.options(bounds[g], ceilings[g]-gap) for g, search in searches.items()}
    _, plan, scores = join_options(exact, quotas)
    return plan, scores


def score_path(path, model, feedback):
    weights, terms, _ = model
    return int(np.sum([d.features for d in path], axis=0) @ weights + np.array(hits(path, feedback)) @ terms)


def intake(portals, groups, skip=()):
    for chart in CHARTS:
        if chart not in skip:
            portals.request(8081, f"/static/{chart}.png")
    for group in groups:
        if group not in skip:
            portals.request(8081, f"/api/messages?group_id={group}")


def confirm_model(portals, plan, model, feedback):
    result = portals.request(8082, "/api/tasting-preview", "POST")
    predicted = {g: score_path(path, model[g], feedback[g]) for g, path in plan.items()}
    if predicted != result["cohort_satisfaction"] or sum(predicted.values()) != result["total_satisfaction"]:
        raise ValueError("The tasting preview differs from the reconstructed model")


def submit(portals, plan, *, skip=(), data=None, model=None, preview=False, view_intake=True):
    if view_intake:
        intake(portals, plan, skip)
    current = portals.request(8082, "/api/plan")
    if not current["locked"]:
        days = range(5) if preview else range(2)
        portals.request(8082, "/api/plan/draft", "PUT", {"slots": list(changes(plan, days))})
        if preview:
            no_feedback = dict.fromkeys(plan, {"preferred_boost": None, "rejected_dish_id": None})
            confirm_model(portals, plan, model, no_feedback)
        portals.request(8082, "/api/phase1/lock", "POST")
    else:
        for change in changes(plan, range(2)):
            group, day, slot, dish = (change[k] for k in ("group_id", "day", "meal_slot", "dish_id"))
            if current["plan"][group][day][slot] != dish:
                raise ValueError("An existing procurement lock differs from this solver's prefix")
    feedback = (portals.request(8081, "/api/taste-feedback")["feedback"] if "feedback" not in skip
                else portals.request(8082, "/api/plan")["feedback"])
    outages = (portals.request(8082, "/api/outages")["outage_categories"] if "outages" not in skip
               else portals.request(8082, "/api/plan")["outage_categories"])
    if model is not None:
        plan = {c["group_id"]: CohortSearch(data, c, model[c["group_id"]]).replan(
            plan[c["group_id"]][:2], feedback[c["group_id"]], outages) for c in data["cohorts"]}
    portals.request(8082, "/api/plan/draft", "PUT", {"slots": list(changes(plan, range(2, 5)))})
    if preview:
        confirm_model(portals, plan, model, feedback)
    portals.request(8082, "/api/phase2/finalize", "POST")
    if "verify" not in skip:
        portals.request(8083, "/api/qc/verify", "POST")
    return portals.request(8083, "/api/qc/export", "POST")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", default="127.0.0.1")
    portals = Portals(parser.parse_args().host)
    intake(portals, ("GRP-GLU", "GRP-GOUT", "GRP-SLIM", "GRP-PREG"))
    data = portals.planning_data()
    model = infer(data)
    plan, optimum = optimize(data, model)
    result = submit(portals, plan, data=data, model=model, preview=True, view_intake=False)
    print(json.dumps({"cohort_optimums": optimum, "camp_optimum": sum(optimum.values()), **result}, indent=2))


if __name__ == "__main__":
    main()
