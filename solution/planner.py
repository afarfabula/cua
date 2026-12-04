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
    war: np.ndarray

    def take(self, index):
        return Batch(*(getattr(self, field.name)[index] for field in fields(self)))


class Planner:
    def __init__(self, *, prices, capacity, demand, long_share, cancellation, no_show,
                 initial_rival, fixed_booked, rules, room, terms, response, conversion):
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
        states = np.asarray([[[response(int(rival), war, int(ota)) for ota in prices]
                              for war in (False, True)] for rival in self.rival_prices], dtype=np.int32)
        self.next_rival = (states[..., 0] - prices[0]) // self.rung + 2
        self.next_war = states[..., 1]
        d, o = np.meshgrid(self.prices, self.prices, indexing="ij")
        inversion = d < o - terms["parity_cny"]
        self.direct_net = self.prices * (100 - terms["direct_fee"])
        self.ota_net = o * (100 - terms["ota_base"] - inversion * terms["surcharge"])
        self.ota_delta = self.prices * (terms["ota_tier"] - terms["ota_base"])
        self.traffic = np.where(inversion, terms["parity_traffic"], 100)
        difference = np.arange(6)[None, :] - (np.arange(8) - 2)[:, None]
        conversion = np.asarray(conversion)[np.clip(difference + 3, 0, 7)]
        self.request_factors = []
        for w, cohorts in enumerate(self.spans):
            direct = np.asarray(rules["direct_curve"][w], dtype=np.int64) * rules["mix"][room][2 * w]
            ota = np.asarray(rules["ota_curve"][w], dtype=np.int64) * rules["mix"][room][2 * w + 1]
            base = np.array([demand[night] * weight * (long_share if length > 1 else 100 - long_share)
                             for _, length, night, weight in cohorts], dtype=np.int64)
            self.request_factors.append((base, direct, ota))
        self.offers = [self.offer_counts(w, np.arange(6)[:, None], np.arange(6), conversion[:, None, :])
                       for w in range(len(self.spans))]

    def offer_counts(self, w, direct, ota, conversion):
        base, direct_curve, ota_curve = self.request_factors[w]
        direct_factor = direct_curve[direct]
        ota_factor = ota_curve[ota] * conversion * self.traffic[direct, ota]
        direct_rooms = direct_factor[..., None] * base // 100_000_000
        ota_rooms = ota_factor[..., None] * base // 1_000_000_000_000
        return np.stack(np.broadcast_arrays(direct_rooms, ota_rooms), axis=-1).astype(np.int32)

    def register(self, w, occupied, rival, war, actions):
        d, o, _ = actions.T
        return self.admit(w, occupied, actions, self.offers[w][rival, d, o],
                          self.next_rival[rival, war, o], self.next_war[rival, war, o])

    def admit(self, w, occupied, actions, offers, rival, war):
        d, o, cap = actions.T
        available = self.capacity + cap[:, None] - occupied
        pre = np.zeros((len(actions), 5), dtype=np.int32)
        mid_pre = np.zeros_like(pre) if w == 0 else None
        final = np.zeros((len(actions), 2, 5), dtype=np.int32)
        booked = np.zeros((len(actions), 2), dtype=np.int32)
        for j, (start, length, _, _) in enumerate(self.spans[w]):
            span = slice(start, start + length)
            for channel in range(2):
                free = available[:, span]
                if length == 1:
                    bottleneck = free[:, 0]
                elif length == 2:
                    bottleneck = np.minimum(free[:, 0], free[:, 1])
                else:
                    bottleneck = free.min(axis=1)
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
        result = Batch(pre, final[:, 0] + final[:, 1], final[:, 0] * self.prices[d, None] + final[:, 1] * self.prices[o, None],
                       booked[:, 0] + booked[:, 1], booked[:, 1], direct * self.direct_net[d] + ota * self.ota_net[d, o],
                       ota * self.ota_delta[o], rival, war)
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
        # T-1 arrivals depend on the current price and settle before any subsequent response.
        return np.broadcast_to(table[:, None], (8, 2, 5, 64, 70))

    def net_value(self, early, middle, late):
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
        compensation = (walks * np.where(walks >= cliff, severe, mild)).sum(axis=1, dtype=np.int32)
        return value - (slack > 0) * tier_delta - compensation

    def prepare(self, caps=CAP_ORDER):
        actions = np.asarray(list(product(TIERS, TIERS, caps)), dtype=np.int32)
        n = len(actions)
        early, early_before_mid = self.register(0, np.zeros((n, 5), dtype=np.int32), self.initial, 0, actions)
        features = np.column_stack((actions[:, :2], early.pre, early_before_mid, early.final, early.night_gross,
                                    early.booked, early.ota_booked, early.base_value, early.tier_delta))
        kept = np.sort(np.unique(features, axis=0, return_index=True)[1])
        a0 = np.repeat(kept, n)
        a1 = np.tile(np.arange(n), len(kept))
        middle = self.register(1, early_before_mid[a0], early.rival[a0], early.war[a0], actions[a1])
        # Equivalent prefixes have the same remaining stock, settlement inputs, and rival state.
        features = np.column_stack((middle.rival, middle.war, early.pre[a0] + middle.pre,
                                    early.final[a0] + middle.final, early.night_gross[a0] + middle.night_gross,
                                    early.booked[a0] + middle.booked, early.ota_booked[a0] + middle.ota_booked,
                                    early.base_value[a0] + middle.base_value, early.tier_delta[a0] + middle.tier_delta))
        kept = np.sort(np.unique(features, axis=0, return_index=True)[1])
        a0, a1, middle = a0[kept], a1[kept], middle.take(kept)
        maximum = self.tail_table()
        free = self.capacity - early.final[a0] - middle.final
        allotment = np.maximum(0, self.capacity + max(caps) - early.pre[a0] - middle.pre)
        bound = (early.base_value[a0] + middle.base_value + np.maximum(0, -early.tier_delta[a0] - middle.tier_delta)
                 + (maximum[middle.rival[:, None], middle.war[:, None], np.arange(5), np.maximum(0, free), allotment]
                    + np.minimum(0, free) * self.min_walk).sum(axis=1, dtype=np.int32))
        order = np.argsort(-bound, kind="stable")
        return actions, early, a0, a1, middle, bound, order

    def optimize(self, caps=CAP_ORDER):
        actions, early, a0, a1, middle, bound, order = self.prepare(caps)
        n = len(actions)
        best_value = -(1 << 31)
        best_plan = None
        for start in range(0, len(order), 32):
            shortlist = order[start:start + 32]
            shortlist = shortlist[bound[shortlist] > best_value]
            if not len(shortlist):
                break
            mid_indices = np.repeat(shortlist, n)
            early_indices = a0[mid_indices]
            a2 = np.tile(np.arange(n), len(shortlist))
            b0, b1 = early.take(early_indices), middle.take(mid_indices)
            late = self.register(2, b0.pre + b1.pre, b1.rival, b1.war, actions[a2])
            values = self.net_value(b0, b1, late)
            winner = int(values.argmax())
            if values[winner] > best_value:
                best_value = int(values[winner])
                indices = [early_indices[winner], a1[mid_indices[winner]], a2[winner]]
                best_plan = tuple(tuple(map(int, row)) for row in actions[indices])
        return best_value, best_plan
