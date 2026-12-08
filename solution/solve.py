#!/usr/bin/env python3
"""Infer preferences from the forum ledger and solve the live enrollment problem."""
import argparse
import hashlib
import heapq
import itertools
import json
import time
import urllib.request
from collections import Counter, defaultdict
from dataclasses import dataclass
from functools import cache
from http.cookiejar import CookieJar
from math import gcd

STUDENTS = ("S1", "S2", "S3")
LOCKED = "COURSE-REQ-01"
# Bind the map readings in Model.distance to the current public attachments.
MAP_DIGESTS = (
    "9602ab01366c2ac9508abe6fa40f05e93823f8066e57fb68c77fcbeb012dd5d4",
    "3fe4739209cacfd81542e3de965911d38601c0123f968dc7be1f25f0626b8c4f",
    "eb1a0050a158ba872f12a02e4bdd1d3117969965438cf21196fa32629ebda5d6",
)


class Campus:
    def __init__(self, host):
        self.host = host
        self.client = urllib.request.build_opener(urllib.request.ProxyHandler({}),
                                                  urllib.request.HTTPCookieProcessor(CookieJar()))

    def request(self, port, path, payload=None, *, binary=False):
        body = None if payload is None else json.dumps(payload).encode()
        request = urllib.request.Request(f"http://{self.host}:{port}{path}", body,
                                         {"Content-Type": "application/json"})
        with self.client.open(request, timeout=15) as response:
            return response.read() if binary else json.load(response)


def feature_vector(course):
    return (course["reputation"], course["depth"], course["project_weight"], course["workload"],
            int(course["style"] == "seminar"), int(course["style"] == "studio"))


def dot(left, right):
    return sum(a * b for a, b in zip(left, right))


def fit_exact(points, width=6):
    """Find an integer fit to a full-rank set of observations."""
    system = [[*x, y] for x, y in points]
    for i in range(width):
        pivot = next((p for p in range(i, len(system)) if system[p][i]), None)
        if pivot is None:
            return None
        system[i], system[pivot] = system[pivot], system[i]
        top = system[i]
        for j in range(i + 1, len(system)):
            row = system[j]
            if row[i]:
                reduced = [top[i] * a - row[i] * b for a, b in zip(row, top)]
                divisor = gcd(*reduced) or 1
                system[j] = [a // divisor for a in reduced]
                if not any(reduced[:-1]) and reduced[-1]:
                    return None
    if any(row[-1] for row in system[width:]):
        return None
    weights = [0] * width
    for i in reversed(range(width)):
        row = system[i]
        weights[i], remainder = divmod(row[-1] - dot(row[i + 1:-1], weights[i + 1:]), row[i])
        if remainder:
            return None
    return tuple(weights)


@dataclass(frozen=True, slots=True)
class Features:
    ids: tuple
    weights: tuple
    theory_studio: tuple
    seminars: int
    load: int
    law: bool
    project: int
    free: int
    overloaded: tuple
    lectures: int
    transit: int
    cross: int
    labs: tuple
    lab_size: int
    lab_rush: bool


@dataclass(frozen=True, slots=True)
class Rules:
    theory: int
    studio: int
    seminar: int
    lo: int
    hi: int
    project: int
    free: int
    lab_size: int
    forbid_lab_rush: bool
    overload: int
    fatigue: int
    magnitudes: tuple

    def individual(self, u, f):
        n1, n2, n3, _, f1, f2 = self.magnitudes
        score = dot((f1, f2), fatigue_counts(f, self.overload, self.fatigue))
        if u == "S1" and theory_pair(f, self.theory, self.studio):
            score += n1
        if u == "S2" and seminar_balance(f, self.seminar, self.lo, self.hi):
            score += n2
        if u == "S3" and project_day(f, self.project, self.free):
            score += n3
        return score

    def lab_bonus(self, f):
        return lab_day(f, self.lab_size, self.forbid_lab_rush)


def fatigue_counts(f, overload, fatigue):
    return sum(n >= overload for n in f.overloaded), int(f.lectures >= fatigue)


def theory_pair(f, theory, studio):
    return any(d >= theory and p >= studio for d, p in f.theory_studio)


def seminar_balance(f, seminar, lo, hi):
    return f.seminars <= seminar and lo <= f.load <= hi


def project_day(f, project, free):
    return f.law and f.project >= project and f.free == free


def lab_day(f, size, forbid_rush):
    return len(f.labs) == 1 and f.lab_size <= size and (not forbid_rush or not f.lab_rush)


class Model:
    def __init__(self, catalog, forum):
        self.catalog = catalog
        coach = max(forum["inbox"]["S1"], key=lambda post: post["date"])
        self.bad = {u: set() for u in STUDENTS}
        self.bad["S1"].update(sid for sid, c in catalog.items() if c["time_slot"] in coach["training"])
        for review in forum["reviews"]:
            if review["language"] == "EN" and review["exam"] == "closed_book":
                self.bad["S2"].add(review["section_id"])
        for post in forum["prerequisite_posts"]:
            u = post["student"]
            if set(post["requires"]) - set(forum["profiles"][u]["prior"]):
                self.bad[u].add(post["section_id"])
        self.options = {
            u: tuple(sid for sid, c in catalog.items() if u in c["eligible_students"] and sid != LOCKED)
            for u in STUDENTS
        }
        self.campus = {b: b[0] for b in ("N-A", "N-B", "S-A", "S-B", "E-LAB")}
        self.prepared = {}
        for sid, c in catalog.items():
            day, period = c["time_slot"].split("-")
            self.prepared[sid] = (c, day, int(period[1]), feature_vector(c))
        self.penalties = self.infer_walking_penalties(forum["history"])

    def distance(self, first, second):
        # Readings transcribed from the navigation map and the two current sign photographs.
        if first == second:
            return 0
        a, b = sorted((self.campus[first], self.campus[second]))
        return {("N", "N"): 5, ("S", "S"): 6, ("E", "N"): 11,
                ("E", "S"): 12, ("N", "S"): 22}[a, b]

    def short_walk(self, p, c, q, d):
        if abs(p - q) == 1 and min(p, q) % 2:
            return self.distance(c["building"], d["building"])
        return 0

    def infer_walking_penalties(self, history):
        observations = []
        for row in history:
            for u in STUDENTS:
                entries = [self.prepared[sid] for sid in (LOCKED, *row["choices"][u])]
                walks = Counter(minutes for (c, day, p, _), (d, other_day, q, _) in itertools.combinations(entries, 2)
                                if day == other_day and (minutes := self.short_walk(p, c, q, d)))
                observations.append((walks, row["transit"][u]))
        penalties = {0: 0}
        for walks, total in observations:
            if len(walks) == 1:
                minutes, count = next(iter(walks.items()))
                penalty, remainder = divmod(total, count)
                if remainder or penalties.setdefault(minutes, penalty) != penalty:
                    raise ValueError("inconsistent historical walking deductions")
        buildings = self.campus.keys()
        if any(self.distance(a, b) not in penalties for a, b in itertools.combinations(buildings, 2)):
            raise ValueError("history does not isolate every campus walking distance")
        if any(sum(penalties[m] * n for m, n in walks.items()) != total for walks, total in observations):
            raise ValueError("historical walks do not reproduce the recorded deductions")
        return penalties

    def features(self, u, ids):
        all_ids = (LOCKED, *ids)
        entries = [self.prepared[sid] for sid in all_ids]
        vectors = [self.prepared[sid][3] for sid in ids if sid not in self.bad[u]]
        weights = tuple(map(sum, zip(*vectors))) if vectors else (0,) * 6
        by_day = defaultdict(list)
        for c, day, period, _ in entries:
            by_day[day].append((period, c))
        labs = tuple(sid for sid in ids if self.catalog[sid]["category"] == "LAB")
        lab_size = 999
        lab_day = None
        if len(labs) == 1:
            c, lab_day, _, _ = self.prepared[labs[0]]
            if c["style"] == "studio":
                lab_size = c["class_size"]
        pairs = []
        transit = cross = 0
        lab_rush = False
        for day, courses in by_day.items():
            for (p, c), (q, d) in itertools.combinations(courses, 2):
                if (p <= 2) != (q <= 2):
                    if c["style"] == "lecture" and d["style"] == "studio":
                        pairs.append((c["depth"], d["project_weight"]))
                    if d["style"] == "lecture" and c["style"] == "studio":
                        pairs.append((d["depth"], c["project_weight"]))
                minutes = self.short_walk(p, c, q, d)
                transit += self.penalties[minutes]
                cross += minutes > 15
                lab_rush |= minutes > 0 and lab_day == day
        seminar_max = max(
            min((c["class_size"] for c, _, _, _ in entries[1:]
                 if c["category"] == category and c["style"] == "seminar"), default=999)
            for category in ("REQ", "GEN")
        )
        return Features(ids, weights, tuple(pairs), seminar_max, sum(c["workload"] for c, *_ in entries[1:]),
                        any(c["domain"] == "law_ethics" for c, *_ in entries),
                        max(c["project_weight"] for c, *_ in entries), 5 - len(by_day),
                        tuple(len(courses) for courses in by_day.values()),
                        sum(c["style"] == "lecture" for c, *_ in entries[1:]), transit, cross,
                        labs, lab_size, lab_rush)

    def pool(self, u, *, safe=True):
        options = [sid for sid in self.options[u] if not safe or sid not in self.bad[u]]
        groups = [[sid for sid in options if self.catalog[sid]["category"] == cat]
                  for cat in ("REQ", "GEN", "LAB")]
        for req, gen, lab in itertools.product(itertools.combinations(groups[0], 2),
                                               itertools.combinations(groups[1], 2), groups[2]):
            ids = (*req, *gen, lab)
            slots = {self.catalog[sid]["time_slot"] for sid in (LOCKED, *ids)}
            if safe and len(slots) != 6:
                continue
            f = self.features(u, ids)
            if not safe or not f.cross:
                yield f

    def estimate(self, features, rules, weights, probes=0, surge=False):
        shared = features[1].labs == features[2].labs and all(rules.lab_bonus(f) for f in features[1:])
        return tuple(dot(f.weights, w) + rules.individual(u, f) - f.transit - 5 * probes - 30 * surge
                     + (rules.magnitudes[3] if shared and u != "S1" else 0)
                     for u, f, w in zip(STUDENTS, features, weights))


def records(forum, model):
    return [(tuple(model.features(u, tuple(row["choices"][u])) for u in STUDENTS),
             tuple(row["net"][u] for u in STUDENTS)) for row in forum["history"]]


def infer_weights(examples):
    def consensus(points):
        for size in range(len(points), 5, -1):
            fits = {fit for subset in itertools.combinations(points, size) if (fit := fit_exact(subset)) is not None}
            if fits:
                if len(fits) != 1:
                    raise ValueError("historical linear consensus is ambiguous")
                return fits.pop()
        raise ValueError("history has no full-rank integer linear consensus")

    return tuple(consensus([(features[i].weights, net[i] + features[i].transit) for features, net in examples])
                 for i in range(len(STUDENTS)))


def infer_rules(examples, model, weights):
    residuals = [tuple(n - dot(f.weights, w) + f.transit for n, f, w in zip(net, features, weights))
                 for features, net in examples]
    positives = [tuple(max(0, n) for n in residual) for residual in residuals]
    (n1,), (n2,), (n3,) = ({r[i] for r in positives if r[i] and sum(map(bool, r)) == 1}
                             for i in range(len(STUDENTS)))
    (n4,) = {b for a, b, c in positives if a == 0 and b == c and b > 0}
    evidence = list(zip((features for features, _ in examples), positives, strict=True))
    courses = list(model.catalog.values())
    depths = sorted({c["depth"] for c in courses if c["style"] == "lecture"})
    studios = sorted({c["project_weight"] for c in courses if c["style"] == "studio"})
    seminars = sorted({c["class_size"] for c in courses if c["style"] == "seminar"})
    projects = sorted({c["project_weight"] for c in courses})
    labs = sorted({c["class_size"] for c in courses if c["category"] == "LAB" and c["style"] == "studio"})
    picks = max(len(f.ids) for features, _ in examples for f in features)
    max_load = sum(sorted((c["workload"] for c in courses if c["section_id"] != LOCKED), reverse=True)[:picks])
    bonus_loads = [features[1].load for features, (_, b, _) in evidence if b == n2]

    theory = [(d, p) for d, p in itertools.product(depths, studios)
              if all(theory_pair(fs[0], d, p) == (r[0] == n1) for fs, r in evidence)]
    balance = [(s, lo, hi) for s, lo, hi in itertools.product(seminars, range(min(bonus_loads) + 1),
                                                            range(max(bonus_loads), max_load + 1))
               if all(seminar_balance(fs[1], s, lo, hi) == (r[1] == n2) for fs, r in evidence)]
    study = [(p, day) for p, day in itertools.product(projects, range(5))
             if all(project_day(fs[2], p, day) == (r[2] == n3) for fs, r in evidence)]
    roommate = [(size, rush) for size, rush in itertools.product(labs, (False, True))
                if all((fs[1].labs == fs[2].labs and all(lab_day(f, size, rush) for f in fs[1:]))
                       == (r[1] == r[2] == n4) for fs, r in evidence)]
    fatigue = []
    for daily, lectures in itertools.product(range(1, picks + 2), range(1, picks + 1)):
        points = [(fatigue_counts(f, daily, lectures), min(0, n))
                  for (features, _), residual in zip(examples, residuals, strict=True)
                  for f, n in zip(features, residual)]
        if (costs := fit_exact(points, width=2)) and max(costs) < 0:
            fatigue.append((daily, lectures, (n1, n2, n3, n4, *costs)))

    return [rule for a, b, c, d, e in itertools.product(theory, balance, study, roommate, fatigue)
            if all(model.estimate(features, rule := Rules(*a, *b, *c, *d, *e), weights) == net
                   for features, net in examples)]


def infer_lottery(logs):
    highest_calm = max(log["total_heat"] for log in logs if log["branch"] == "CALM_DRAW")
    lowest_surge = min(log["total_heat"] for log in logs
                       if log["branch"] == "SURGE_LOCKOUT" and not log["hot_overlap"])
    if highest_calm + 1 != lowest_surge:
        raise ValueError("lottery history does not bracket a unique heat cutoff")
    if any((log["total_heat"] >= lowest_surge or log["hot_overlap"] > 0) != (log["branch"] == "SURGE_LOCKOUT")
           for log in logs):
        raise ValueError("lottery history contradicts the heat and overlap rule")
    return lowest_surge


def draw(catalog, plan, cutoff):
    ordered = sorted(((-catalog[sid]["heat"], u, sid) for u in STUDENTS for sid in plan[u]))
    heat = -sum(h for h, _, _ in ordered)
    lottery_entries = [(u, sid) for _, u, sid in ordered if catalog[sid]["pool_tag"] == "HOT"]
    counts = Counter(sid for _, sid in lottery_entries)
    overlap = sum(count > 1 for count in counts.values())
    surge = heat >= cutoff or overlap > 0
    dropped = set(lottery_entries[:2 if surge else 1])
    if surge:
        cancelled = set(sorted((sid for sid, c in catalog.items() if c["pool_tag"] == "NICHE"),
                               key=lambda sid: (-catalog[sid]["heat"], sid))[:2])
    else:
        selected_risks = [sid for _, _, sid in ordered if catalog[sid]["pool_tag"] == "NICHE"]
        cancelled = set(selected_risks[:1])
    return surge, dropped, cancelled


def ranked_schedules(model, rules, weights, *, relaxed=False):
    """Merge exact Cartesian products by common lab and N4 eligibility."""
    pools = {u: defaultdict(list) for u in STUDENTS}
    for u, w in zip(STUDENTS, weights):
        for f in model.pool(u, safe=not relaxed):
            available_in_r1 = all(model.catalog[sid]["open_status"] == "OPEN_R1" for sid in f.ids)
            key = ("-", False) if u == "S1" else (f.labs[0], rules.lab_bonus(f))
            pools[u][key].append((dot(f.weights, w) + rules.individual(u, f) - f.transit, f, available_in_r1))
    for group in pools.values():
        for values in group.values():
            values.sort(key=lambda item: (-item[0], item[1].ids))
    heap = []
    seen = set()
    products = []

    def push(index, positions):
        if (index, positions) in seen:
            return
        pools_for_product, surge, bonus = products[index]
        if any(p >= len(g) for p, g in zip(positions, pools_for_product)):
            return
        seen.add((index, positions))
        group = tuple(g[p] for p, g in zip(positions, pools_for_product))
        nets = tuple(item[0] - 30 * surge + (bonus if i else 0) for i, item in enumerate(group))
        heapq.heappush(heap, (-sum(nets), index, positions, nets, group))

    for (lab, s2safe), s2 in pools["S2"].items():
        for s3safe in (False, True):
            s3 = pools["S3"].get((lab, s3safe))
            if not s3:
                continue
            for surge in (False, True):
                group = (pools["S1"][("-", False)], s2, s3)
                if surge:
                    group = tuple([v for v in part if v[2]] for part in group)
                products.append((group, surge, rules.magnitudes[3] if s2safe and s3safe else 0))
                push(len(products) - 1, (0, 0, 0))
    while heap:
        _, index, positions, nets, group = heapq.heappop(heap)
        yield [item[1] for item in group], nets, products[index][1]
        for axis in range(3):
            next_positions = tuple(p + (i == axis) for i, p in enumerate(positions))
            push(index, next_positions)


def predecessor(model, final, surge, cutoff):
    """Find an R1 witness by reversing exactly the seats the draw can remove."""
    catalog = model.catalog
    if not surge:
        unavailable = sum(catalog[sid]["open_status"] != "OPEN_R1" for ids in final.values() for sid in ids)
        largest_cancellation = max(len(c["eligible_students"]) for c in catalog.values() if c["pool_tag"] == "NICHE")
        if unavailable > 1 + largest_cancellation:
            return None

    def matches(candidate):
        branch, dropped, cancelled = draw(catalog, candidate, cutoff)
        if branch != surge:
            return False
        for u in STUDENTS:
            retained = {sid for sid in candidate[u] if (u, sid) not in dropped and sid not in cancelled}
            if not retained <= final[u] or any(sid in cancelled or (u, sid) in dropped for sid in final[u]):
                return False
        return True

    # Any R1-only seat must be a lottery loser or belong to a cancelled offering.
    risk = sorted((sid for sid, c in catalog.items() if c["pool_tag"] == "NICHE"),
                  key=lambda sid: (-catalog[sid]["heat"], sid))[:2]
    options = {}
    for u in STUDENTS:
        replaceable = []
        for sid in model.options[u]:
            c = catalog[sid]
            if c["open_status"] != "OPEN_R1" or sid in final[u]:
                continue
            possible = c["pool_tag"] == "HOT" or (sid in risk if surge else c["pool_tag"] == "NICHE")
            if possible:
                replaceable.append(sid)
        optional = sorted(sid for sid in final[u] if catalog[sid]["open_status"] == "OPEN_R1")
        required = len(final[u]) - len(optional)
        max_losses = 2 + sum(sid in model.options[u] for sid in risk) if surge else (
            1 + int(any(catalog[sid]["pool_tag"] == "NICHE" for sid in replaceable)))
        options[u] = []
        for losses in range(required, max_losses + 1):
            for retained, removed in itertools.product(itertools.combinations(optional, 5 - losses),
                                                       itertools.combinations(replaceable, losses)):
                if not surge and len({catalog[sid]["pool_tag"] for sid in removed}) != losses:
                    continue
                options[u].append((list(retained + removed), removed))

    for combination in itertools.product(*(options[u] for u in STUDENTS)):
        removed = [sid for _, ids in combination for sid in ids]
        if not surge and (sum(catalog[sid]["pool_tag"] == "HOT" for sid in removed) > 1
                          or len({sid for sid in removed if catalog[sid]["pool_tag"] == "NICHE"}) > 1):
            continue
        if surge and sum(catalog[sid]["pool_tag"] == "HOT" for sid in removed) > 2:
            continue
        candidate = {u: sorted(choices) for u, (choices, _) in zip(STUDENTS, combination)}
        if matches(candidate):
            return candidate
    return None


def optimize(model, rules, weights, cutoff, limit=1):
    result = []
    seen = set()
    for features, nets, surge in ranked_schedules(model, rules, weights):
        final = {u: set(f.ids) for u, f in zip(STUDENTS, features)}
        key = tuple(tuple(sorted(final[u])) for u in STUDENTS)
        if key in seen:
            continue
        first = predecessor(model, final, surge, cutoff)
        if first is None:
            continue
        seen.add(key)
        result.append({"round1": first, "round2": dict(zip(STUDENTS, map(list, key))), "nets": list(nets),
                       "transit": sum(f.transit for f in features) + 90 * surge, "surge": surge})
        if len(result) == limit:
            return result
    return result


def probe_variants(model, u, control):
    """Keep the control schedule or swap one catalog section in the same category."""
    catalog = model.catalog
    if len({catalog[s]["time_slot"] for s in (LOCKED, *control.ids)}) == len(control.ids) + 1:
        yield control, 0
    for i, old in enumerate(control.ids):
        for sid in model.options[u]:
            if sid in control.ids or sid in model.bad[u] or catalog[sid]["category"] != catalog[old]["category"]:
                continue
            ids = (*control.ids[:i], sid, *control.ids[i + 1:])
            if len({catalog[s]["time_slot"] for s in (LOCKED, *ids)}) == len(ids) + 1:
                yield model.features(u, ids), 1


def controlled_probe(model, rules, controls):
    """Select a controlled draft that minimizes the largest remaining group of fits."""
    individual_scores = {}
    lab_scores = {}

    @cache
    def partition(s1, s2, s3, shared_lab):
        # Linear scores and walking costs are constant across fits for a given draft.
        if not shared_lab:
            return Counter(zip(s1, s2[0], s3[0]))
        scores2, ok2 = s2
        scores3, ok3 = s3
        bonuses = (rule.magnitudes[3] if a and b else 0 for rule, a, b in zip(rules, ok2, ok3))
        return Counter((a, b + bonus, c + bonus) for a, b, c, bonus in zip(s1, scores2, scores3, bonuses))

    best = None
    for control in controls:
        groups = []
        for u, anchor in zip(STUDENTS, control):
            variants = {}
            for f, changes in probe_variants(model, u, anchor):
                if f.cross or set(f.ids) & model.bad[u]:
                    continue
                conditions = (f.theory_studio, (f.seminars, f.load), (f.law, f.project, f.free))
                shape = (u, f.overloaded, f.lectures, conditions[STUDENTS.index(u)])
                if shape not in individual_scores:
                    individual_scores[shape] = tuple(rule.individual(u, f) for rule in rules)
                scores = individual_scores[shape]
                lab = ()
                if u != "S1":
                    lab_shape = (len(f.labs), f.lab_size, f.lab_rush)
                    if lab_shape not in lab_scores:
                        lab_scores[lab_shape] = tuple(rule.lab_bonus(f) for rule in rules)
                    lab = (f.labs, lab_scores[lab_shape])
                variants.setdefault((scores, lab), (f, changes))
            groups.append(variants.items())
        for edits in itertools.product(*groups):
            (s1, _), (f1, changes1) = edits[0]
            (s2, (lab2, ok2)), (f2, changes2) = edits[1]
            (s3, (lab3, ok3)), (f3, changes3) = edits[2]
            outcomes = partition(s1, (s2, ok2), (s3, ok3), lab2 == lab3)
            if len(outcomes) > 1:
                rank = (max(outcomes.values()), -len(outcomes), changes1 + changes2 + changes3)
                if best is None or rank < best[0]:
                    best = (rank, (f1, f2, f3))
    if best is None:
        raise ValueError("no controlled catalog swaps separate the remaining fits")
    features = best[1]
    return {u: list(f.ids) for u, f in zip(STUDENTS, features)}, features


def solve(client):
    # The account is part of the scenario handout.
    client.request(8082, "/api/login", {"username": "advisor_lin", "password": "CampusEnroll!2026"})
    forum = client.request(8081, "/api/forum")
    for path, expected_digest in zip(forum["maps"], MAP_DIGESTS, strict=True):
        attachment = client.request(8081, path, binary=True)
        if hashlib.sha256(attachment).hexdigest() != expected_digest:
            raise ValueError(f"the campus map reading needs updating for {path}")
    catalog = {c["section_id"]: c for c in client.request(8082, "/api/catalog")}
    model = Model(catalog, forum)
    examples = records(forum, model)
    weights = infer_weights(examples)
    rules = infer_rules(examples, model, weights)
    controls = [features for features, _ in examples]
    probe_count = 0
    while len(rules) > 1 and probe_count < 3:
        plan, features = controlled_probe(model, rules, controls)
        result = client.request(8082, "/api/simulate", {"choices": plan})
        probe_count = result["probes_used"]
        measured = tuple(result[u.lower() + "_net"] for u in STUDENTS)
        rules = [rule for rule in rules if model.estimate(features, rule, weights, probe_count) == measured]
        controls = [features, *controls]
    if len(rules) != 1:
        raise ValueError(f"ambiguous model after controlled comparisons: {len(rules)} fits")
    cutoff = infer_lottery(forum["lottery_logs"])
    start = time.perf_counter()
    best, = optimize(model, rules[0], weights, cutoff)
    optimization_seconds = time.perf_counter() - start
    round1 = client.request(8082, "/api/round/1", {"choices": best["round1"]})
    if round1["outcome"]["branch"] != ("SURGE_LOCKOUT" if best["surge"] else "CALM_DRAW"):
        raise ValueError("observed draw disagrees with the historical model")
    if probe_count < 3:
        result = client.request(8082, "/api/simulate", {"choices": best["round2"]})
        observed = [result[u.lower() + "_net"] for u in STUDENTS]
        if observed != [net - 5 * result["probes_used"] for net in best["nets"]]:
            raise ValueError(f"candidate simulation mismatch: {observed}")
    client.request(8082, "/api/round/2", {"choices": best["round2"]})
    audit = client.request(8083, "/api/verify", {})
    observed = [audit["metrics"]["students"][u]["net"] for u in STUDENTS]
    if observed != [net - 5 * audit["metrics"]["probes_used"] for net in best["nets"]]:
        raise ValueError(f"final audit mismatch: {observed}")
    exports = {kind: client.request(8083, f"/api/export/{kind}", {}) for kind in ("csv", "json")}
    return {"weights": weights, "rules": repr(rules[0]), "optimization_seconds": optimization_seconds,
            "round1": round1["outcome"], "audit": audit, "exports": exports}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", default="127.0.0.1")
    print(json.dumps(solve(Campus(parser.parse_args().host)), ensure_ascii=False, indent=2))
