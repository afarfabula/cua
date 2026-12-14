"""Exact placement search for the signed-off, fixed-size negotiated workload."""

from functools import lru_cache
from itertools import combinations, product

import numpy as np


RACK_CAPS = np.array([22., 22., 20., 22., 24.])
AISLES = [(0, 1), (1, 2), (3, 4)]
HIGH = ("T1", "T3", "T6")
LOW = ("T2", "T4", "T5")
WEIGHTS = {"T1": 22, "T2": 18, "T3": 18, "T4": 14, "T5": 12, "T6": 16}
SHIFTS = {"T4": "NIGHT_ONLY", "T5": "DAY_ONLY"}
NEEDS = {"T1": 4, "T2": 4, "T3": 3, "T4": 4, "T5": 4, "T6": 3}
TDP = {**dict.fromkeys(HIGH, 5.5), "T2": 4.2, "T4": 4.2, "T5": 3.,
       "SHARED-AUTO-BU-MED": 4.2, "SHARED-AUTO-BU-HIGH": 5.5}
BIT_COUNT = np.array([mask.bit_count() for mask in range(16)])
FLAGS = (np.arange(16)[:, None] & (1 << np.arange(4))) != 0


def assignment(rack, bay, team):
    return dict(rack=f"R{rack + 1}", bay=int(bay), team=team, shift=SHIFTS.get(team, "24H"),
                rdma=team == "T1", priority_iops=team == "T4")


@lru_cache(maxsize=None)
def distributions(total, limits):
    if not limits:
        return ((),) if total == 0 else ()
    return tuple((first, *tail) for first in range(min(total, limits[0]) + 1)
                 for tail in distributions(total - first, limits[1:]))


def _low_options(counts, free, locks_kw, tariff, model):
    """Aggregate low-TDP placements by rack counts and maximum attainable pairing."""
    power_high = locks_kw + 5.5 * np.array(counts)
    available = free - counts
    if np.any(power_high > RACK_CAPS + 1e-6):
        return
    for t2 in distributions(4, (*available[0, :2], 0, 0, 0)):
        # T2 needs a bay available in both shifts.
        if np.any(t2 > available[2]):
            continue
        headroom = RACK_CAPS + 1e-6 - power_high - 4.2 * np.array(t2)
        if np.any(headroom < 0):
            continue
        day_limit = np.minimum(available[0] - t2, np.floor(headroom[0] / 3)).astype(int)
        night_limit = np.where(np.array(t2) > 0, 0, np.minimum(available[1], np.floor(headroom[1] / 4.2))).astype(int)
        nights = np.asarray(distributions(4, tuple(night_limit)), dtype=int).reshape(-1, 5)
        days = np.asarray(distributions(4, tuple(day_limit)), dtype=int).reshape(-1, 5)
        if not (len(nights) and len(days)):
            continue
        nights, days = np.repeat(nights, len(days), axis=0), np.tile(days, (len(nights), 1))
        peak = np.maximum(power_high[0] + 4.2 * np.array(t2) + 3 * days,
                          power_high[1] + 4.2 * (np.array(t2) + nights))
        excess = np.maximum(0, peak * 100 / RACK_CAPS - model.knee)
        pairs = np.minimum(np.minimum(days, nights), available[2] - t2)
        day_jitter = np.where(counts + free[3] >= 2, model.jitter, 1.)
        night_jitter = np.where(counts + free[4] >= 2, model.jitter, 1.)
        io = (18 * (np.array(t2) @ model.affinity["T2"])
              + 14 * ((pairs + (nights - pairs) * model.unpaired) @ (model.affinity["T4"] * night_jitter))
              + 12 * ((pairs + (days - pairs) * model.unpaired) @ (model.affinity["T5"] * day_jitter))) * (25 / 44)
        base = tariff["shift_base_usd"]
        fee = np.array([tariff["rack_surcharge_usd"][f"R{i}"] for i in range(1, 6)])
        cost = (14 * base["24H"] + 4 * (base["DAY_ONLY"] + base["NIGHT_ONLY"]
                + tariff["rdma_surcharge_usd"] + tariff["priority_iops_surcharge_usd"])
                + (counts + np.array(t2) + tariff["half_day_rack_multiplier"] * (nights + days)) @ fee)
        for i in np.flatnonzero(cost <= tariff["monthly_budget_cap_usd"]):
            yield t2, nights[i], days[i], excess[i], io[i], cost[i]


@lru_cache(maxsize=None)
def _rack_patterns(rack, count, available, claim_day, claim_night):
    """Local high-TDP masks, preserving the absence of T3 vertical bleed."""
    positions = [bay for bay in range(4) if available & (1 << bay)]
    rows = {}
    for bays in combinations(positions, count):
        for teams in product((1, 2) if rack < 3 else (0, 1, 2), repeat=count):
            masks = [0, 0, 0]
            for bay, team in zip(bays, teams):
                masks[team] |= 1 << bay
            high = sum(masks)
            bleed = 0
            for occupied in (high | claim_day, high | claim_night):
                bleed |= occupied & ((occupied << 1) | (occupied >> 1))
            if rack in (1, 3):
                bleed |= 8
            if not (masks[1] & bleed):
                key = tuple(mask.bit_count() for mask in masks)
                rows.setdefault(key, []).append((*masks, high, int(bool(masks[0] & bleed)), int(bool(masks[2] & bleed))))
    return {key: np.asarray(group, dtype=np.int8) for key, group in rows.items()}


def _high_options(counts, open_both, claim_high):
    locals_by_rack = [_rack_patterns(r, counts[r], open_both[r], *claim_high[:, r]) for r in range(5)]
    blocks = []
    for t1_r4 in range(5):
        t1 = (0, 0, 0, t1_r4, 4 - t1_r4)
        remaining = tuple(count - n for count, n in zip(counts, t1))
        if min(remaining) < 0:
            continue
        for t3 in (*distributions(3, (*remaining[:3], 0, 0)), *distributions(3, (0, 0, 0, *remaining[3:]))):
            rows = [local.get((n1, n3, rem - n3))
                    for local, n1, n3, rem in zip(locals_by_rack, t1, t3, remaining)]
            if any(row is None for row in rows):
                continue
            indices = np.indices(tuple(map(len, rows)), dtype=np.int32).reshape(5, -1)
            blocks.append(np.stack([row[index] for row, index in zip(rows, indices)], axis=1))
    if not blocks:
        return
    local = np.concatenate(blocks, axis=0)
    return local[:, :, :3], local[:, :, 3], np.any(local[:, :, 4:], axis=1)


def best_layout(protected, tariff, model, targets=None):
    """Return the global utility maximizer and its predicted component scores.

    For given high-TDP masks and rack counts, low-TDP bay identity affects only pairing.
    Maximal pairing therefore dominates all other placements with the same rack counts.
    """
    blocked = np.zeros((2, 5), dtype=int)
    claim_high = np.zeros_like(blocked)
    claim_high_elevation = np.zeros(4, dtype=int)
    locks_kw = np.zeros((2, 5))
    for row in protected:
        if row["rack"] == "R0":
            continue
        r, b = int(row["rack"][1]) - 1, row["bay"]
        high = row["team"] == "SHARED-AUTO-BU-HIGH"
        if high:
            claim_high_elevation[b] += 1
        for s, shift in enumerate(("DAY_ONLY", "NIGHT_ONLY")):
            if row["shift"] in ("24H", shift):
                blocked[s, r] |= 1 << b
                locks_kw[s, r] += TDP[row["team"]]
                if high:
                    claim_high[s, r] |= 1 << b
    open_both = 15 ^ (blocked[0] | blocked[1])
    free = np.vstack((4 - BIT_COUNT[blocked], BIT_COUNT[open_both], BIT_COUNT[claim_high]))
    best_score, best = -1., None
    training_by_team = {team: WEIGHTS[team] * max(1., model.affinity[team].max()) for team in HIGH}
    unpenalized_training = 100 * sum(training_by_team.values()) / 56
    forced_bleed_loss = 100 * min(training_by_team["T1"], training_by_team["T6"]) * (1 - model.team_bleed) / 56
    forced_bleed_training = (unpenalized_training - forced_bleed_loss) * model.global_bleed
    count_options = sorted(distributions(10, tuple(free[2])), key=lambda counts: sum(abs(n - 2) for n in counts))
    for count_tuple in count_options:
        if sum(count_tuple[3:]) < 4:
            continue
        counts = np.array(count_tuple)
        lows = list(_low_options(counts, free, locks_kw, tariff, model))
        if not lows:
            continue
        if targets is not None:
            lows = [row for row in lows if row[4] >= targets["C11"] and row[5] <= targets["C13"]]
            if not lows:
                continue
        costs = np.array([row[5] for row in lows])
        io = np.array([row[4] for row in lows])
        excess = np.stack([row[3] for row in lows])
        margins = np.maximum(model.margin_floor, 1 - model.margin * excess)
        cost_eff = np.clip((tariff["monthly_budget_cap_usd"] - costs) * model.cost_slope, 0, 100)
        thermal_ceiling = 100 - model.thermal_margin * excess.sum(axis=1)
        other = model.utility[1] * io + model.utility[3] * cost_eff
        if max(count_tuple) > 2:
            # Three high-TDP bays in one rack force vertical bleed. T3 cannot be
            # affected in a signed-off layout, so at least T1 or T6 loses throughput.
            upper = (model.utility[0] * forced_bleed_training
                     + model.utility[2] * np.maximum(0, thermal_ceiling - model.thermal_bleed) + other)
            if upper.max() < best_score:
                continue
        high_options = _high_options(count_tuple, open_both, claim_high)
        if high_options is None:
            continue
        masks, occupied, bleed = high_options
        high_by_shift = occupied[:, None, :] | claim_high
        neighbors = np.zeros((len(masks), 5, 4), dtype=np.int8)
        horiz_pairs = np.zeros(len(masks), dtype=int)
        for left, right in AISLES:
            pair = np.bitwise_or.reduce(high_by_shift[:, :, left] & high_by_shift[:, :, right], axis=1)
            horiz_pairs += BIT_COUNT[pair]
            neighbors[:, left] += FLAGS[pair]
            neighbors[:, right] += FLAGS[pair]
        elevations = FLAGS[occupied].sum(axis=1) + claim_high_elevation
        bleed_teams = bleed.sum(axis=1)
        thermal_loss = bleed_teams * model.thermal_bleed + horiz_pairs * model.thermal_horizontal + elevations @ model.thermal_elevation
        active = masks != 0
        spans_zone = active[:, :2, 2].any(axis=1) & active[:, 2:, 2].any(axis=1)
        scales = np.maximum(model.dispersion_floor, 1 - model.dispersion * (active.sum(axis=1) - 1))
        scales[:, 2] *= np.where(spans_zone, model.zone_split, 1.)
        scales[:, [0, 2]] *= np.where(bleed, model.team_bleed, 1.)
        scales *= ((100 / 56) * np.array([22 / 4, 18 / 3, 16 / 3]))
        scales *= (model.global_bleed ** bleed_teams)[:, None]
        affinity = np.stack([model.affinity[t] for t in HIGH], axis=1)
        per_rack = BIT_COUNT[masks] * affinity
        deduction = model.horizontal * neighbors + model.elevation
        losses = np.einsum("nrtb,nrb,rt->nt", FLAGS[masks], deduction, affinity)
        per_rack = (per_rack * scales[:, None, :]).sum(axis=2)
        training_loss = (losses * scales).sum(axis=1)

        training_ceiling = per_rack @ margins.max(axis=0) - training_loss
        candidate = (model.utility[0] * training_ceiling
                     + model.utility[2] * np.maximum(0, thermal_ceiling.max() - thermal_loss)
                     + other.max()) >= best_score
        if not np.any(candidate):
            continue
        masks, per_rack, training_loss, thermal_loss = (
            values[candidate] for values in (masks, per_rack, training_loss, thermal_loss)
        )
        training = per_rack @ margins.T - training_loss[:, None]
        thermal = np.maximum(0, thermal_ceiling - thermal_loss[:, None])
        scores = model.utility[0] * training + model.utility[2] * thermal + other
        if targets is not None:
            scores = np.where((training >= targets["C10"]) & (thermal >= targets["C12"])
                              & (scores >= targets["C14"]), scores, -np.inf)
        i, j = np.unravel_index(scores.argmax(), scores.shape)
        if scores[i, j] > best_score:
            best_score = scores[i, j]
            best = masks[i], lows[j], training[i, j], thermal[i, j]
    if best is None:
        raise ValueError("No signed-off placement fits the protected reservations")

    masks, (t2, nights, days, _, io, cost), training, thermal = best
    result = list(protected)
    for rack in range(5):
        for team, mask in zip(HIGH, masks[rack]):
            result.extend(assignment(rack, bay, team) for bay in np.flatnonzero(FLAGS[mask]))
        high = int(sum(masks[rack]))
        both = [b for b in range(4) if (open_both[rack] & ~high) & (1 << b)]
        t2_bays = both[:t2[rack]]
        paired = both[t2[rack]:t2[rack] + min(nights[rack], days[rack])]
        result.extend(assignment(rack, bay, "T2") for bay in t2_bays)
        for s, size, team in ((0, days[rack], "T5"), (1, nights[rack], "T4")):
            spare = [b for b in range(4) if b not in t2_bays and b not in paired
                     and not (blocked[s, rack] | high) & (1 << b)]
            result.extend(assignment(rack, bay, team) for bay in paired + spare[:size - len(paired)])
    return result, (float(training), float(io), float(thermal), float(cost), float(best_score))
