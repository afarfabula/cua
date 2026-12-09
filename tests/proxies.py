"""Surface and approximate-model baselines for the calibration gate."""
from collections import defaultdict
from itertools import combinations, permutations, product
from random import Random

import numpy as np

from catalog import FEATURES, TRACKS
from engine import GROUPS, SLOTS, WAVE1, public_result, run
from model import fit_linear, row


CLINICAL_STEREOTYPES = (
    ((1, 0, 0, 0, 1), (0, 1, 0, 1, 0), (0, 0, 1, 1, -1)),
    ((2, 0, 0, 0, 1), (0, 2, 0, 1, 0), (0, -1, 1, 0, -1)),
    ((1, 0, -1, 0, 1), (-1, 1, 0, 1, 0), (0, 0, 2, 1, -1)),
    ((1, 0, 0, 1, 0), (0, 1, 0, 0, 1), (0, 0, 1, 1, 0)),
)


class Surface:
    def __init__(self, catalog, doctor_weights, half_bonus, home_bonus, *, hub_bonus=0,
                 history=None, history_bonus=0, seed=0):
        self.catalog = catalog
        self.patients = catalog["patients"]
        self.mins = [p["consult_mins"] for p in self.patients]
        self.caps = [s["session_cap"] + (s["session_id"] == "D5_PM") for s in catalog["sessions"]]
        self.budgets = [s["base_minutes"] + (45 if s["session_id"] == "D5_PM" else 0)
                        for s in catalog["sessions"]]
        self.choices = []
        self.weights = []
        self.order = list(range(18))
        Random(seed).shuffle(self.order)
        for i, p in enumerate(self.patients):
            choices = []
            weights = []
            for j, s in enumerate(catalog["sessions"]):
                d = catalog["doctors"][j // 2]
                if not ((p["fragile_mobility"] and d["room_no"] in {"302", "405"}) or
                        (p["fasting_lab"] and s["session_id"] == "D3_AM") or
                        (p["cardiac_stress"] and s["session_id"] == "D6_PM")):
                    choices.append(j)
                weights.append(sum(d[name] * w for name, w in zip(FEATURES, doctor_weights[TRACKS.index(p["track"])]))
                               + home_bonus * (d["home_track"] == p["track"])
                               + half_bonus * (s["half_day"] == p["preferred_half"])
                               + hub_bonus * (s["session_id"] == "D5_PM" and p["wave"] == 2)
                               + history_bonus * (history is not None and history.get(GROUPS[i]) == SLOTS[j]))
            self.choices.append(choices)
            self.weights.append(weights)

    def build(self):
        first = [i for i, p in enumerate(GROUPS) if p in WAVE1]
        slots = [{d: max((s for s in self.choices[i] if s // 2 == d and s != 9),
                        key=self.weights[i].__getitem__, default=None) for d in range(6)} for i in first]
        candidates = [tuple(slots[j][d] for j, d in enumerate(permutation))
                      for permutation in permutations(range(6))]
        starts = sorted((x for x in candidates if None not in x),
                        key=lambda a: sum(self.weights[i][s] for i, s in zip(first, a)), reverse=True)
        regular = sorted((i for i in self.order if i not in first), key=lambda i: len(self.choices[i]))
        for start in starts:
            assignment = dict(zip(first, start))
            load = [45] + [0] * 11
            counts = [1] + [0] * 11
            for i, s in assignment.items():
                counts[s] += 1
                load[s] += self.mins[i]
            for i in regular:
                possible = [s for s in self.choices[i] if counts[s] < self.caps[s]
                            and load[s] + self.mins[i] <= self.budgets[s]]
                if not possible:
                    break
                s = max(possible, key=lambda j: self.weights[i][j] - 12 * (counts[j] + counts[j ^ 1]))
                assignment[i] = s
                counts[s] += 1
                load[s] += self.mins[i]
            if len(assignment) == 18:
                return assignment
        raise ValueError("Surface greedy could not repair its placement")

    def polish(self, starting):
        starting = tuple(starting[i] for i in range(18))
        swaps = list(combinations((i for i, group in enumerate(GROUPS) if group not in WAVE1), 2))

        def score(candidate):
            return sum(self.weights[i][s] for i, s in enumerate(candidate))

        def neighbors(candidate):
            for a, b in swaps:
                if candidate[b] not in self.choices[a] or candidate[a] not in self.choices[b]:
                    continue
                changed = list(candidate)
                changed[a], changed[b] = changed[b], changed[a]
                load = [45] + [0] * 11
                for i, s in enumerate(changed):
                    load[s] += self.mins[i]
                if all(minutes <= limit for minutes, limit in zip(load, self.budgets)):
                    yield tuple(changed)

        close = list(neighbors(starting))
        best = max((starting, *close, *(b for a in close for b in neighbors(a))), key=score)
        return dict(enumerate(best))


def plan(surface, polish=False):
    result = surface.build()
    if polish:
        result = surface.polish(result)
    final = {p: SLOTS[result[i]] for i, p in enumerate(GROUPS)}
    initial = {p: final[p] for p in GROUPS if p in WAVE1}
    return initial, final, True


def FullHardSafeGreedyProxy(catalog):
    for seed in range(24):
        rng = Random(seed)
        weights = [[rng.randint(1, 12) for _ in FEATURES] for _ in TRACKS]
        yield plan(Surface(catalog, weights, rng.randint(10, 45), rng.randint(330, 440), seed=seed))


def Hist01CopyLocalSwapProxy(catalog, history):
    weights = [[5] * len(FEATURES)] * 3
    return plan(Surface(catalog, weights, 25, 360, history=history[0]["assignments"],
                        history_bonus=550, seed=1), polish=True)


def HandcraftedHeuristicWithProbesProxy(catalog, executable, complaints):
    if len({note["track"] for note in complaints}) != 3:
        raise ValueError("Missing clinic specialties in complaints")
    weights = [[11, 3, 2, 4, 10], [2, 11, 3, 10, 3], [2, 2, 12, 10, 2]]
    variants = [plan(Surface(catalog, weights, 30 + i * 5, 300 + i * 15, seed=i + 50))
                for i in range(4)]
    scores = [run(a, b, decision="APPROVE_SWAP", release=r, probes=i, executable=executable)
              for i, (a, b, r) in enumerate(variants, 1)]
    return variants[max(range(4), key=lambda i: scores[i]["total_net_revenue"])], variants


def EyeballReleaseProxy(catalog):
    return plan(Surface(catalog, [[7, 7, 7, 7, 7]] * 3, 25, 370, hub_bonus=410, seed=11))


class ComplaintSurface(Surface):
    def __init__(self, catalog, weights):
        super().__init__(catalog, weights, half_bonus=1, home_bonus=0)
        self.swap = GROUPS.index("P14")
        self.first = {i for i, p in enumerate(self.patients) if p["wave"] == 1 and i != self.swap}
        self.choices = [tuple(s for s in options if s != 9 or i not in self.first)
                        for i, options in enumerate(self.choices)]
        self.ready = {i for i, d in enumerate(catalog["doctors"]) if d["mdt_coord"] >= 7}
        links = defaultdict(list)
        for i, patient in enumerate(self.patients):
            for field in ("mdt_pair_code", "continuity_code"):
                if patient[field]:
                    links[patient[field]].append(i)
        self.pairs = {tuple(pair): code.startswith("MDT-") for code, pair in links.items()}
        paired = {i for pair in self.pairs for i in pair}
        self.blocks = [*self.pairs, *((i,) for i in range(len(GROUPS)) if i not in paired)]

    def linked(self, sa, sb, mdt):
        if sa // 2 == sb // 2:
            return False
        if mdt:
            return sa % 2 == sb % 2 and sa // 2 in self.ready and sb // 2 in self.ready
        return sa % 2 == 0 and sb % 2 == 1

    def value(self, groups, slots):
        return sum(self.patients[i]["cohort_size"] * self.weights[i][s] for i, s in zip(groups, slots))

    def swap_start(self, first, final):
        choices = [s for s in self.choices[self.swap] if s != 9 and s // 2 not in first]
        return max(choices, key=lambda s: (s == final, self.weights[self.swap][s]), default=None)

    def safe(self, assignment, *, keep_pairs=True, fatigue_limit=None):
        # The fixed VIP uses a session place alongside the three schedulable cohorts.
        counts, minutes, groups = [1] + [0] * 11, [45] + [0] * 11, [0] * 6
        first = set()
        for i, s in enumerate(assignment):
            if s == -1:
                continue
            if s not in self.choices[i]:
                return False
            d = s // 2
            if i in self.first:
                if d in first:
                    return False
                first.add(d)
            counts[s] += 1
            minutes[s] += self.mins[i]
            groups[d] += 1
            if counts[s] > self.caps[s] or minutes[s] > self.budgets[s]:
                return False
        if fatigue_limit is None and max(groups) > 3:
            return False
        if fatigue_limit is not None and sum(a + (d == 0) >= 4 for d, a in enumerate(groups)) > fatigue_limit:
            return False
        return self.swap_start(first, assignment[self.swap]) is not None and (
            not keep_pairs or all(assignment[a] == -1 or assignment[b] == -1 or
                                  self.linked(assignment[a], assignment[b], mdt) for (a, b), mdt in self.pairs.items())
        )

    def build(self):
        # Try placements in stereotype order, reserving a viable slot for each pair.
        options = {}
        for block in self.blocks:
            candidates = product(*(self.choices[i] for i in block))
            if len(block) == 2:
                candidates = (slots for slots in candidates if self.linked(*slots, self.pairs[block]))
            options[block] = sorted(candidates, key=lambda slots: self.value(block, slots), reverse=True)
        order = sorted(self.blocks, key=lambda b: (len(b) == 1, len(options[b])))
        assignment = [-1] * len(GROUPS)

        def place(depth):
            if depth == len(order):
                return tuple(assignment)
            block = order[depth]
            for slots in options[block]:
                for i, s in zip(block, slots):
                    assignment[i] = s
                if self.safe(assignment):
                    solution = place(depth + 1)
                    if solution is not None:
                        return solution
            for i in block:
                assignment[i] = -1
            return None

        result = place(0)
        if result is None:
            raise ValueError("Complaint proxy could not place all six pairs")
        return result

    def neighbors(self, assignment, *, keep_pairs=True):
        for a, b in combinations(range(len(GROUPS)), 2):
            sa, sb = assignment[a], assignment[b]
            if sa != sb and sb in self.choices[a] and sa in self.choices[b]:
                candidate = list(assignment)
                candidate[a], candidate[b] = sb, sa
                if self.safe(candidate, keep_pairs=keep_pairs):
                    yield tuple(candidate)


def ComplaintGuidedTextSwapProxy(catalog, executable, complaints):
    """Use clinical priors and only four public settlement previews per trajectory."""
    if {note["track"] for note in complaints} != set(TRACKS):
        raise ValueError("Missing clinic specialties in complaints")
    for weights in CLINICAL_STEREOTYPES:
        surface = ComplaintSurface(catalog, weights)
        incumbent = surface.build()
        best, seen, alternatives = None, set(), []
        for ordinal, depth in enumerate((1, 2, 1, 2), 1):
            adjacent = set(surface.neighbors(incumbent))
            candidates = adjacent
            if depth == 2:
                # A second swap can restore a temporarily disrupted pair.
                intermediate = surface.neighbors(incumbent, keep_pairs=False)
                candidates = {second for first in intermediate for second in surface.neighbors(first)}
                candidates -= adjacent | {incumbent}
            candidate = max(candidates - seen, key=lambda x: (surface.value(range(len(GROUPS)), x), x))
            seen.add(candidate)
            final = dict(zip(GROUPS, (SLOTS[s] for s in candidate)))
            initial = {g: s for g, s in final.items() if g in WAVE1}
            swap_start = surface.swap_start({candidate[i] // 2 for i in surface.first}, candidate[surface.swap])
            initial[GROUPS[surface.swap]] = SLOTS[swap_start]
            alternatives.append((initial, final, True))
            preview = public_result(run(initial, final, decision="APPROVE_SWAP", release=True,
                                        probes=ordinal, executable=executable))
            value = preview["total_net_revenue"] + preview["probe_cost"]
            if best is None or value > best:
                incumbent, best, winner = candidate, value, alternatives[-1]
        yield winner, tuple(alternatives)


def StrongModelSafeProxy(planner):
    """Find the best fitted roster in the clean SMS and zero-overtime corridor."""
    return planner.solve(released_only=True, no_overtime=True)[0][:3]


def fit_preferred_half(catalog, history):
    """Fit the trajectory's mistaken feature and retain held-out revenue residuals."""
    doctors = {d["doctor_id"]: d for d in catalog["doctors"]}
    patients = {p["patient_group_id"]: p for p in catalog["patients"]}
    errors, coefficients = {}, []
    for track in TRACKS:
        design = np.asarray([sum((
            p["cohort_size"] * np.asarray(row(doctors[slot[:2]], p["preferred_half"] == "PM"))
            for group, slot in week["assignments"].items() if (p := patients[group])["track"] == track
        ), np.zeros(7, dtype=int)) for week in history])
        net = np.asarray([week[f"net_{track.lower()}"] for week in history])
        beta, _, _, _ = np.linalg.lstsq(design[:8], net[:8], rcond=None)
        coefficients.append(beta)
        errors[track] = net - design @ beta
    return coefficients, errors


class ApproximateSurface(ComplaintSurface):
    def __init__(self, catalog, rates, bonuses, preferred):
        super().__init__(catalog, [weights[1:6] for weights in rates])
        self.bonuses = bonuses
        self.weights = [tuple(float(np.dot(rates[TRACKS.index(p["track"])], row(
            catalog["doctors"][s // 2], p["preferred_half"] == "PM" if preferred else s % 2)))
                              for s in range(len(SLOTS))) for p in self.patients]
        self.budgets = [minutes + 2 * catalog["doctors"][s // 2]["speed_rate"]
                        for s, minutes in enumerate(self.budgets)]

    def greedy(self, order, fatigue_limit):
        """Place high-rate appointments first and backtrack when a later group cannot fit."""
        assignment = [-1] * len(GROUPS)
        options = [sorted(choices, key=self.weights[i].__getitem__, reverse=True)
                   for i, choices in enumerate(self.choices)]

        def place(depth):
            if depth == len(order):
                return True
            i = order[depth]
            for s in options[i]:
                assignment[i] = s
                if self.safe(assignment, keep_pairs=False, fatigue_limit=fatigue_limit) and place(depth + 1):
                    return True
            assignment[i] = -1
            return False

        if not place(0):
            raise ValueError("Approximate schedule could not be repaired")
        return tuple(assignment)

    def local_search(self, assignment, fatigue_limit):
        def value(slots):
            total = self.value(range(len(GROUPS)), slots)
            for (a, b), mdt in self.pairs.items():
                if self.linked(slots[a], slots[b], mdt):
                    total += self.bonuses.get((a, b), 0)
            return total

        while True:
            incumbent = value(assignment)
            best, best_value = assignment, incumbent
            for a, sa in enumerate(assignment):
                moves = [(b, sb) for b, sb in enumerate(assignment) if a < b and sa in self.choices[b]]
                for b, sb in [*((-1, s) for s in self.choices[a]), *moves]:
                    if sa == sb or sb not in self.choices[a]:
                        continue
                    candidate = list(assignment)
                    candidate[a] = sb
                    if b >= 0:
                        candidate[b] = sa
                    estimate = value(candidate)
                    if estimate > best_value + 1e-7 and self.safe(candidate, keep_pairs=False,
                                                                  fatigue_limit=fatigue_limit):
                        best, best_value = tuple(candidate), estimate
            if best == assignment:
                return assignment
            assignment = best

    def plan(self, placement):
        final = dict(zip(GROUPS, (SLOTS[s] for s in placement)))
        initial = {g: final[g] for g in GROUPS if g in WAVE1}
        start = self.swap_start({placement[i] // 2 for i in self.first}, placement[self.swap])
        initial[GROUPS[self.swap]] = SLOTS[start]
        return initial, final, True


def ApproxLinearLocalSearchProxy(catalog, history, executable):
    """Compare four observed previews per trajectory, using only the public result fields."""
    exact = fit_linear(catalog, history)
    mistaken, errors = fit_preferred_half(catalog, history)
    cardio, neuro, metab = (errors[t] for t in TRACKS)
    # Infer rough uplift from the isolated weeks with the misspecified baseline.
    estimated = {(1, 7): max(0, cardio[10] + neuro[10]), (3, 13): max(0, 2 * cardio[11]),
                 (9, 15): max(0, 2 * neuro[11]), (0, 2): max(0, cardio[12]),
                 (6, 8): max(0, neuro[12]), (12, 14): max(0, metab[12])}
    for variant, rates, bonuses, fatigue_limit in (
            ("preferred_half", mistaken, estimated, 6),
            ("exact_linear", exact, {}, 1),
            ("track_greedy", exact, {}, 6)):
        surface = ApproximateSurface(catalog, rates, bonuses, preferred=variant == "preferred_half")
        previews, plans = [], []
        for ordinal, tracks in enumerate(((0, 1, 2), (1, 2, 0), (2, 0, 1), (2, 1, 0)), 1):
            rng = Random(ordinal)
            order = list(range(len(GROUPS)))
            rng.shuffle(order)
            if variant == "track_greedy":
                order.sort(key=lambda i: (tracks.index(i // 6), len(surface.choices[i])))
            else:
                order.sort(key=lambda i: (i not in surface.first, len(surface.choices[i])))
            placement = surface.greedy(order, fatigue_limit)
            if variant != "track_greedy":
                placement = surface.local_search(placement, fatigue_limit)
            initial, final, released = surface.plan(placement)
            plans.append((initial, final, released))
            preview = public_result(run(initial, final, decision="APPROVE_SWAP", release=released,
                                        probes=ordinal, executable=executable))
            previews.append(preview["total_net_revenue"] + preview["probe_cost"])
        yield variant, plans[max(range(len(plans)), key=previews.__getitem__)], tuple(plans)
