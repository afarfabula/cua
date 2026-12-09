"""Exact optimization of the model inferred from public clinic observations."""
from collections import Counter, defaultdict
from dataclasses import dataclass
from functools import lru_cache
from fractions import Fraction
from heapq import heappop, heappush
from itertools import combinations, count, product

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
        self.minutes = tuple(p["consult_mins"] for p in self.patients)
        self.wave1 = tuple(i for i, p in enumerate(self.patients) if p["wave"] == 1)
        self.swap = self.group_ids.index(self.m.swap_group)
        self.locked = tuple(i for i in self.wave1 if i != self.swap)

    def _blocks(self):
        pairs = defaultdict(list)
        for i, patient in enumerate(self.patients):
            code = patient["mdt_pair_code"] or patient["continuity_code"]
            if code:
                pairs[code].append(i)
        linked = {i for pair in pairs.values() for i in pair}
        for code, (a, b) in pairs.items():
            def bonus(sa, sb):
                if sa // 2 == sb // 2:
                    return 0
                if code in self.m.mdt:
                    ready = min(self.doctors[s // 2]["mdt_coord"] for s in (sa, sb))
                    return self.m.mdt[code] if sa % 2 == sb % 2 and ready >= self.m.mdt_min else 0
                first, second = (sa, sb) if self.patients[a]["continuity_role"] == "INIT" else (sb, sa)
                return self.m.continuity[code] if first % 2 == 0 and second % 2 == 1 else 0

            yield (a, b), sorted(((self.values[a][sa] + self.values[b][sb] + bonus(sa, sb), (sa, sb))
                                 for sa, sb in product(self.allowed[a], self.allowed[b])), reverse=True)
        for i in range(len(self.patients)):
            if i not in linked:
                yield (i,), sorted(((self.values[i][s], (s,)) for s in self.allowed[i]), reverse=True)

    def _loss(self, group, excess):
        quad = self.m.overtime_quad
        sensitivity = self.m.sensitivity[self.patients[group]["wait_sensitivity"]]
        return (self.m.overtime_linear * excess + quad.numerator * excess**2 // quad.denominator) * sensitivity // 10

    def _roster(self, assignments):
        groups = [[] for _ in self.slot_ids]
        loads = [0] * len(groups)
        loads[self.vip] = self.vip_minutes
        for i, s in assignments:
            groups[s].append(i)
            loads[s] += self.minutes[i]
        return groups, loads

    def _backlash_starts(self, assignment, final, caps):
        """Enumerate Wave 1 starts with an SMS penalty and reduced capacity."""
        for start in self.allowed[self.swap]:
            first = tuple(start if i == self.swap else assignment[i] for i in self.wave1)
            wave, minutes = self._roster(zip(self.wave1, first))
            if any(len(gs) > cap for gs, cap in zip(wave, caps)):
                continue
            reduced = []
            for am in range(0, len(wave), 2):
                pm = am + 1
                if len(wave[am]) + len(wave[pm]) >= self.m.stack_limit or any(
                        minutes[s] > self.budgets[s] for s in (am, pm)):
                    reduced.append(pm if minutes[pm] > minutes[am] else am)
            if reduced and all(len(final[s]) <= caps[s] - self.m.capacity_loss for s in reduced):
                yield len(reduced) * self.m.backlash_loss, first

    def _clean_starts(self, locked_slots, swap_slot, caps, released):
        """Complete a backlash-free Wave 1 using the single remaining doctor."""
        occupied = {s // 2 for s in locked_slots}
        for i, s in zip(self.locked, locked_slots):
            if not caps[s] or self.minutes[i] + (self.vip_minutes if s == self.vip else 0) > self.budgets[s]:
                return None
        # A clean start generates the release ticket whenever the hub PM is empty.
        required = self.hub if not released and self.hub not in locked_slots else None
        allowed = (s for s in self.allowed[self.swap] if s // 2 not in occupied and caps[s]
                   and not (released and s == self.hub)
                   and (required is None or s == required)
                   and self.minutes[self.swap] + (self.vip_minutes if s == self.vip else 0) <= self.budgets[s])
        start = min(allowed, key=lambda s: (s != swap_slot, s), default=None)
        if start is None:
            return None
        index = self.wave1.index(self.swap)
        return 0, (*locked_slots[:index], start, *locked_slots[index:])

    def solve(self, limit=1, *, released_only=False, no_overtime=False):
        """Certify a global bound over complete schedules, including dirty SMS starts."""
        blocks = tuple(self._blocks())
        count_groups = len(self.patients)
        locked = set(self.locked)
        nominal = tuple(cap - (s == self.vip) for s, cap in enumerate(self.nominal))
        single = {1 << s: s for s in range(len(self.slot_ids))}
        overtime_price_cap = self.m.overtime_linear * min(self.m.sensitivity.values()) // 10
        # A non-fatigued doctor holds at most limit-1 groups, including the VIP.
        # Each fatigued doctor has at most its AM capacity in the morning.
        extra = count_groups + 1 - len(self.doctors) * (self.m.fatigue_limit - 1)
        fatigue_base = self.m.fatigue_loss * max(0, self.m.fatigue_limit - 1 - max(self.nominal[::2])) if extra > 0 else 0
        min_fatigue = fatigue_base + self.m.fatigue_loss * max(0, extra)
        serial = count()
        frontier = []
        best, plans = -10**9, {}
        release_caps = tuple(cap + (self.m.release_slots if s == self.hub else 0) for s, cap in enumerate(nominal))
        release_budgets = tuple(budget + (self.m.release_minutes if s == self.hub else 0)
                                for s, budget in enumerate(self.budgets))
        scenarios = ((True, True),) if released_only else ((True, True), (False, True), (False, False))
        prices = {}
        for released, clean in scenarios:
            caps = release_caps if released else nominal
            budgets = release_budgets if released else self.budgets
            prices[released, clean] = self._capacity_prices(blocks, caps, budgets, released, clean, no_overtime)
        tables = {scenario: tuple(tuple(sorted(((value - sum(slot_prices[i][s] for i, s in zip(indices, slots)),
                                                 slots, tuple(1 << s for s in slots), value)
                                                for value, slots in options), reverse=True))
                                  for indices, options in blocks)
                  for scenario, (slot_prices, _, _, _) in prices.items()}
        clean_start = lru_cache(maxsize=4096)(self._clean_starts)

        @lru_cache(maxsize=32768)
        def independent(scenario, block, masks):
            if len(masks) == 1:
                for value, slots, bits, raw in tables[scenario][block]:
                    if masks[0] & bits[0]:
                        return value, slots, raw
            else:
                a, b = masks
                for value, slots, (sa, sb), raw in tables[scenario][block]:
                    if a & sa and b & sb:
                        return value, slots, raw
            return None

        def submit(domains, scenario):
            released, clean = scenario
            caps = release_caps if released else nominal
            budgets = release_budgets if released else self.budgets
            domains = list(domains)
            while True:
                fixed, fixed_load = self._roster((i, single[mask]) for i, mask in enumerate(domains) if mask in single)
                if clean and not released and any(i in locked for i in fixed[self.hub ^ 1]):
                    return
                forbidden = 0
                for s, groups in enumerate(fixed):
                    if len(groups) > caps[s] or (no_overtime and fixed_load[s] > budgets[s]):
                        return
                    if len(groups) == caps[s]:
                        forbidden |= 1 << s
                first_doctors = 0
                stack = 0
                for am in range(0, len(fixed), 2):
                    n = sum(i in locked for i in fixed[am] + fixed[am + 1])
                    if clean and n >= self.m.stack_limit:
                        return
                    if n == 1:
                        first_doctors |= 3 << am
                    if n >= self.m.stack_limit:
                        stack += self.m.backlash_loss
                changed = False
                for i, mask in enumerate(domains):
                    if mask not in single:
                        remaining = mask & ~(forbidden | (first_doctors if clean and i in locked else 0))
                        if no_overtime:
                            for s, load in enumerate(fixed_load):
                                if load + self.minutes[i] > budgets[s]:
                                    remaining &= ~(1 << s)
                        if not remaining:
                            return
                        changed |= remaining != mask
                        domains[i] = remaining
                if not changed:
                    break

            groups = [None] * count_groups
            _, allowance, room_prices, fatigue_prices = prices[scenario]
            stack = 0 if clean else max(stack, self.m.backlash_loss)
            upper = allowance - stack
            for s, price in enumerate(room_prices):
                if price:
                    bit = 1 << s
                    available = sum(1 for mask in domains if mask & bit)
                    upper -= price * max(0, caps[s] - available)
            raw = 0
            for b, (indices, _) in enumerate(blocks):
                option = independent(scenario, b, tuple(domains[i] for i in indices))
                if option is None:
                    return
                value, slots, unadjusted = option
                upper += value
                raw += unadjusted
                for i, s in zip(indices, slots):
                    groups[i] = s
            overtime, fatigue = self._operating_losses(fixed, fixed_load, budgets)
            if not no_overtime:
                overtime -= overtime_price_cap * sum(max(0, load - budget) for load, budget in zip(fixed_load, budgets))
            fixed_fatigue = 0
            for d, price in enumerate(fatigue_prices):
                am, pm = 2 * d, 2 * d + 1
                if self._fatigued(fixed, am):
                    # The residual is minimized by adding as many AM groups as
                    # possible before the next PM group would increase fatigue.
                    full = self.nominal[am] + len(fixed[pm])
                    fixed_fatigue += self.m.fatigue_loss * len(fixed[pm]) - price * (full - self.m.fatigue_limit + 1)
            upper -= overtime + max(fatigue_base, fixed_fatigue)
            if upper > best or (upper == best and len(plans) < limit):
                heappush(frontier, (-upper, next(serial), tuple(domains), tuple(groups), scenario,
                                    (overtime, max(min_fatigue, fatigue), stack), raw))

        for scenario in scenarios:
            released, _ = scenario
            submit(tuple(sum(1 << s for s in options if not (released and i in locked and s == self.hub))
                         for i, options in enumerate(self.allowed)), scenario)

        while frontier:
            negative, _, domains, assignment, scenario, losses, raw = heappop(frontier)
            released, clean = scenario
            upper = -negative
            if upper < best or (upper == best and len(plans) >= limit):
                break
            caps = release_caps if released else nominal
            budgets = release_budgets if released else self.budgets
            final, loads = self._roster(enumerate(assignment))
            branch = next((gs for gs, cap in zip(final, caps) if len(gs) > cap), None)
            reject_current = branch is not None
            if branch is None and clean:
                for am in range(0, len(final), 2):
                    wave = [i for i in final[am] + final[am + 1] if i in locked]
                    if len(wave) >= self.m.stack_limit:
                        branch, reject_current = wave, True
                        break
            if branch is None:
                if clean:
                    start = clean_start(tuple(assignment[i] for i in self.locked), assignment[self.swap], nominal, released)
                else:
                    start = min(self._backlash_starts(assignment, final, nominal), default=None)
                overtime, fatigue = self._operating_losses(final, loads, budgets)
                if (no_overtime and overtime) or start is None:
                    branch = (next(gs for gs, load, budget in zip(final, loads, budgets) if load > budget)
                              if no_overtime and overtime else range(count_groups))
                    reject_current = True
                else:
                    score = raw - overtime - fatigue - start[0]
                    if score >= best:
                        if score > best:
                            best, plans = score, {}
                        plans.setdefault(assignment, (start[1], released))
                    if overtime > losses[0]:
                        branch = next((gs for gs, load, budget in zip(final, loads, budgets) if load > budget
                                       and any(domains[i] not in single for i in gs)), None)
                    if branch is None and fatigue > losses[1]:
                        branch = next((final[am] + final[am + 1] for am in range(0, len(final), 2)
                                       if self._fatigued(final, am) and final[am + 1] and
                                       any(domains[i] not in single for i in final[am] + final[am + 1])), None)
                    if branch is None:
                        branch, reject_current = range(count_groups), True
            # Partition by the first group whose placement differs. In the final
            # child the whole conflict is fixed, so propagation charges its loss.
            prefix = list(domains)
            for i in branch:
                bit = 1 << assignment[i]
                if prefix[i] != bit:
                    other = prefix.copy()
                    other[i] ^= bit
                    submit(other, scenario)
                    prefix[i] = bit
            if not reject_current and prefix != list(domains):
                submit(prefix, scenario)

        if not plans:
            raise ValueError("No feasible roster for the inferred model")
        return [(dict(zip((self.group_ids[i] for i in self.wave1), (self.slot_ids[s] for s in initial))),
                 dict(zip(self.group_ids, (self.slot_ids[s] for s in final))), released, best)
                for final, (initial, released) in list(plans.items())[:limit]]

    def _capacity_prices(self, blocks, caps, budgets, released, clean, no_overtime):
        """Tighten the independent-block bound with nonnegative congestion prices."""
        slots = len(self.slot_ids)
        doctors = len(self.doctors)
        room_budgets = tuple(budget - (self.vip_minutes if s == self.vip else 0)
                             for s, budget in enumerate(budgets))
        fatigue_capacity = tuple(self.m.fatigue_limit - 1 - (d == self.vip // 2) for d in range(doctors))
        capacity = np.asarray((*caps, *([self.m.stack_limit - 1] * doctors), *room_budgets,
                               *fatigue_capacity), dtype=int)
        minute_price = 64 if no_overtime else self.m.overtime_linear * min(self.m.sensitivity.values()) // 10
        ceiling = np.asarray((*([10**6] * (slots + doctors)), *([minute_price] * slots),
                              *([self.m.fatigue_loss] * doctors)), dtype=int)
        base = []
        for indices, options in blocks:
            choices = [(value, ss) for value, ss in options if not (released and any(
                i in self.locked and s == self.hub for i, s in zip(indices, ss)))]
            scores, positions = zip(*choices)
            usage = np.zeros((len(scores), len(capacity)), dtype=int)
            for j, ss in enumerate(positions):
                for i, s in zip(indices, ss):
                    usage[j, s] += 1
                    if clean and i in self.locked:
                        usage[j, slots + s // 2] += 1
                    usage[j, slots + doctors + s] += self.minutes[i]
                    usage[j, 2 * slots + doctors + s // 2] += 1
            base.append((np.asarray(scores, dtype=int), usage))
        prices = np.zeros(len(capacity), dtype=int)
        best = None
        for step in (64, 32, 16, 8, 4, 2, 1):
            for _ in range(16):
                bound = capacity @ prices
                demand = -capacity.copy()
                for scores, usage in base:
                    values = scores - usage @ prices
                    index = np.argmax(values)
                    bound += values[index]
                    demand += usage[index]
                if best is None or bound < best[0]:
                    best = bound, prices.copy()
                demand[slots + doctors:2 * slots + doctors] //= 100
                prices = np.clip(prices + step * demand, 0, ceiling)
            prices = best[1]
        prices = best[1].tolist()
        return (tuple(tuple(prices[s] + (prices[slots + s // 2] if clean and i in self.locked else 0)
                            + prices[slots + doctors + s] * self.minutes[i]
                            + prices[2 * slots + doctors + s // 2]
                            for s in range(slots)) for i in range(len(self.patients))),
                sum(int(n) * p for n, p in zip(capacity, prices)), prices[:slots], prices[-doctors:])

    def _fatigued(self, groups, am):
        return len(groups[am]) + len(groups[am + 1]) + (self.vip // 2 == am // 2) >= self.m.fatigue_limit

    def _operating_losses(self, groups, loads, budgets):
        overtime = sum(self._loss(i, loads[s] - budgets[s]) for s, gs in enumerate(groups)
                       if loads[s] > budgets[s] for i in gs)
        fatigue = self.m.fatigue_loss * sum(len(groups[am + 1]) for am in range(0, len(groups), 2)
                                           if self._fatigued(groups, am))
        return overtime, fatigue
