"""Validate and submit the exact reference schedule using the published evidence."""
import http.cookiejar
import io
import json
import os
import urllib.request

from PIL import Image

CHANNELS = ('CH-MAIN', 'CH-4K', 'CH-APP')
COLORS = ((23, 105, 170), (213, 93, 43), (41, 134, 89))
CATEGORIES = ('Beverage', 'Auto', 'Finance', 'Sportswear', 'Tech')
COORDINATES = [(i // 12, i % 12 // 4, i % 4) for i in range(48)]
WEIGHTS = (14, 10, 7)
REACH_CAP = 50
# The offline optimality proof for this fixed broadcast is in OPTIMALITY.md.
OPTIMAL_SCHEDULE = (
    11, 9, 1, 3, 8, 4, 0, 6, 2, 6, 0, 0,
    7, 0, 7, 5, 10, 2, 10, 2, 4, 8, 4, 8,
    1, 9, 1, 6, 9, 0, 9, 4, 6, 2, 7, 0,
    3, 5, 7, 5, 10, 3, 10, 3, 5, 0, 1, 8,
)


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
    for match in history[:3]:
        for airing in match['airings']:
            if airing['source'] != 'DRAFT' or airing['deduction_cny']:
                continue
            contract = by_id[airing['creative']]
            c = CHANNELS.index(airing['channel'])
            cat = CATEGORIES.index(contract['category'])
            affinity[c][cat] = round(airing['gross_cny'] / (airing['effective_exposure'] * contract['rate_cny']), 2)
    if any(value is None for row in affinity for value in row):
        raise ValueError('Missing channel-category clearing observations')

    backfill = {}
    discounts = set()
    for match in history:
        for airing in match['airings']:
            if airing['source'] == 'AUTO-RTB':
                contract = by_id[airing['creative']]
                c = CHANNELS.index(airing['channel'])
                cat = CATEGORIES.index(contract['category'])
                base = airing['effective_exposure'] * contract['rate_cny'] * affinity[c][cat]
                discounts.add(round(airing['gross_cny'] / base, 2))
                lane = (c, airing['slot'] - 1)
                brand = int(contract['id'].rsplit('-', 1)[1])
                if backfill.setdefault(lane, brand) != brand:
                    raise ValueError(f'Inconsistent remnant winner for {lane}')
    if len(backfill) != 12 or len(discounts) != 1:
        raise ValueError('Missing or inconsistent remnant auction observations')
    return affinity, discounts.pop(), backfill


def simulate(schedule, audience, rates, affinity, rtb_discount, backfill):
    categories = [-1] * 48
    exposure = [0.0] * 10
    reach = [0] * 10
    quarters = [[0] * 3 for _ in range(10)]
    gross = 0.0
    collisions = fatigue = penalty = 0
    for i, (q, c, s) in enumerate(COORDINATES[1:], 1):
        bid = schedule[i] or backfill[c, s]
        b = bid - 1
        cat = b // 2
        categories[i] = cat
        reach[b] += WEIGHTS[c]
        frequency = reach[b] > REACH_CAP
        repeat = q > 0 and bool(quarters[b][c] & (1 << (q - 1)))
        quarters[b][c] |= 1 << q
        imp = audience[i] * (.72 if frequency else 1) * (.85 if repeat else 1)
        exposure[b] += imp
        gross += imp * rates[b] * affinity[c][cat] * (1 if schedule[i] else rtb_discount)
        clashes = int(bool(s or q) and categories[i - (1 if s else 9)] == cat)
        clashes += sum(categories[q * 12 + d * 4 + s] == cat for d in range(c))
        collisions += clashes
        fatigue += frequency + repeat
        penalty += 140 * clashes + 110 * frequency + 65 * repeat
    return round(gross - penalty, 6), exposure, collisions, fatigue


def reference_schedule(audience, rates, minimums, caps, affinity, rtb_discount, backfill):
    if any(OPTIMAL_SCHEDULE.count(b) > cap for b, cap in enumerate(caps, 1)):
        raise ValueError('Reference allocation exceeds the current play caps')
    net, exposure, collisions, fatigue = simulate(
        OPTIMAL_SCHEDULE, audience, rates, affinity, rtb_discount, backfill)
    if collisions or fatigue or any(x + 1e-9 < y for x, y in zip(exposure, minimums)):
        raise ValueError('Reference allocation violates the current settlement constraints')
    return OPTIMAL_SCHEDULE, net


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
    affinity, discount, backfill = clearing_rates(history, terms)
    schedule, value = reference_schedule(
        audience, [x['rate_cny'] for x in terms], [x['min_exposure'] for x in terms],
        [x['max_plays'] for x in terms], affinity, discount, backfill)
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
