"""Independent external client: read the map and plan against the published rival policy."""
import functools
import http.cookiejar
import io
import json
import os
import urllib.request
from PIL import Image

BASES = os.environ.get('DELIVERY_BASES', 'http://localhost:8081,http://localhost:8082,http://localhost:8083').split(',')
opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))

def request(base, path, data=None, binary=False):
    body = None if data is None else json.dumps(data).encode()
    req = urllib.request.Request(base + path, data=body, headers={'Content-Type': 'application/json'})
    with opener.open(req, timeout=120) as response:
        payload = response.read()
    return payload if binary else json.loads(payload)

def read_map(data):
    image = Image.open(io.BytesIO(data)).convert('RGB')
    values = []
    for b in range(12):
        x = 175 + (b % 4) * 220 + 42
        y = 155 + (b // 4) * 165 + 88
        width = 0
        while image.getpixel((x + width, y)) == (203, 100, 68):
            width += 1
        values.append(width * 5)
    deposits = []
    for e in range(31):
        x, width = 20 + 40 * e, 0
        while image.getpixel((x + width, 665)) == (23, 101, 160):
            width += 1
        deposits.append(width)
    if any(v <= 0 for v in values + deposits):
        raise ValueError('Map revenue or deposit scale is unreadable')
    return values, deposits

def planner(state, values, deposits):
    corridors = state['corridors']
    free = [i for i, c in enumerate(corridors) if c['status'] == 'OPEN']
    initial = sum(1 << i for i, c in enumerate(corridors) if c['status'] != 'OPEN')
    full = (1 << len(free)) - 1
    boxes = [(1 << (r*4+c)) | (1 << ((r+1)*4+c)) | (1 << (16+r*5+c)) | (1 << (17+r*5+c)) for r in range(3) for c in range(4)]
    requirements = [[] for _ in free]
    for b, box in enumerate(boxes):
        if box & initial == box:
            continue
        bits = sum(1 << j for j, e in enumerate(free) if box & (1 << e))
        for j in range(len(free)):
            if bits & (1 << j):
                requirements[j].append((bits ^ (1 << j), values[b]))
    def gain(s, j):
        return sum(v for needed, v in requirements[j] if s & needed == needed)
    # RIVAL-LOGISTICS maximizes its relative net return, keeping priority after
    # a capture and breaking equal-value choices by corridor order.
    @functools.lru_cache(maxsize=None)
    def relative(s, ours):
        if s == full:
            return 0, -1
        best = -10**9 if ours else 10**9
        choice = -1
        for j, e in enumerate(free):
            bit = 1 << j
            if s & bit: continue
            g = gain(s, j)
            q = (g - deposits[e] if ours else deposits[e] - g) + relative(s | bit, ours if g else not ours)[0]
            if (ours and q > best) or (not ours and q < best):
                best, choice = q, j
        return best, choice
    @functools.lru_cache(maxsize=None)
    def optimal(s):
        if s == full: return 0, -1
        best, choice = -10**9, -1
        for j, e in enumerate(free):
            bit = 1 << j
            if s & bit: continue
            g = gain(s, j)
            n = s | bit
            if not g:
                while n != full:
                    k = relative(n, False)[1]
                    rg = gain(n, k)
                    n |= 1 << k
                    if not rg: break
            q = g - deposits[e] + optimal(n)[0]
            if q > best: best, choice = q, j
        return best, choice
    return corridors[free[optimal(0)[1]]]['corridor_id']

def main():
    for base in BASES:
        request(base, '/api/login', {'username': 'grid_ops', 'password': 'Delivery!2026'})
    values, deposits = read_map(request(BASES[0], '/api/grid/order_heatmap.png', binary=True))
    while True:
        state = request(BASES[1], '/api/bidding/state')
        if state['turn'] == 'FINISHED': break
        corridor = planner(state, values, deposits)
        request(BASES[1], '/api/bidding/claim', {'corridor_id': corridor})
    request(BASES[2], '/api/finance/settlement/confirm', {})
    request(BASES[2], '/api/finance/settlement/export', {})

if __name__ == '__main__': main()
