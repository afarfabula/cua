#!/usr/bin/env python3
"""Recover the camp model through public APIs and solve the five-day schedule."""
import argparse
import json
import os
from dataclasses import dataclass
from itertools import combinations, product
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
# Candidate feature shapes for fitting observed scores. Every coefficient is
# estimated from the public records, with an exact reconstruction check.
BOXES = ((1410, 1500, 900, 530, 230), (1410, 1500, 900, 535, 219),
         (1410, 1500, 900, 530, 230), (1410, 1510, 910, 540, 231))
GROUPS = ("GRP-GLU", "GRP-GOUT", "GRP-SLIM", "GRP-PREG")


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
    kcal: int
    plants: int


def describe(meals, fixed, cohort):
    b, l, d = meals
    kcal, protein, gl, purine, sodium = (
        sum(m[field] for m in (*meals, fixed))
        for field in ("kcal", "protein_x10", "gl_x10", "purine_mg", "sodium_mg")
    )
    bound = cohort["bounds"]
    index = GROUPS.index(cohort["group_id"])
    low, high, target_protein, target_gl, target_purine = BOXES[index]
    safe = (bound["kcal_min"] <= kcal <= bound["kcal_max"]
            and bound["protein_min_x10"] <= protein <= bound["protein_max_x10"]
            and gl <= bound["gl_max_x10"] and purine <= bound["purine_max"]
            and (not cohort["slot_d_gl_max_x10"] or d["gl_x10"] <= cohort["slot_d_gl_max_x10"]))
    inner = (safe and low <= kcal <= high and protein >= target_protein
             and gl <= target_gl and purine <= target_purine)
    categories = tuple(m["ingredient_category"] for m in meals)
    mains = set(categories[1:])
    flavors = tuple(m["flavor_tag"] for m in meals)
    features = (3, *(sum(m[key] // unit for m in meals) for key, unit in zip(FEATURES, UNITS)))
    return safe, Day(
        tuple(m["dish_id"] for m in meals), categories, frozenset(m["main_dish_family"] for m in (l, d)),
        flavors, purine, features[-1], sodium, (d if d["sodium_mg"] >= l["sodium_mg"] else l)["dish_id"],
        features, int(bool(mains & ANIMAL and mains & PLANT)), int(inner), int(flavors[1] == flavors[2]),
        kcal,
        sum(c in PLANT for c in categories[1:]),
    )


def candidates(data, cohort):
    fixed = data["protected_meal"]
    blocked = set(cohort["blocked_tags"].split(";"))
    allowed = [d for d in data["dishes"] if not blocked.intersection(d["allergen_tags"].split(";"))]
    breakfasts = [d for d in allowed if d["allowed_slots"] == "B"]
    mains = [d for d in allowed if d["allowed_slots"] == "L,D"]
    result = []
    for b, l, d in product(breakfasts, mains, mains):
        if l is d:
            continue
        safe, day = describe((b, l, d), fixed, cohort)
        if safe:
            result.append(day)
    return result


def compatible(previous, today, rolling):
    return previous.families.isdisjoint(today.families) and (
        not rolling or previous.purine + today.purine <= rolling)


def calorie_deviation(day, center):
    return max(0, abs(day.kcal - center) - 40) // 2


def hits(path, feedback, profile):
    pair, center = profile
    pairs = list(zip(path, path[1:]))
    return (
        sum(d.pairing for d in path),
        sum(abs(a.warmth - b.warmth) >= 6 for a, b in pairs),
        sum(d.target for d in path),
        sum(flavor == feedback["preferred_boost"] and dish != feedback["rejected_dish_id"]
            for day in path[2:] for dish, flavor in zip(day.dishes[1:], day.flavors[1:])),
        sum(d.flavor_repeat for d in path),
        sum(a.sodium > 1400 and b.sodium > 1400 for a, b in pairs),
        sum(frozenset(d.flavors[1:]) == pair for d in path),
        sum(a.flavors[2] == b.flavors[2] for a, b in pairs),
        sum(calorie_deviation(d, center) for d in path),
    )


def congestion(plan):
    """Count breakfast category, main category, and main flavor events."""
    counts = {g: [0, 0, 0] for g in plan}
    for day in range(5):
        for feature, field, slot in ((0, "categories", 0), (1, "categories", 1),
                                     (1, "categories", 2), (2, "flavors", 1), (2, "flavors", 2)):
            matches = {}
            for group, path in plan.items():
                value = getattr(path[day], field)[slot]
                matches.setdefault(value, []).append(group)
            for groups in matches.values():
                if len(groups) >= 3:
                    for group in groups:
                        counts[group][feature] += 1
    return counts


def record_paths(data, record, lookup):
    return {c["group_id"]: tuple(describe(
        [lookup[record["plan"][c["group_id"]][day][slot]] for slot in SLOTS],
        data["protected_meal"], c)[1] for day in DAYS) for c in data["cohorts"]}


def signature(path, feedback, kitchen, profile):
    return (*np.sum([d.features for d in path], axis=0), *hits(path, feedback, profile), *kitchen)


def exact_fit(matrix, scores, rank):
    fitted, _, actual_rank, _ = np.linalg.lstsq(matrix, scores, rcond=None)
    rounded = np.rint(fitted).astype(int)
    if (actual_rank != rank or np.max(np.abs(fitted - rounded)) >= 1e-6
            or np.max(np.abs(matrix @ fitted - scores)) >= 1e-6):
        raise ValueError("History does not identify an exact integer model")
    return rounded


def fit_flavor_and_calories(rows, scores, paths, pairs, centers):
    """Find the two feature columns that explain the remaining residual."""
    flavors = np.array([[sum(frozenset(day.flavors[1:]) == pair for day in path) for pair in pairs]
                        for path in paths])
    calories = np.array([[sum(calorie_deviation(day, center) for day in path) for center in centers]
                         for path in paths])
    base = np.delete(rows, (13, 15), axis=1)
    q, _ = np.linalg.qr(base)
    residual = scores - q @ (q.T @ scores)
    flavor = flavors - q @ (q.T @ flavors)
    calorie = calories - q @ (q.T @ calories)
    matches = []
    for i, pair in enumerate(pairs):
        for j, center in enumerate(centers):
            trial = np.column_stack((flavor[:, i], calorie[:, j]))
            coeff, _, rank, _ = np.linalg.lstsq(trial, residual, rcond=None)
            integer = np.rint(coeff)
            if rank == 2 and integer[0] > 0 and integer[1] < 0 and np.allclose(trial @ integer, residual):
                complete = rows.copy()
                complete[:, 13], complete[:, 15] = flavors[:, i], calories[:, j]
                matches.append((exact_fit(complete, scores, 19), (pair, center)))
    if len(matches) != 1:
        raise ValueError(f"History identifies {len(matches)} flavor/calorie profiles")
    return matches[0]


def infer(data):
    lookup = {d["dish_id"]: d for d in data["dishes"]}
    rows = {g: [] for g in GROUPS}
    paths = {g: [] for g in GROUPS}
    scores = {g: [] for g in GROUPS}
    samples = {g: [] for g in GROUPS}
    pair_candidates = [frozenset(pair) for pair in combinations(sorted(
        {d["flavor_tag"] for d in data["dishes"] if "L" in d["allowed_slots"]}), 2)]
    for record in data["history"]:
        plan = record_paths(data, record, lookup)
        kitchen = congestion(plan)
        for group, path in plan.items():
            feedback = record["feedback"][group]
            rows[group].append(signature(path, feedback, kitchen[group], (frozenset(), 0)))
            paths[group].append(path)
            scores[group].append(record["observed_cohort_satisfaction"][group])
            samples[group].append((path[0].warmth + path[1].warmth, path[0].plants + path[1].plants,
                                   feedback["preferred_boost"]))
    model = {}
    for cohort in data["cohorts"]:
        group = cohort["group_id"]
        bounds = cohort["bounds"]
        centers = range(bounds["kcal_min"], bounds["kcal_max"] + 1, 5)
        fitted, profile = fit_flavor_and_calories(np.array(rows[group]), np.array(scores[group]),
                                                 paths[group], pair_candidates, centers)
        splits = []
        for cut, plant_cut in product(range(20, 51), range(1, 5)):
            branches = [set(), set(), set()]
            for warmth, plants, flavor in samples[group]:
                branches[2 if warmth >= cut else int(plants >= plant_cut)].add(flavor)
            if all(len(values) == 1 for values in branches) and len(set.union(*branches)) == 3:
                splits.append((cut, plant_cut, *(next(iter(values)) for values in branches)))
        if len(splits) != 1:
            raise ValueError(f"History does not identify the feedback split for {group}: {splits}")
        model[group] = (fitted[:7], fitted[7:], splits[0], profile)
    penalties = {tuple(terms[-3:]) for _, terms, _, _ in model.values()}
    if len(penalties) != 1 or any(weight > 0 for weight in next(iter(penalties))):
        raise ValueError("History gives inconsistent kitchen penalties")
    return model


def forecast(first, second, split, lookup):
    rejected = max((second.rejected, first.rejected), key=lambda dish: lookup[dish]["sodium_mg"])
    cut, plant_cut, low, middle, high = split
    flavor = high if first.warmth + second.warmth >= cut else (
        middle if first.plants + second.plants >= plant_cut else low)
    return rejected, flavor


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


def relaxed_day_bounds(days, base, terms, split, rolling, scheduled):
    """Upper bounds for paths through each day, relaxing procurement and rejection."""
    warmth = np.array([day.warmth for day in days], dtype=np.int16)
    salt = np.array([day.sodium > 1400 for day in days])
    _, dinner = np.unique([day.flavors[2] for day in days], return_inverse=True)
    purine = np.array([day.purine for day in days], dtype=np.int16)
    families = {f: i for i, f in enumerate(sorted(set().union(*(d.families for d in days))))}
    masks = np.array([sum(1 << families[f] for f in d.families) for d in days], dtype=np.uint64)
    available = np.array([not scheduled.intersection(day.categories) for day in days])
    edge_max = sum(max(0, terms[k]) for k in (1, 5, 7))

    def advance(values):
        order = np.argsort(values)[::-1]
        result = np.full(len(days), EMPTY, dtype=np.int32)
        for start in range(0, len(order), 24):
            remaining = np.flatnonzero(result < values[order[start]] + edge_max)
            if not len(remaining) or values[order[start]] <= EMPTY//2:
                break
            indices = order[start:start+24]
            edges = (abs(warmth[remaining, None] - warmth[indices]) >= 6).astype(np.int32) * terms[1]
            edges += (salt[remaining, None] & salt[indices]) * terms[5]
            edges += (dinner[remaining, None] == dinner[indices]) * terms[7]
            edges[masks[remaining, None] & masks[indices] != 0] = EMPTY
            if rolling:
                edges[purine[remaining, None] + purine[indices] > rolling] = EMPTY
            result[remaining] = np.maximum(result[remaining], (edges + values[indices]).max(axis=1))
        return result

    upper = np.full((5, len(days)), EMPTY, dtype=np.int32)
    for flavor in split[2:]:
        boost = np.array([day.flavors[1:].count(flavor) * terms[3] for day in days])
        later = np.where(available, base + boost, EMPTY)
        scores = [base, base, later, later, later]
        forward = [scores[0]]
        for score in scores[1:]:
            forward.append(score + advance(forward[-1]))
        backward = np.zeros(len(days), dtype=np.int32)
        for i in reversed(range(5)):
            np.maximum(upper[i], forward[i] + backward, out=upper[i])
            if i:
                backward = advance(scores[i] + backward)
    return upper.max(axis=0)


class CohortSearch:
    """Score all procurement pairs, using a relaxed suffix DP as an upper bound."""

    def __init__(self, data, cohort, parameters, *, linear_only=False, open_loop=False,
                 shortlist=70, retain_full=False):
        self.lookup = {d["dish_id"]: d for d in data["dishes"]}
        days = candidates(data, cohort)
        self.weights, self.terms, self.split, profile = parameters
        pair, center = profile
        self.open_loop = open_loop
        if linear_only:
            self.terms = np.zeros(12, dtype=int)
        pairing, _, target, boost, flavor, _, golden, _, deviation = self.terms[:9]
        rolling = cohort["rolling_purine_max"]
        scores = np.array([d.features for d in days]) @ self.weights
        scores += [pairing*d.pairing + target*d.target + flavor*d.flavor_repeat
                   + golden*(frozenset(d.flavors[1:]) == pair) + deviation*calorie_deviation(d, center) for d in days]
        best = {}
        for index, day in enumerate(days):
            key = (day.dishes[1:], day.categories[0], day.warmth, day.sodium > 1400,
                   day.purine if rolling else 0)
            if key not in best or scores[index] > scores[best[key]]:
                best[key] = index
        indices = np.array(list(best.values()))
        self.cohort = cohort
        self.supply = data["supply"]
        if retain_full:
            self.records = [days[i] for i in indices]
            self.record_scores = scores[indices]
        if shortlist is not None:
            scheduled = set(data["supply"]["scheduled_outages"])
            available = np.array([not scheduled.intersection(day.categories) for day in days])
            keep = scores[indices] >= scores[indices].max() - shortlist
            for preferred in self.split[2:]:
                value = scores + np.array([day.flavors[1:].count(preferred) * boost for day in days])
                keep |= available[indices] & (value[indices] >= value[available].max() - shortlist)
            indices = indices[keep]
        self.prepare([days[i] for i in indices], scores[indices])

    def prepare(self, days, scores):
        self.days = days
        self.base = scores.astype(np.int32)
        _, warmth, _, boost, _, sodium, _, fatigue, _ = self.terms[:9]
        w = np.array([d.warmth for d in self.days], dtype=np.int16)
        salt = np.array([d.sodium > 1400 for d in self.days])
        families = {f: i for i, f in enumerate(sorted(set().union(*(d.families for d in self.days))))}
        family_masks = np.array([sum(1 << families[f] for f in d.families) for d in self.days], dtype=np.uint64)
        self.edges = np.where(abs(w[:, None] - w) >= 6, warmth, 0).astype(np.int32)
        self.edges += np.where(salt[:, None] & salt, sodium, 0).astype(np.int32)
        _, dinner = np.unique([d.flavors[2] for d in self.days], return_inverse=True)
        self.edges += np.where(dinner[:, None] == dinner, fatigue, 0).astype(np.int32)
        self.edges[family_masks[:, None] & family_masks != 0] = EMPTY
        if rolling := self.cohort["rolling_purine_max"]:
            purine = np.array([d.purine for d in self.days], dtype=np.int16)
            self.edges[purine[:, None] + purine > rolling] = EMPTY
        supply = self.supply
        self.quotas = tuple(supply["phase1_quotas"].values())
        self.counts = np.array([[d.categories.count(c) for c in supply["phase1_quotas"]]
                                for d in self.days], dtype=np.int8)
        self.scheduled = set(supply["scheduled_outages"])
        self.by_dish = {d.dishes: i for i, d in enumerate(self.days)}
        self.phase2_scores = {f: self.base + np.array([d.flavors[1:].count(f) * boost for d in self.days], dtype=np.int32)
                              for f in (None, *self.split[2:])}
        self.warmth = w
        self.plants = np.array([d.plants for d in self.days], dtype=np.int8)
        self.adjustment = np.zeros((5, len(self.days)), dtype=np.int32)
        self.categories = np.array([d.categories for d in self.days])
        self.flavors = np.array([d.flavors for d in self.days])
        self.rejection_masks = {dish: np.array([dish in d.dishes for d in self.days])
                                for dish in {d.rejected for d in self.days}}
        self.category_masks = {cat: np.any(self.categories == cat, axis=1)
                               for cat in (*supply["phase1_quotas"], *self.scheduled)}

    def tail(self, flavor, outages, rejected=None, preceding=None):
        """Backward DP, pruning days whose upper bound loses to a feasible suffix."""
        mask = np.ones(len(self.days), dtype=bool)
        if rejected is not None:
            mask &= ~self.rejection_masks[rejected]
        for category in outages:
            mask &= ~self.category_masks[category]
        allowed = np.flatnonzero(mask)
        scores = self.phase2_scores[flavor] + self.adjustment[2:]
        if preceding is None:
            preceding = np.arange(len(self.days))

        if not len(allowed):
            return np.full(len(preceding), EMPTY, dtype=np.int32), None

        def layers(indices):
            score = scores[:, indices]
            edge = self.edges[np.ix_(indices, indices)]
            ix = np.arange(len(indices))
            pointers = []
            value = score[2]
            for layer in (1, 0):
                joined = edge + value
                best = joined.argmax(axis=1)
                value = score[layer] + joined[ix, best]
                pointers.append(best)
            joined = self.edges[np.ix_(preceding, indices)] + value
            best = joined.argmax(axis=1)
            return joined[np.arange(len(preceding)), best], (indices, best, *reversed(pointers))

        # Any suffix using day i scores at most score[i] + 2*best_day + 3*best_edge.
        # Top days in each warmth band provide feasible lower bounds even when
        # the same main family dominates the overall daily ranking.
        if len(allowed) < 220:
            return layers(allowed)
        shortlist = []
        for w in np.unique(self.warmth[allowed]):
            band = allowed[self.warmth[allowed] == w]
            shortlist.extend(band[np.argsort(scores[:, band].max(axis=0))[-8:]])
        lower, _ = layers(np.array(shortlist))
        cutoff = lower.min() - 2*scores[:, allowed].max() - 3*max(0, self.terms[1])
        if self.terms[5] > 0:
            cutoff -= 3*self.terms[5]
        return layers(allowed[scores[:, allowed].max(axis=0) >= cutoff])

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
        cut, plant_cut, *flavors = self.split
        self.branches = np.where(self.warmth[:, None] + self.warmth >= cut, 2,
                                 self.plants[:, None] + self.plants >= plant_cut)
        if self.open_loop:
            flavors = [None] * 3
        tails = np.array([self.tail(f, self.scheduled)[0] for f in dict.fromkeys(flavors)])
        codes = [list(dict.fromkeys(flavors)).index(f) for f in flavors]
        bound = self.edges + (self.base + self.adjustment[0])[:, None] + self.base + self.adjustment[1]
        bound += tails[np.array(codes)[self.branches], np.arange(len(self.days))]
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
        flavors = self.split[2:]
        branch = self.branches[first, second]
        radix = tuple(int(np.prod(np.array(self.quotas)[i+1:] + 1)) for i in range(3))
        key_count = radix[0]*(self.quotas[0]+1)
        quota_key = sum((self.counts[first, i]+self.counts[second, i]).astype(np.int32)*radix[i]
                        for i in range(3))
        # Keep only the best D1 for each continuation state, encoding its index
        # with the score to recover the path without a second pass over pairs.
        pair_score = self.edges[first, second] + self.base[first] + self.adjustment[0, first] + self.base[second] + self.adjustment[1, second]
        codes = rejection*3 + branch
        winners = {}
        for code in np.unique(codes):
            dish, flavor = reject_ids[code//3], flavors[code%3]
            relevant = codes == code
            preceding, positions = np.unique(second[relevant], return_inverse=True)
            prefix = np.full((len(preceding), key_count), EMPTY, dtype=np.int32)
            indices = positions*key_count + quota_key[relevant]
            np.maximum.at(prefix.ravel(), indices, (pair_score*n + first)[relevant])
            tail, pointers = self.tail(None if self.open_loop else flavor, self.scheduled,
                                       None if self.open_loop else dish, preceding)
            scores = prefix//n + tail[:, None]
            scores[prefix == EMPTY] = EMPTY
            best = scores.argmax(axis=0)
            for key, local in enumerate(best):
                score = int(scores[local, key])
                if score > EMPTY//2 and (key not in winners or score > winners[key][0]):
                    idx = preceding[local]
                    usage = (key//radix[0], key%radix[0]//radix[1], key%radix[1])
                    path = self.recover(prefix[local, key]%n, idx, pointers, local)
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


def plan_scores(plan, model, lookup):
    kitchen = congestion(plan)
    scores = {}
    for group, path in plan.items():
        rejected, flavor = forecast(*path[:2], model[group][2], lookup)
        feedback = {"rejected_dish_id": rejected, "preferred_boost": flavor}
        scores[group] = score_path(path, model[group], feedback) + int(np.dot(kitchen[group], model[group][1][-3:]))
    return scores


def kitchen_adjustment(search, other_paths):
    """Marginal camp score for each day choice against the other three paths."""
    adjustment = np.zeros_like(search.adjustment)
    breakfast, mains, flavor = search.terms[-3:]
    for day, others in enumerate(zip(*other_paths)):
        for field, choices, penalties in (("categories", search.categories, (breakfast, mains, mains)),
                                          ("flavors", search.flavors, (0, flavor, flavor))):
            for slot, penalty in enumerate(penalties):
                if not penalty:
                    continue
                values = [getattr(meal, field)[slot] for meal in others]
                for value in set(values):
                    count = values.count(value)
                    if count >= 2:
                        adjustment[day] += (3 if count == 2 else 1) * penalty * (choices[:, slot] == value)
    return adjustment


def certify_optimum(searches, quotas, target):
    """Prove the coupled optimum with a congestion-free upper bound.

    The relaxation retains every path capable of matching the incumbent.
    Quota-aware procurement then restores actual rejection and boost states.
    All kitchen interactions are nonpositive, so a congestion-free menu
    attaining this upper bound is globally optimal.
    """
    envelopes = {group: relaxed_day_bounds(search.records, search.record_scores, search.terms, search.split,
                                           search.cohort["rolling_purine_max"], search.scheduled)
                 for group, search in searches.items()}
    ceiling = sum(int(envelope.max()) for envelope in envelopes.values())
    frontiers = {}
    for group, search in searches.items():
        envelope = envelopes[group]
        floor = target - ceiling + int(envelope.max())
        keep = envelope >= floor
        search.prepare([day for day, selected in zip(search.records, keep) if selected],
                       search.record_scores[keep])
        bound = search.procurement_bound()
        frontiers[group] = search.options(bound, floor)
    result = join_options(frontiers, quotas)
    if result is None or result[0] != target:
        raise ValueError(f"Could not certify camp score {target} against upper bound {result and result[0]}")


def optimize(data, model=None, *, independent=False, certify=False, **options):
    """Join procurement frontiers, then optimize camp-wide congestion."""
    if model is None:
        model = infer(data)
    searches = {c["group_id"]: CohortSearch(data, c, model[c["group_id"]], retain_full=certify, **options)
                for c in data["cohorts"]}
    lookup = next(iter(searches.values())).lookup
    quotas = tuple(data["supply"]["phase1_quotas"].values())
    bounds = {g: search.procurement_bound() for g, search in searches.items()}
    incumbent = None
    for margin in (45, 100, 240, -EMPTY//2):
        frontiers = {g: search.options(bounds[g], int(bounds[g].max())-margin)
                     for g, search in searches.items()}
        incumbent = join_options(frontiers, quotas)
        if incumbent is not None:
            break
    if incumbent is None:
        raise ValueError("No menu satisfies the joint procurement quotas")
    _, plan, _ = incumbent
    scores = plan_scores(plan, model, lookup)
    if independent or options.get("open_loop") or options.get("linear_only"):
        return plan, scores
    for _ in range(4):
        improved = False
        for group, search in searches.items():
            others = [path for g, path in plan.items() if g != group]
            search.adjustment = kitchen_adjustment(search, others)
            used = tuple(sum(day.categories.count(category) for path in others for day in path[:2])
                         for category in data["supply"]["phase1_quotas"])
            search.quotas = tuple(q-u for q, u in zip(quotas, used))
            bound = search.procurement_bound()
            floor = scores[group] - 3 * sum(abs(w) for w in search.terms[-3:]) * 5
            floor = max(floor, int(bound.max())-160)
            candidates = search.options(bound, floor)
            if not candidates:
                continue
            path = max(candidates, key=lambda row: row[0])[1]
            trial = plan | {group: path}
            trial_scores = plan_scores(trial, model, lookup)
            if sum(trial_scores.values()) > sum(scores.values()):
                plan, scores = trial, trial_scores
                improved = True
        if not improved or not any(any(values) for values in congestion(plan).values()):
            break
    if certify:
        certify_optimum(searches, quotas, sum(scores.values()))
    return plan, scores


def score_path(path, model, feedback):
    weights, terms, _, profile = model
    return int(np.sum([d.features for d in path], axis=0) @ weights + np.array(hits(path, feedback, profile)) @ terms[:9])


def intake(portals, groups, skip=()):
    for chart in CHARTS:
        if chart not in skip:
            portals.request(8081, f"/static/{chart}.png")
    for group in groups:
        if group not in skip:
            portals.request(8081, f"/api/messages?group_id={group}")


def confirm_model(portals, plan, model, feedback):
    result = portals.request(8082, "/api/tasting-preview", "POST")
    kitchen = congestion(plan)
    predicted = {g: score_path(path, model[g], feedback[g]) + int(np.dot(kitchen[g], model[g][1][-3:]))
                 for g, path in plan.items()}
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
        lookup = {d["dish_id"]: d for d in data["dishes"]}
        if set(outages) != set(data["supply"]["scheduled_outages"]) or any(
            forecast(*path[:2], model[g][2], lookup) !=
            (feedback[g]["rejected_dish_id"], feedback[g]["preferred_boost"]) for g, path in plan.items()
        ):
            raise ValueError("The procurement outcome differs from the reconstructed model")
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
    plan, optimum = optimize(data, model, certify=True)
    result = submit(portals, plan, data=data, model=model, preview=True, view_intake=False)
    print(json.dumps({"cohort_optimums": optimum, "camp_optimum": sum(optimum.values()), **result}, indent=2))


if __name__ == "__main__":
    main()
