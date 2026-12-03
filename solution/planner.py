"""Exact three-window optimizer using integer NumPy arrays and admissible bounds."""

from dataclasses import dataclass, fields
from itertools import product

import numpy as np


TIERS = range(5, -1, -1)
CAP_ORDER = (3, 2, 4, 1, 5, 0, 6)


@dataclass(frozen=True)
class Batch:
    pre: np.ndarray
    final: np.ndarray
    night_gross: np.ndarray
    booked: np.ndarray
    ota_booked: np.ndarray
    base_value: np.ndarray
    tier_delta: np.ndarray
    rival: np.ndarray

    def take(self, index):
        return Batch(*(getattr(self, field.name)[index] for field in fields(self)))


class Planner:
    def __init__(self, *, prices, capacity, demand, long_share, cancellation, no_show,
                 initial_rival, fixed_booked, rules, room, terms, response):
        self.prices = np.asarray(prices, dtype=np.int32)
        self.capacity = np.asarray(capacity, dtype=np.int32)
        self.cancellation = cancellation
        self.no_show = no_show
        self.fixed_booked = fixed_booked
        self.terms = terms
        self.spans = rules["cohorts"]
        self.rung = int(prices[1] - prices[0])
        self.min_walk = int(prices[0]) * 100 * min(terms["walk_mild_tenths"], terms["walk_severe_tenths"]) // 10
        self.rival_prices = prices[0] + (np.arange(8, dtype=np.int32) - 2) * self.rung
        self.initial = int((initial_rival - prices[0]) // self.rung + 2)
        self.next_rival = np.asarray([[(response(int(rival), int(ota)) - prices[0]) // self.rung + 2
                                       for ota in prices] for rival in self.rival_prices], dtype=np.int32)
        d, o = np.meshgrid(self.prices, self.prices, indexing="ij")
        inversion = d < o - terms["parity_cny"]
        self.direct_net = self.prices * (100 - terms["direct_fee"])
        self.ota_net = o * (100 - terms["ota_base"] - inversion * terms["surcharge"])
        self.ota_delta = self.prices * (terms["ota_tier"] - terms["ota_base"])
        traffic = np.where(inversion, terms["parity_traffic"], 100)
        difference = np.arange(6)[None, :] - (np.arange(8) - 2)[:, None]
        conversion = np.asarray(rules["conversion"][room])[np.clip(difference + 3, 0, 7)]
        self.offers = []
        for w, cohorts in enumerate(self.spans):
            stock = np.zeros((8, 6, 6, len(cohorts), 2), dtype=np.int32)
            direct = np.asarray(rules["direct_curve"][w], dtype=np.int64) * rules["mix"][room][2 * w]
            ota = np.asarray(rules["ota_curve"][w], dtype=np.int64) * rules["mix"][room][2 * w + 1]
            for j, (_, length, night, weight) in enumerate(cohorts):
                base = demand[night] * weight * (long_share if length > 1 else 100 - long_share)
                stock[..., j, 0] = (base * direct // 100_000_000)[None, :, None]
                stock[..., j, 1] = base * ota[None, None, :] * conversion[:, None, :] * traffic[None, :, :] // 1_000_000_000_000
            self.offers.append(stock)

    def register(self, w, occupied, rival, actions):
        d, o, cap = actions.T
        available = self.capacity + cap[:, None] - occupied
        offers = self.offers[w][rival, d, o]
        pre = np.zeros((len(actions), 5), dtype=np.int32)
        mid_pre = np.zeros_like(pre) if w == 0 else None
        final = np.zeros((len(actions), 2, 5), dtype=np.int32)
        booked = np.zeros((len(actions), 2), dtype=np.int32)
        for j, (start, length, _, _) in enumerate(self.spans[w]):
            span = slice(start, start + length)
            for channel in range(2):
                free = available[:, span]
                bottleneck = free[:, 0] if length == 1 else free.min(axis=1)
                rooms = np.maximum(0, np.minimum(offers[:, j, channel], bottleneck))
                before_no_show = rooms - (rooms * self.cancellation[w] + 50) // 100
                arrivals = before_no_show - (before_no_show * self.no_show + 50) // 100
                available[:, span] -= rooms[:, None]
                pre[:, span] += before_no_show[:, None]
                if mid_pre is not None:
                    mid_pre[:, span] += rooms[:, None]
                final[:, channel, span] += arrivals[:, None]
                booked[:, channel] += rooms * length
        direct, ota = final.sum(axis=2, dtype=np.int32).T
        result = Batch(pre, final.sum(axis=1, dtype=np.int32), final[:, 0] * self.prices[d, None] + final[:, 1] * self.prices[o, None],
                       booked.sum(axis=1, dtype=np.int32), booked[:, 1], direct * self.direct_net[d] + ota * self.ota_net[d, o],
                       ota * self.ota_delta[o], self.next_rival[rival, o])
        return (result, mid_pre) if w == 0 else result

    def tail_table(self):
        """Per-night relaxation, with independently selected price pairs."""
        offers = self.offers[2]
        offers = offers - (offers * self.cancellation[2] + 50) // 100
        offers = offers - (offers * self.no_show + 50) // 100
        d_price = np.broadcast_to(self.direct_net[:, None], (6, 6))
        low_ota = self.ota_net + np.maximum(0, -self.ota_delta)[None, :]
        direct_first = d_price >= low_ota
        best_price = np.maximum(d_price, low_ota)[None, :, :, None]
        next_price = np.minimum(d_price, low_ota)[None, :, :, None]
        volume = np.arange(70, dtype=np.int32)
        walk = np.maximum(0, volume - np.arange(64, dtype=np.int32)[:, None]) * self.min_walk
        table = np.zeros((8, 5, 64, 70), dtype=np.int32)
        for night in range(5):
            indices = [j for j, (start, length, _, _) in enumerate(self.spans[2]) if start <= night < start + length]
            direct, ota = offers[..., indices, :].sum(axis=3, dtype=np.int32).transpose(3, 0, 1, 2)
            first = np.where(direct_first, direct, ota)[..., None]
            second = np.where(direct_first, ota, direct)[..., None]
            take_first = np.minimum(first, volume)
            values = np.where(volume <= first + second, take_first * best_price + (volume - take_first) * next_price, 0)
            table[:, night] = np.maximum.accumulate(values.max(axis=(1, 2))[:, None, :] - walk, axis=2)
        return table

    def features(self, early, middle, late):
        total = self.fixed_booked + early.booked + middle.booked + late.booked
        ota = early.ota_booked + middle.ota_booked + late.ota_booked
        slack = ota * 100 - total * self.terms["share_boundary"]
        tier_delta = early.tier_delta + middle.tier_delta + late.tier_delta
        value = early.base_value + middle.base_value + late.base_value
        arrivals = early.final + middle.final + late.final
        walks = np.maximum(0, arrivals - self.capacity)
        adr = (early.night_gross + middle.night_gross + late.night_gross) * 100 // np.maximum(1, arrivals)
        mild = adr * self.terms["walk_mild_tenths"] // 10
        severe = adr * self.terms["walk_severe_tenths"] // 10 + self.terms["walk_extra_cny"] * 100
        cliff = self.terms["walk_cliff"]
        penalty = (severe - mild) * walks
        unavoidable = walks >= cliff
        value -= (mild * walks + unavoidable * penalty).sum(axis=1, dtype=np.int32)
        return np.column_stack((value, slack, tier_delta, np.minimum(cliff, walks), np.where(unavoidable, 0, penalty)))

    def prepare(self, caps=CAP_ORDER):
        actions = np.asarray(list(product(TIERS, TIERS, caps)), dtype=np.int32)
        n = len(actions)
        early, early_before_mid = self.register(0, np.zeros((n, 5), dtype=np.int32), self.initial, actions)
        features = np.column_stack((actions[:, :2], early.pre, early_before_mid, early.final, early.night_gross,
                                    early.booked, early.ota_booked, early.base_value, early.tier_delta))
        kept = np.sort(np.unique(features, axis=0, return_index=True)[1])
        a0 = np.repeat(kept, n)
        a1 = np.tile(np.arange(n), len(kept))
        middle = self.register(1, early_before_mid[a0], early.rival[a0], actions[a1])
        maximum = self.tail_table()
        free = self.capacity - early.final[a0] - middle.final
        allotment = np.maximum(0, self.capacity + max(caps) - early.pre[a0] - middle.pre)
        bound = (early.base_value[a0] + middle.base_value + np.maximum(0, -early.tier_delta[a0] - middle.tier_delta)
                 + (maximum[middle.rival[:, None], np.arange(5), np.maximum(0, free), allotment]
                    + np.minimum(0, free) * self.min_walk).sum(axis=1, dtype=np.int32))
        order = np.argsort(-bound, kind="stable")
        return actions, early, a0, a1, middle, bound, order

    def candidates(self, prepared, cutoff):
        actions, early, a0, a1, middle, bound, order = prepared
        n = len(actions)
        for start in range(0, len(order), 32):
            shortlist = order[start:start + 32]
            shortlist = shortlist[bound[shortlist] > cutoff()]
            if not len(shortlist):
                break
            mid_indices = np.repeat(shortlist, n)
            early_indices = a0[mid_indices]
            a2 = np.tile(np.arange(n), len(shortlist))
            b0, b1 = early.take(early_indices), middle.take(mid_indices)
            late = self.register(2, b0.pre + b1.pre, b1.rival, actions[a2])
            yield self.features(b0, b1, late), np.column_stack((early_indices, a1[mid_indices], a2))

    def seeds(self, prepared):
        # Find the exact optimistic bound and the exact independently settled optimum.
        scores = np.full(2, -(1 << 31), dtype=np.int32)
        seeds = [None, None]
        for features, indices in self.candidates(prepared, lambda: scores.min()):
            value, slack, tier = features[:, :3].T
            for i, objective in enumerate((value, value - (slack > 0) * tier)):
                winner = int(objective.argmax())
                if objective[winner] > scores[i]:
                    scores[i] = objective[winner]
                    seeds[i] = features[winner], indices[winner]
        return seeds

    def optimize(self, caps=CAP_ORDER):
        prepared = self.prepare(caps)
        _, (features, indices) = self.seeds(prepared)
        value, slack, tier = map(int, features[:3])
        return value - (tier if slack > 0 else 0), decode(prepared, indices)

    def frontier(self, prepared, cutoff):
        features, indices = [], []
        for f, i in self.candidates(prepared, lambda: cutoff):
            keep = f[:, 0] > cutoff
            if np.any(keep):
                features.append(f[keep])
                indices.append(i[keep])
        if not features:
            return np.empty((0, 13), dtype=np.int32), np.empty((0, 3), dtype=np.int32)
        features = np.concatenate(features)
        indices = np.concatenate(indices)
        order = np.argsort(-features[:, 0], kind="stable")
        unique = np.unique(features[order, 1:], axis=0, return_index=True)[1]
        keep = order[np.sort(unique)]
        return features[keep], indices[keep]


def decode(prepared, indices):
    return tuple(tuple(map(int, row)) for row in prepared[0][indices])


def coupled_value(features, cliff):
    # Each room contributes optimistic value, OTA slack and delta, five walk counts,
    # and five additional penalties if the other rooms cause a severe walk night.
    total = sum(features)
    severe = total[..., 3:8] >= cliff
    return total[..., 0] - (total[..., 1] > 0) * total[..., 2] - (severe * total[..., 8:13]).sum(axis=-1)


def optimize_hotel(planners):
    cliff = planners[0].terms["walk_cliff"]
    prepared = [p.prepare() for p in planners]
    seeds = [p.seeds(batch) for p, batch in zip(planners, prepared)]
    upper = [int(seed[0][0][0]) for seed in seeds]
    best = max(product(*seeds), key=lambda rows: coupled_value([row[0] for row in rows], cliff))
    value = int(coupled_value([row[0] for row in best], cliff))
    # A narrow first pass can improve the incumbent before wider enumeration.
    # If its margin covers the entire remaining gap, it is already exhaustive.
    gap = sum(upper) - value
    margin = min(gap, 220_000)
    for pass_number in range(2):
        frontiers = [p.frontier(batch, u - margin)
                     for p, batch, u in zip(planners, prepared, upper)]
        best, value = join_frontiers(frontiers, upper, cliff, best, value)
        if sum(upper) - value <= margin:
            break
        assert pass_number == 0
        margin = sum(upper) - value
    totals = sum(f for f, _ in best)
    severe = totals[3:8] >= cliff
    return [(int(f[0] - (totals[1] > 0) * f[2] - f[8:13][severe].sum()), decode(batch, indices))
            for batch, (f, indices) in zip(prepared, best)]


def join_frontiers(frontiers, upper, cliff, best, value):
    # Below this cutoff a room cannot improve the feasible incumbent even if both
    # other rooms achieve their exact optimistic bounds. Equal signatures have
    # identical coupling costs, so only their highest-value plan can improve it.
    x, y, z = sorted(range(3), key=lambda i: len(frontiers[i][0]))
    first, second, third = [frontiers[i][0] for i in (x, y, z)]
    priority = -third[:, 0]
    best = list(best)
    for i, a in enumerate(first):
        if int(a[0]) + upper[y] + upper[z] <= value:
            break
        for j, b in enumerate(second):
            pair = a + b
            if int(pair[0]) + upper[z] <= value:
                break
            forced = int(pair[8:13][pair[3:8] >= cliff].sum())
            count = priority.searchsorted(int(pair[0]) - forced - value, side="left")
            if count:
                nets = coupled_value((pair, third[:count]), cliff)
                k = int(nets.argmax())
                if nets[k] > value:
                    value = int(nets[k])
                    for room, index in zip((x, y, z), (i, j, k)):
                        f, indices = frontiers[room]
                        best[room] = f[index], indices[index]
    return best, value
