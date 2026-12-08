"""Exact optimization of the model inferred from public clinic observations."""
from collections import Counter, defaultdict
from dataclasses import dataclass
from functools import lru_cache
from fractions import Fraction
from itertools import combinations, product

import numpy as np

FEATURES = ("proc_depth", "comm_patience", "speed_rate", "mdt_coord", "followup_rigor")
TRACKS = ("CARDIO", "NEURO", "METAB")


@dataclass(frozen=True)
class Mechanisms:
    speed: int
    overtime_linear: int
    overtime_quad: Fraction
    sensitivity: dict
    mdt_min: int
    mdt: dict
    continuity: dict
    fatigue_limit: int
    fatigue_loss: int
    stack_limit: int
    capacity_loss: int
    backlash_loss: int
    swap_group: str
    release_slot: str
    release_slots: int
    release_minutes: int


def row(doctor, pm):
    return [1, *(doctor[f] for f in FEATURES), pm]


def fit_linear(catalog, history):
    doctors = {d["doctor_id"]: d for d in catalog["doctors"]}
    patients = {p["patient_group_id"]: p for p in catalog["patients"]}
    coefficients = []
    for track in TRACKS:
        design, targets = [], []
        for week in history[:8]:
            design.append(np.sum([
                patients[group]["cohort_size"] * np.array(row(doctors[slot[:2]], slot.endswith("PM")))
                for group, slot in week["assignments"].items() if patients[group]["track"] == track
            ], axis=0))
            targets.append(week[f"net_{track.lower()}"])
        estimate, _, rank, _ = np.linalg.lstsq(design, targets, rcond=None)
        integer = np.rint(estimate).astype(int)
        if rank != 7 or not np.array_equal(np.asarray(design) @ integer, targets):
            raise ValueError(f"Historical linear model is underidentified for {track}")
        coefficients.append(integer.tolist())
    return coefficients


def residuals(catalog, history, coefficients):
    doctors = {d["doctor_id"]: d for d in catalog["doctors"]}
    patients = {p["patient_group_id"]: p for p in catalog["patients"]}
    residual = {}
    for week in history:
        linear = dict.fromkeys(TRACKS, 0)
        for group, slot in week["assignments"].items():
            p = patients[group]
            w = coefficients[TRACKS.index(p["track"])]
            linear[p["track"]] += p["cohort_size"] * sum(
                a * b for a, b in zip(w, row(doctors[slot[:2]], slot.endswith("PM"))))
        residual[week["id"]] = tuple(week[f"net_{t.lower()}"] - linear[t] for t in TRACKS)
    return residual


def _session_samples(catalog, week):
    patients = {p["patient_group_id"]: p for p in catalog["patients"]}
    doctors = {d["doctor_id"]: d for d in catalog["doctors"]}
    vip = catalog["vip"]
    booked = defaultdict(list)
    for group, slot in week["assignments"].items():
        booked[slot].append(patients[group])
    samples = []
    for session in week["sessions"]:
        slot = session["session_id"]
        active = booked[slot]
        load = sum(p["consult_mins"] for p in active)
        if (session["doctor_id"], session["half_day"]) == (vip["doctor_id"], vip["half_day"]):
            load += vip["consult_mins"]
        samples.append((load - session["base_minutes"], doctors[slot[:2]]["speed_rate"], active))
    return samples


def fit_overtime(catalog, history, residual):
    """Fit integer-truncated overflow loss against the six isolated track totals."""
    samples = [_session_samples(catalog, w) for w in history[8:10]]
    observed = tuple(-v for week in history[8:10] for v in residual[week["id"]])
    ratios = sorted({Fraction(n, d) for d in range(1, 21) for n in range(1, 2 * d + 1)})
    found = []
    for speed in range(9):
        groups = [[] for _ in observed]
        for i, week in enumerate(samples):
            for excess, rate, roster in week:
                amount = excess - speed * rate
                if amount > 0:
                    for p in roster:
                        groups[3 * i + TRACKS.index(p["track"])].append((amount, p["wait_sensitivity"]))
        controls = [i for i, roster in enumerate(groups) if roster and all(s == "low" for _, s in roster)]
        if len(controls) < 2 or any(not r and v for r, v in zip(groups, observed)):
            continue
        for q in ratios:
            for linear in range(13):
                def term(minutes):
                    return linear * minutes + q.numerator * minutes * minutes // q.denominator

                if any(sum(term(minutes) for minutes, _ in groups[i]) != observed[i] for i in controls):
                    continue
                samples_by_sensitivity = [[(term(minutes), band) for minutes, band in group] for group in groups]
                for mid, high in combinations(range(11, 26), 2):
                    multipliers = {"low": 10, "mid": mid, "high": high}
                    if tuple(sum(base * multipliers[band] // 10 for base, band in group)
                             for group in samples_by_sensitivity) == observed:
                        found.append((speed, linear, q, multipliers))
    if len(found) != 1:
        raise ValueError(f"Ambiguous overtime observations: {found}")
    return found[0]


def fit_mechanisms(catalog, history, logs, coefficients):
    residual = residuals(catalog, history, coefficients)
    speed, linear, quad, sensitivity = fit_overtime(catalog, history, residual)
    patients = {p["patient_group_id"]: p for p in catalog["patients"]}
    doctors = {d["doctor_id"]: d for d in catalog["doctors"]}
    pairs = defaultdict(list)
    for p in patients.values():
        if p["mdt_pair_code"]:
            pairs[p["mdt_pair_code"]].append(p)
    found = []
    for readiness in range(2, 10):
        design, targets = [], []
        for week in history[10:12]:
            assignments = week["assignments"]
            matrix = np.zeros((3, len(pairs)), dtype=int)
            for i, (a, b) in enumerate(pairs.values()):
                sa, sb = (assignments.get(p["patient_group_id"]) for p in (a, b))
                if (sa and sb and sa[-2:] == sb[-2:] and sa[:2] != sb[:2] and
                        min(doctors[s[:2]]["mdt_coord"] for s in (sa, sb)) >= readiness):
                    for p in (a, b):
                        matrix[TRACKS.index(p["track"]), i] = 1
            design.extend(matrix)
            targets.extend(residual[week["id"]])
        estimate, _, rank, _ = np.linalg.lstsq(design, targets, rcond=None)
        estimate = np.rint(estimate).astype(int)
        if rank == len(pairs) and min(estimate) > 0 and np.array_equal(np.asarray(design) @ estimate, targets):
            found.append((readiness, dict(zip(pairs, (2 * int(v) for v in estimate)))))
    if len(found) != 1:
        raise ValueError(f"Ambiguous MDT observations: {found}")
    mdt_min, mdt = found[0]
    continuity = {p["continuity_code"]: residual[history[12]["id"]][TRACKS.index(p["track"])]
                  for p in patients.values() if p["continuity_role"] == "INIT"}
    found = []
    for limit in range(2, 7):
        implied = set()
        for week in [*history[:8], history[13]]:
            vip_doctor = catalog["vip"]["doctor_id"]
            count = Counter(s[:2] for s in week["assignments"].values())
            count[vip_doctor] += 1
            affected = Counter(patients[g]["track"] for g, s in week["assignments"].items()
                               if s.endswith("PM") and count[s[:2]] >= limit)
            for track, loss in zip(TRACKS, residual[week["id"]]):
                n = affected[track]
                if n or loss:
                    implied.add(Fraction(-loss, n) if n else -1)
        if len(implied) == 1:
            amount = implied.pop()
            if amount > 0 and int(amount) == amount:
                found.append((limit, int(amount)))
    if len(found) != 1:
        raise ValueError(f"Ambiguous full-day fatigue observations: {found}")
    fatigue_limit, fatigue_loss = found[0]
    cases = {item["case"]: item for item in logs}
    stack, approved, release = (cases[name] for name in ("stacked", "approve", "release"))
    return Mechanisms(speed, linear, quad, sensitivity, mdt_min, mdt, continuity, fatigue_limit, fatigue_loss,
                      stack["stacked_wave1_cohorts"], -stack["capacity_delta"], stack["cancel_loss"],
                      approved["patient_group_id"], release["hub_session"], release["slot_delta"],
                      release["minutes_delta"])


class Planner:
    def __init__(self, catalog, coefficients, mechanisms, handover, restricted_rooms):
        self.m = mechanisms
        self.doctors = catalog["doctors"]
        self.sessions = catalog["sessions"]
        self.patients = catalog["patients"]
        self.group_ids = [p["patient_group_id"] for p in self.patients]
        self.slot_ids = [s["session_id"] for s in self.sessions]
        self.hub = self.slot_ids.index(self.m.release_slot)
        self.vip = self.slot_ids.index(f'{catalog["vip"]["doctor_id"]}_{catalog["vip"]["half_day"]}')
        self.vip_minutes = catalog["vip"]["consult_mins"]
        self.nominal = tuple(s["session_cap"] for s in self.sessions)
        self.budgets = tuple(s["base_minutes"] + self.m.speed * self.doctors[i // 2]["speed_rate"]
                             for i, s in enumerate(self.sessions))
        self.allowed = []
        self.values = []
        for p in self.patients:
            w = coefficients[TRACKS.index(p["track"])]
            self.allowed.append(tuple(i for i, s in enumerate(self.sessions)
                                      if not (p["fragile_mobility"] and
                                              self.doctors[i // 2]["room_no"] in restricted_rooms)
                                      and not any(n.get("session_id") == s["session_id"] and
                                                  p[n["restricted_attribute"]] for n in handover)))
            self.values.append(tuple(p["cohort_size"] * sum(a * b for a, b in
                                     zip(w, row(self.doctors[s // 2], s % 2))) for s in range(12)))
        self.indices = [tuple(i for i, p in enumerate(self.patients) if p["track"] == t) for t in TRACKS]
        self.owners = [frozenset(sorted(range(6), key=lambda d: self.values[p[0]][2 * d],
                                       reverse=True)[:2]) for p in self.indices]

    def _linear_bound(self, patients, owners):
        """Relax inter-track competition, SMS and all losses. Keep session capacity."""
        states = {(0, False): 0}
        for slot, cap in enumerate(self.nominal):
            cap += (self.m.release_slots if slot == self.hub else 0) - (slot == self.vip)
            choices = [tuple(indices) for n in range(1, cap + 1) for indices in
                       combinations((i for i, p in enumerate(patients) if slot in self.allowed[p]), n)]
            patterns = [(sum(1 << i for i in choice),
                         sum(self.values[patients[i]][slot] for i in choice)) for choice in choices]
            next_states = states.copy()
            for (used, outside), value in states.items():
                for subset, extra in patterns:
                    if not used & subset:
                        key = used | subset, outside or slot // 2 not in owners
                        next_states[key] = max(next_states.get(key, -10**9), value + extra)
            states = next_states
        all_patients = (1 << len(patients)) - 1
        return states.get((all_patients, False), -10**9), states.get((all_patients, True), -10**9)

    def _options(self, track, released, limit):
        patients = self.indices[track]
        owners = self.owners[track]
        slots = [tuple(s for s in self.allowed[p] if s // 2 in owners) for p in patients]
        first = tuple(i for i, p in enumerate(patients) if self.patients[p]["wave"] == 1)
        swap = next((i for i in first if self.group_ids[patients[i]] == self.m.swap_group), None)
        pair_positions = tuple(i for i, p in enumerate(patients) if self.patients[p]["mdt_pair_code"])
        init, follow = (next(i for i, p in enumerate(patients)
                             if self.patients[p]["continuity_role"] == role)
                        for role in ("INIT", "FOLLOWUP"))
        code = self.patients[patients[init]]["continuity_code"]
        times = tuple(self.patients[p]["consult_mins"] for p in patients)
        sensitivity = tuple(self.m.sensitivity[self.patients[p]["wait_sensitivity"]] for p in patients)
        capacity = list(self.nominal)
        budgets = list(self.budgets)
        if released:
            capacity[self.hub] += self.m.release_slots
            budgets[self.hub] += self.m.release_minutes
        owned_slots = sorted(2 * d + half for d in owners for half in range(2))

        @lru_cache(maxsize=None)
        def sms(final_first):
            options = []
            for alternate in slots[swap] if swap is not None else (None,):
                initial = tuple(alternate if i == swap else s for i, s in zip(first, final_first))
                count = [0] * 12
                load = [0] * 12
                if self.vip // 2 in owners:
                    count[self.vip], load[self.vip] = 1, self.vip_minutes
                for i, s in zip(first, initial):
                    count[s] += 1
                    load[s] += times[i]
                if any(count[s] > self.nominal[s] for s in owned_slots):
                    continue
                reduced = []
                for d in owners:
                    am, pm = 2 * d, 2 * d + 1
                    n = sum(s // 2 == d for s in initial)
                    if n >= self.m.stack_limit or (n and (load[am] > self.budgets[am] or
                                                         load[pm] > self.budgets[pm])):
                        reduced.append(pm if load[pm] > load[am] else am)
                if released and (reduced or self.hub in initial):
                    continue
                options.append((tuple(reduced), initial))
            return options

        buckets = defaultdict(list)
        for assignment in product(*slots):
            counts, load = [0] * 12, [0] * 12
            if self.vip // 2 in owners:
                counts[self.vip], load[self.vip] = 1, self.vip_minutes
            for s, minutes in zip(assignment, times):
                counts[s] += 1
                load[s] += minutes
            if any(counts[s] > capacity[s] for s in owned_slots):
                continue
            choices = [(len(reduced), initial) for reduced, initial in
                       sms(tuple(assignment[i] for i in first))
                       if all(counts[s] <= capacity[s] - self.m.capacity_loss for s in reduced)]
            if not choices:
                continue
            # An approved move is optional. Prefer fewer actual moves on ties.
            n, initial = min(choices, key=lambda c: (c[0], sum(s != assignment[i]
                                                              for s, i in zip(c[1], first)), c[1]))
            value = sum(self.values[p][s] for p, s in zip(patients, assignment))
            value -= n * self.m.backlash_loss
            for i, s in enumerate(assignment):
                overflow = max(0, load[s] - budgets[s])
                q = self.m.overtime_quad
                value -= (self.m.overtime_linear * overflow +
                          q.numerator * overflow * overflow // q.denominator) * sensitivity[i] // 10
                if s % 2 and counts[s] + counts[s - 1] >= self.m.fatigue_limit:
                    value -= self.m.fatigue_loss
            a, b = assignment[init], assignment[follow]
            if not a % 2 and b % 2 and a // 2 != b // 2:
                value += self.m.continuity[code]
            signature = tuple(assignment[i] % 2 if
                              self.doctors[assignment[i] // 2]["mdt_coord"] >= self.m.mdt_min else -1
                              for i in pair_positions)
            buckets[signature].append((value, assignment, initial))
        return {k: sorted(v, reverse=True)[:limit] for k, v in buckets.items()}

    def solve(self, limit=1):
        if len(set().union(*self.owners)) != 6:
            raise ValueError("The fitted model does not have disjoint dominant specialist pairs")
        best, plans = -10**9, {}
        for released in (True, False):
            buckets = [self._options(i, released, limit) for i in range(3)]
            for (c, cp), (n, np_), (m, mp) in product(*(bucket.items() for bucket in buckets)):
                # Signature positions follow the catalog's cohort order.
                bonus = sum(self.m.mdt[code] for a, b, code in
                            ((c[0], n[0], "MDT-CN"), (c[1], m[0], "MDT-CM"), (n[1], m[1], "MDT-NM"))
                            if a == b and a >= 0)
                score = cp[0][0] + np_[0][0] + mp[0][0] + bonus
                if score < best:
                    continue
                if score > best:
                    best, plans = score, {}
                winners = [[p for p in options if p[0] == options[0][0]] for options in (cp, np_, mp)]
                for entries in product(*winners):
                    assignment = sum((p[1] for p in entries), ())
                    if len(plans) < limit and assignment not in plans:
                        initial = sum((p[2] for p in entries), ())
                        plans[assignment] = initial, released
        bounds = [self._linear_bound(p, d) for p, d in zip(self.indices, self.owners)]
        outside = max(bounds[i][1] + sum(max(bounds[j]) for j in range(3) if j != i) for i in range(3))
        outside += sum(self.m.mdt.values()) + sum(self.m.continuity.values())
        if not plans or outside >= best:
            raise ValueError(f"Dominance certificate failed: outside bound {outside}, incumbent {best}")
        results = []
        for assignment, (initial, release) in plans.items():
            final = dict(zip(self.group_ids, (self.slot_ids[s] for s in assignment)))
            wave1_groups = (p["patient_group_id"] for p in self.patients if p["wave"] == 1)
            wave1 = dict(zip(wave1_groups, (self.slot_ids[s] for s in initial)))
            results.append((wave1, final, release, best))
        return results
