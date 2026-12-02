"""Plan from the published heatmap and execute through the authenticated portals."""
import functools
import http.cookiejar
import io
import json
import os
import urllib.request
from array import array

from PIL import Image

BASES = os.environ.get("DELIVERY_BASES", "http://localhost:8081,http://localhost:8082,http://localhost:8083").split(",")
opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))


def request(base, path, data=None, binary=False):
    body = None if data is None else json.dumps(data).encode()
    req = urllib.request.Request(base + path, data=body, headers={"Content-Type": "application/json"})
    with opener.open(req, timeout=15) as response:
        payload = response.read()
    return payload if binary else json.loads(payload)


def read_map(data):
    image = Image.open(io.BytesIO(data)).convert("RGB")

    def width(x, y, color):
        end = x
        while end < image.width and image.getpixel((end, y)) == color:
            end += 1
        if end == x:
            raise ValueError("Map revenue or deposit scale is unreadable")
        return end - x

    values = [5 * width(217 + b%4*220, 267 + b//4*165, (203, 100, 68)) for b in range(12)]
    deposits = [width(28 + e%16*78, 719 + e//16*38, (23, 101, 160)) for e in range(31)]
    return values, deposits


CORRIDORS = [f"H_{r}_{c}" for r in range(4) for c in range(4)] + [
    f"V_{r}_{c}" for r in range(3) for c in range(5)
]
BLOCKS = [f"B{r}{c}" for r in range(3) for c in range(4)]
CORRIDOR_INDEX = {name: index for index, name in enumerate(CORRIDORS)}
UNIT = 5
BOXES = [
    (1 << (r*4+c)) | (1 << ((r+1)*4+c)) | (1 << (16+r*5+c)) | (1 << (17+r*5+c))
    for r in range(3) for c in range(4)
]


def apply_revisions(values, deposits, commissions, fees):
    revised = []
    for base, identifiers, revisions, identifier, amount in (
        (values, BLOCKS, commissions["block_revisions"], "block_id", "commission"),
        (deposits, CORRIDORS, fees["corridor_revisions"], "corridor_id", "deposit"),
    ):
        effective = base.copy()
        for item in revisions:
            index = identifiers.index(item[identifier])
            if base[index] != item[f"base_{amount}_cny"]:
                raise ValueError(f"Map and bulletin disagree for {item[identifier]}")
            effective[index] = item[f"effective_{amount}_cny"]
        revised.append(effective)
    return tuple(revised)


class Planner:
    def __init__(self, initial, values, deposits, budget=None):
        self.free = [e for e in range(31) if not initial & (1 << e)]
        self.full = (1 << len(self.free)) - 1
        self.cost = [deposits[e] // UNIT for e in self.free]
        self.boxes = []
        required = [[(self.full + 1, 0)] * 2 for _ in self.free]
        for box, value in zip(BOXES, values):
            inside = [j for j, edge in enumerate(self.free) if box & (1 << edge)]
            bits = sum(1 << j for j in inside)
            self.boxes.append(bits)
            for j in inside:
                required[j][int(required[j][0][1] != 0)] = (bits ^ (1 << j), value // UNIT)
        self.required = [(*first, *second) for first, second in required]
        self.budget = None if budget is None else budget // UNIT

        full, cost, required = self.full, self.cost, self.required
        limited = budget is not None
        affordable = [
            sum(1 << j for j, amount in enumerate(cost) if amount <= left)
            for left in range(0 if not limited else self.budget + 1)
        ]

        capture_bits = [0] * (full + 1)
        for j, (a, va, b, vb) in enumerate(required):
            bit = 1 << j
            for prerequisite, revenue in ((a, va), (b, vb)):
                if not revenue:
                    continue
                rest = full ^ (prerequisite | bit)
                subset = rest
                while True:
                    capture_bits[prerequisite | subset] |= bit
                    if not subset:
                        break
                    subset = (subset - 1) & rest

        infinity, unknown = 10_000, -32_768
        exact, lower, upper = 0, 1, 2
        states = (full + 1) * (self.budget + 1 if limited else 1)
        tables = [array("h", [unknown]) * states for _ in range(2)]
        shift = len(self.free)

        # The remaining commissions minus remaining deposits is fixed at each
        # mask. Minimizing the net-profit difference maximizes rival profit.
        def relative(s, left, turn, alpha, beta):
            rest = full ^ s
            eligible = rest & affordable[left] if limited else rest
            if not eligible:
                return 0
            original_alpha, original_beta = alpha, beta
            table = tables[turn]
            key = (left << shift) | s
            cached = table[key]
            if cached != unknown:
                kind, value = cached & 3, cached >> 2
                if kind == exact or (kind == lower and value >= beta) or (kind == upper and value <= alpha):
                    return value
                if kind == lower and value > alpha:
                    alpha = value
                if kind == upper and value < beta:
                    beta = value
            if not turn:
                rest = eligible
            captures = capture_bits[s] & rest
            best = infinity if turn else -infinity
            while rest:
                group = captures or rest
                bit = group & -group
                rest ^= bit
                if turn:
                    result = relative(s | bit, left, bool(captures), alpha, beta)
                    if result < best:
                        best = result
                    if best < beta:
                        beta = best
                else:
                    j = bit.bit_length() - 1
                    a, va, b, vb = required[j]
                    revenue = (va if s & a == a else 0) + (vb if s & b == b else 0)
                    margin = revenue - cost[j]
                    next_left = left - cost[j] if limited else left
                    result = margin + relative(s | bit, next_left, not captures, alpha - margin, beta - margin)
                    if result > best:
                        best = result
                    if best > alpha:
                        alpha = best
                if alpha >= beta:
                    break
                captures &= ~bit
            kind = upper if best <= original_alpha else lower if best >= original_beta else exact
            table[key] = best * 4 + kind
            return best

        @functools.cache
        def rival_move(s, left):
            rest = (full ^ s) & affordable[left] if limited else full ^ s
            if not rest:
                return -1
            best = relative(s, left, 0, -infinity, infinity)
            while rest:
                bit = rest & -rest
                rest ^= bit
                j = bit.bit_length() - 1
                a, va, b, vb = required[j]
                revenue = (va if s & a == a else 0) + (vb if s & b == b else 0)
                margin = revenue - cost[j]
                next_left = left - cost[j] if limited else left
                if relative(s | bit, next_left, not revenue, best - margin - 1, best - margin) >= best - margin:
                    return j
            raise RuntimeError("No rival decision matches its minimax value")

        self.rival_move = rival_move
        self.eligible = lambda s, left: (full ^ s) & affordable[left] if limited else full ^ s

    def compress(self, mask):
        return sum(1 << j for j, e in enumerate(self.free) if mask & (1 << e))

    def gain(self, s, j):
        a, va, b, vb = self.required[j]
        return (va if s & a == a else 0) + (vb if s & b == b else 0)

    def remaining(self, spent):
        return 0 if self.budget is None else max(0, self.budget - spent // UNIT)

    def maximize(self, rival=None):
        full, costs, gain = self.full, self.cost, self.gain
        limited = self.budget is not None
        if rival is None:
            rival = self.rival_move

        @functools.cache
        def after_rival(s, left):
            while s != full:
                j = rival(s, left)
                if j < 0:
                    break
                revenue = gain(s, j)
                s |= 1 << j
                if limited:
                    left -= costs[j]
                if not revenue:
                    break
            return s, left

        @functools.cache
        def optimal(s, left):
            if s == full:
                return 0, -1
            rest = full ^ s
            if limited and not self.eligible(s, left):
                move = (rest & -rest).bit_length() - 1
                total = 0
                while rest:
                    bit = rest & -rest
                    rest ^= bit
                    j = bit.bit_length() - 1
                    total += gain(s, j) - costs[j]
                    s |= bit
                return total, move
            best, move = -10**9, -1
            while rest:
                bit = rest & -rest
                rest ^= bit
                j = bit.bit_length() - 1
                revenue = gain(s, j)
                next_mask, next_left = s | bit, left
                if not revenue:
                    next_mask, next_left = after_rival(next_mask, next_left)
                estimate = revenue - costs[j] + optimal(next_mask, next_left)[0]
                if estimate > best:
                    best, move = estimate, j
            return best, move

        return optimal


def history_positions(quarter):
    initial = sum(1 << CORRIDOR_INDEX[name] for name in quarter["initial_occupied"])
    values = [quarter["block_values"][name] for name in BLOCKS]
    deposits = [quarter["corridor_deposits"][name] for name in CORRIDORS]
    mask, spent, rival_turn = initial, 0, False
    decisions = []
    for claim in quarter["claims"]:
        owner = claim["owner"]
        if rival_turn and owner == "OUR":
            decisions.append((mask, spent, -1))
            rival_turn = False
        edge = CORRIDOR_INDEX[claim["corridor_id"]]
        next_mask = mask | (1 << edge)
        captured = [name for name, box in zip(BLOCKS, BOXES) if mask & box != box and next_mask & box == box]
        if (mask == next_mask or owner != ("RIVAL" if rival_turn else "OUR")
                or claim["deposit_cny"] != deposits[edge] or claim["captured"] != captured):
            raise ValueError("Invalid historical claim")
        if rival_turn:
            decisions.append((mask, spent, edge))
            spent += deposits[edge]
        mask = next_mask
        if not captured:
            rival_turn = not rival_turn
    if mask != (1 << len(CORRIDORS)) - 1:
        raise ValueError("Incomplete historical quarter")
    return initial, values, deposits, decisions, spent


def policy_mismatches(record, budget):
    initial, values, deposits, decisions, _ = record
    planner = Planner(initial, values, deposits, budget)
    mismatches = 0
    for mask, spent, observed in decisions:
        move = planner.rival_move(planner.compress(mask), planner.remaining(spent))
        predicted = planner.free[move] if move >= 0 else -1
        if predicted != observed or (budget is not None and spent > budget):
            mismatches += 1
    return mismatches


def infer_budget(history):
    records = [history_positions(quarter) for quarter in history]
    lower = max(record[-1] for record in records)
    # A turn returned without a rival claim bounds the remaining credit.
    upper = min(
        spent + min(amount for e, amount in enumerate(deposits) if not mask & (1 << e)) - UNIT
        for _, _, deposits, decisions, _ in records for mask, spent, edge in decisions if edge == -1
    )
    candidates = [cap for cap in range(lower, upper + 1, UNIT)
                  if all(policy_mismatches(record, cap) == 0 for record in records)]
    if len(candidates) != 1:
        raise ValueError("The historical decisions do not identify a unique deposit cap")
    return candidates[0]


def occupied(state):
    return sum(1 << i for i, corridor in enumerate(state["corridors"]) if corridor["status"] != "OPEN")


def rival_spend(state, deposits):
    return sum(deposit for corridor, deposit in zip(state["corridors"], deposits) if corridor["owner"] == "RIVAL")


def main():
    analytics, bidding, settlement = BASES
    request(analytics, "/api/login", {"username": "grid_ops", "password": "Delivery!2026"})
    values, deposits = read_map(request(analytics, "/api/grid/order_heatmap.png", binary=True))
    commissions = request(analytics, "/api/grid/revisions")
    fees = request(settlement, "/api/finance/fee-adjustments")
    values, deposits = apply_revisions(values, deposits, commissions, fees)
    budget = infer_budget(request(bidding, "/api/bidding/history"))
    state = request(bidding, "/api/bidding/state")
    if state["turn"] != "FINISHED":
        model = Planner(occupied(state), values, deposits, budget)
        optimal = model.maximize()
        while state["turn"] != "FINISHED":
            _, j = optimal(model.compress(occupied(state)), model.remaining(rival_spend(state, deposits)))
            name = state["corridors"][model.free[j]]["corridor_id"]
            state = request(bidding, "/api/bidding/claim", {"corridor_id": name})["state"]
    status = request(settlement, "/api/finance/settlement/status")
    if not status["confirmed"]:
        request(settlement, "/api/finance/settlement/confirm", {})
    request(settlement, "/api/finance/settlement/export", {})


if __name__ == "__main__":
    main()
