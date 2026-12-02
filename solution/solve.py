"""Plan from the published heatmap and execute through the authenticated portals."""
import functools
import http.cookiejar
import io
import json
import os
import urllib.request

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


class Planner:
    def __init__(self, initial, values, deposits):
        self.free = [e for e in range(31) if not initial & (1 << e)]
        self.full = (1 << len(self.free)) - 1
        self.cost = [deposits[e] for e in self.free]
        self.boxes = []
        required = [[(self.full + 1, 0)] * 2 for _ in self.free]
        for b, value in enumerate(values):
            r, c = divmod(b, 4)
            edges = {r*4+c, (r+1)*4+c, 16+r*5+c, 17+r*5+c}
            inside = [j for j, edge in enumerate(self.free) if edge in edges]
            bits = sum(1 << j for j in inside)
            self.boxes.append(bits)
            for j in inside:
                required[j][int(required[j][0][1] != 0)] = (bits ^ (1 << j), value)
        self.required = [(*first, *second) for first, second in required]

        # Dense memo tables avoid repeated hashing during the exact search.
        full, costs, requirements = self.full, self.cost, self.required
        totals = [[None] * full, [None] * full]
        moves = [[-1] * full, [-1] * full]

        def relative(s, turn):
            if s == full:
                return 0
            total = totals[turn][s]
            if total is not None:
                return total
            best = -10**9 if turn else 10**9
            rest = full ^ s
            while rest:
                bit = rest & -rest
                rest ^= bit
                j = bit.bit_length() - 1
                a, va, b, vb = requirements[j]
                revenue = (va if s & a == a else 0) + (vb if s & b == b else 0)
                net = revenue - costs[j]
                estimate = (net if turn else -net) + relative(s | bit, turn if revenue else 1-turn)
                if (estimate > best if turn else estimate < best):
                    best = estimate
                    moves[turn][s] = j
            totals[turn][s] = best
            return best

        self.relative = relative
        self.relative_moves = moves

    def compress(self, mask):
        return sum(1 << j for j, e in enumerate(self.free) if mask & (1 << e))

    def gain(self, s, j):
        a, va, b, vb = self.required[j]
        return (va if s & a == a else 0) + (vb if s & b == b else 0)

    def relative_move(self, s, turn=0):
        self.relative(s, turn)
        return self.relative_moves[turn][s]

    def maximize(self, rival):
        full, costs, gain = self.full, self.cost, self.gain

        @functools.lru_cache(maxsize=None)
        def after_rival(s):
            while s != full:
                j = rival(s)
                revenue = gain(s, j)
                s |= 1 << j
                if not revenue:
                    break
            return s

        @functools.lru_cache(maxsize=None)
        def optimal(s):
            if s == full:
                return 0, -1
            best, move = -10**9, -1
            rest = full ^ s
            while rest:
                bit = rest & -rest
                rest ^= bit
                j = bit.bit_length() - 1
                revenue = gain(s, j)
                next_mask = s | bit
                if not revenue:
                    next_mask = after_rival(next_mask)
                estimate = revenue - costs[j] + optimal(next_mask)[0]
                if estimate > best:
                    best, move = estimate, j
            return best, move

        return optimal


def occupied(state):
    return sum(1 << i for i, corridor in enumerate(state["corridors"]) if corridor["status"] != "OPEN")


def main():
    analytics, bidding, settlement = BASES
    request(analytics, "/api/login", {"username": "grid_ops", "password": "Delivery!2026"})
    values, deposits = read_map(request(analytics, "/api/grid/order_heatmap.png", binary=True))
    state = request(bidding, "/api/bidding/state")
    if state["turn"] != "FINISHED":
        model = Planner(occupied(state), values, deposits)
        optimal = model.maximize(model.relative_move)
        while state["turn"] != "FINISHED":
            _, j = optimal(model.compress(occupied(state)))
            name = state["corridors"][model.free[j]]["corridor_id"]
            state = request(bidding, "/api/bidding/claim", {"corridor_id": name})["state"]
    status = request(settlement, "/api/finance/settlement/status")
    if not status["confirmed"]:
        request(settlement, "/api/finance/settlement/confirm", {})
    request(settlement, "/api/finance/settlement/export", {})


if __name__ == "__main__":
    main()
