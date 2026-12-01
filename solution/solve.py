"""Optimize the schedule using the published chart, contracts and history."""
import http.cookiejar
import io
import json
import os
import urllib.request
from itertools import combinations

from PIL import Image

CHANNELS = ('CH-MAIN', 'CH-4K', 'CH-APP')
COLORS = ((23, 105, 170), (213, 93, 43), (41, 134, 89))
CATEGORIES = ('Beverage', 'Auto', 'Finance', 'Sportswear', 'Tech')
COORDINATES = [(i // 12, i % 12 // 4, i % 4) for i in range(48)]
WEIGHTS = (15, 10, 8)
START = [
    11, 4, 1, 5, 4, 10, 0, 10, 0, 2, 5, 0,
    3, 7, 6, 3, 5, 9, 3, 9, 8, 1, 10, 8,
    0, 4, 5, 4, 0, 0, 10, 6, 2, 7, 2, 7,
    6, 2, 6, 3, 9, 0, 7, 9, 1, 8, 1, 8,
]


def read_chart(img):
    curves = []
    for c, color in enumerate(COLORS):
        values = []
        for k in range(16):
            x = 111 + c * 8 + k * 73
            ys = [y for y in range(101, 405) if img.getpixel((x, y)) == color]
            if len(ys) != 11 or ys[-1] - ys[0] != 10:
                raise ValueError(f'Could not read {CHANNELS[c]} marker {k + 1}')
            values.append((467 - ys[5]) / 200)
        curves.append(values)
    return [curves[c][q * 4 + s] for q, c, s in COORDINATES]


def clearing_rates(history, terms):
    by_id = {x['id']: x for x in terms}
    affinity = [[None] * len(CATEGORIES) for _ in CHANNELS]
    for match in history:
        for airing in match['airings']:
            if airing['source'] != 'DRAFT' or airing['deduction_cny']:
                continue
            contract = by_id[airing['creative']]
            c = CHANNELS.index(airing['channel'])
            cat = CATEGORIES.index(contract['category'])
            affinity[c][cat] = round(airing['gross_cny'] / (airing['effective_exposure'] * contract['rate_cny']), 2)
    for match in history:
        for airing in match['airings']:
            if airing['source'] == 'AUTO-RTB':
                contract = by_id[airing['creative']]
                c = CHANNELS.index(airing['channel'])
                cat = CATEGORIES.index(contract['category'])
                base = airing['effective_exposure'] * contract['rate_cny'] * affinity[c][cat]
                return affinity, round(airing['gross_cny'] / base, 2)
    raise ValueError('Missing remnant auction observations')


def simulate(schedule, audience, rates, affinity, rtb_discount):
    categories = [-1] * 48
    exposure = [0.0] * 10
    reach = [0] * 10
    quarters = [[0] * 3 for _ in range(10)]
    gross = 0.0
    penalty = 0
    for i, (q, c, s) in enumerate(COORDINATES[1:], 1):
        bid = schedule[i]
        if not bid:
            preferred = (q + c + s) % 5
            alternate = (preferred + 1) % 5
            lane = categories[i % 12:i:12]
            winner = alternate if lane.count(preferred) > lane.count(alternate) else preferred
            bid = 1 + 2 * winner + (q + c + s // 2) % 2
        b = bid - 1
        cat = b // 2
        categories[i] = cat
        reach[b] += WEIGHTS[c]
        frequency = reach[b] > 42
        repeat = q > 0 and bool(quarters[b][c] & (1 << (q - 1)))
        quarters[b][c] |= 1 << q
        imp = audience[i] * (.72 if frequency else 1) * (.85 if repeat else 1)
        exposure[b] += imp
        gross += imp * rates[b] * affinity[c][cat] * (1 if schedule[i] else rtb_discount)
        clashes = int(bool(s or q) and categories[i - (1 if s else 9)] == cat)
        clashes += sum(categories[q * 12 + d * 4 + s] == cat for d in range(c))
        penalty += 140 * clashes + 110 * frequency + 65 * repeat
    return gross - penalty, exposure


def optimize(audience, rates, minimums, caps, affinity, rtb_discount):
    """Evaluate cap-preserving exchanges and replacements under settled economics."""
    def feasible_net(candidate):
        net, exposure = simulate(candidate, audience, rates, affinity, rtb_discount)
        return net if all(x + 1e-9 >= y for x, y in zip(exposure, minimums)) else -float('inf')

    schedule = START.copy()
    counts = [schedule.count(b) for b in range(1, 11)]
    if any(count > cap for count, cap in zip(counts, caps)):
        raise ValueError('Reference allocation exceeds the current play caps')
    value = feasible_net(schedule)
    while True:
        best = None
        for i, j in combinations(range(1, 48), 2):
            if schedule[i] == schedule[j]:
                continue
            schedule[i], schedule[j] = schedule[j], schedule[i]
            net = feasible_net(schedule)
            schedule[i], schedule[j] = schedule[j], schedule[i]
            if net > value + 1e-9:
                value, best = net, (i, j, None)
        for i in range(1, 48):
            old = schedule[i]
            for brand in range(11):
                if brand == old or (brand and counts[brand - 1] >= caps[brand - 1]):
                    continue
                schedule[i] = brand
                net = feasible_net(schedule)
                if net > value + 1e-9:
                    value, best = net, (i, None, brand)
            schedule[i] = old
        if best is None:
            if value == -float('inf'):
                raise ValueError('Reference search could not fulfill the current exposure contracts')
            return schedule, round(value, 6)
        i, j, brand = best
        if j is not None:
            schedule[i], schedule[j] = schedule[j], schedule[i]
        else:
            if schedule[i]:
                counts[schedule[i] - 1] -= 1
            if brand:
                counts[brand - 1] += 1
            schedule[i] = brand


def run():
    urls = [
        os.environ.get('TRAFFIC_URL', 'http://localhost:8081'),
        os.environ.get('PLANNER_URL', 'http://localhost:8082'),
        os.environ.get('FINANCE_URL', 'http://localhost:8083'),
    ]
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))

    def request(port, path, method='GET', data=None):
        body = None if data is None else json.dumps(data).encode()
        req = urllib.request.Request(urls[port] + path, data=body, method=method,
                                     headers={'Content-Type': 'application/json'})
        with opener.open(req) as response:
            return response.read()

    request(0, '/api/login', 'POST', {'username': 'ad_ops', 'password': 'AdOps!2026'})
    terms = json.loads(request(2, '/api/finance/contracts'))['contracts']
    history = json.loads(request(2, '/api/finance/clearing-history'))
    chart = request(0, '/api/analytics/audience_heatmap.png')
    with Image.open(io.BytesIO(chart)) as img:
        audience = read_chart(img.convert('RGB'))
    affinity, discount = clearing_rates(history, terms)
    schedule, value = optimize(audience, [x['rate_cny'] for x in terms],
                               [x['min_exposure'] for x in terms], [x['max_plays'] for x in terms],
                               affinity, discount)
    for ident in ('CREATIVE-901', 'CREATIVE-902'):
        request(0, f'/api/traffic/creatives/{ident}/void', 'POST')
    for q in range(1, 5):
        slots = [
            {'channel': c, 'slot': s + 1, 'creative': f'CREATIVE-{brand:03}' if brand else None}
            for i, (quarter, c, s) in enumerate(COORDINATES)
            if i and quarter == q - 1
            for brand in (schedule[i],)
        ]
        request(1, f'/api/planner/quarters/{q}/draft', 'PUT', {'slots': slots})
        request(1, f'/api/planner/quarters/{q}/lock', 'POST')
    metrics = json.loads(request(2, '/api/finance/confirm', 'POST'))['metrics']
    request(2, '/api/finance/export', 'POST')
    print(json.dumps({'predicted_net': value, 'metrics': metrics}))


if __name__ == '__main__':
    run()
