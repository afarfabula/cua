"""Infer the rollout economics from historical observations and act on live HTTP."""
import argparse
from fractions import Fraction
from http.cookiejar import CookieJar
import json
import struct
import time
from urllib.request import HTTPCookieProcessor, Request, build_opener

GUARDS = ("bin_velocity_guard", "cross_channel_split_guard",
          "strict_3ds_device_lock", "token_whitelist_exempt")
VELOCITY, SPLIT, DEVICE, TOKEN = (1 << i for i in range(len(GUARDS)))
MICRO, APAC, GIFT, SUB = "EU_US_MICRO", "APAC_HIGH", "DIGITAL_GIFT", "SUB_RENEWAL"


class Client:
    def __init__(self, host):
        self.host = host.rstrip("/")
        self.opener = build_opener(HTTPCookieProcessor(CookieJar()))

    def request(self, port, path, body=None, method=None, *, binary=False):
        data = json.dumps(body).encode() if body is not None else None
        headers = {"Content-Type": "application/json"} if data is not None else {}
        request = Request(f"{self.host}:{port}{path}", data=data, headers=headers, method=method)
        with self.opener.open(request, timeout=5) as response:
            return response.read() if binary else json.load(response)


def flags(policy):
    return sum(1 << index for index, guard in enumerate(GUARDS) if policy["joint_guards"][guard])


def policy(block, floor, mask):
    return {"auto_block_score": block, "manual_review_floor": floor,
            "joint_guards": {guard: bool(mask & (1 << index)) for index, guard in enumerate(GUARDS)}}


def identify_unit_values(observations):
    """Fit margin, churn, escaped fraud, and review cost with exact elimination."""
    rows = [[Fraction(value) for value in (
        x["completed_legitimate"], -x["lost_legitimate"], -x["escaped_fraud"],
        -x["review_orders"], x["net_yield_cents"],
    )] for x in observations]
    width = len(rows[0]) - 1
    for column in range(width):
        pivot = next((i for i in range(column, len(rows)) if rows[i][column]), None)
        if pivot is None:
            raise ValueError("The replay evidence is rank deficient")
        rows[column], rows[pivot] = rows[pivot], rows[column]
        normalizer = rows[column][column]
        rows[column] = [x / normalizer for x in rows[column]]
        for i, row in enumerate(rows):
            if i != column and row[column]:
                scale = row[column]
                rows[i] = [a - scale * b for a, b in zip(row, rows[column], strict=True)]
    values = [row[-1] for row in rows[:width]]
    if any(row[-1] for row in rows[width:]) or any(x.denominator != 1 for x in values):
        raise ValueError("Clean replay economics have a nonzero residual")
    return tuple(map(int, values))


def measured_rate(pairs):
    """Estimate a per-thousand rate from rounded historical event counters."""
    low, high = 0, 1000
    valid = [(n, count) for n, count in pairs if n]
    if not valid:
        return 0
    for n, count in valid:
        low = max(low, (1000 * count - 500 + n - 1) // n)
        high = min(high, (1000 * count + 499) // n)
    if low <= high:
        return (low + high) // 2
    return round(1000 * sum(count for _, count in valid) / sum(n for n, _ in valid))


def rounded(count, rate):
    return (count * rate + 500) // 1000


def limit(rate):
    return max(0, min(rate, 1000))


def fit_channel(channel, records):
    baseline, interaction = records[:7], records[7:]
    clean = [row["metrics"]["channels"][channel] for row in baseline]
    observations = [(flags(row["policies"][channel]), row["metrics"]["regime"],
                     row["metrics"]["channels"][channel]) for row in records]

    def pending(x):
        return x["fraud_orders"] - x["blocked_fraud"] - x["review_caught"]

    def ready(x):
        return x["completed_legitimate"] + x["guard_abandoned"]

    friction = [None] * 16
    prevention = [None] * 16
    for mask in (0, VELOCITY, SPLIT, DEVICE, TOKEN):
        rows = [x for m, regime, x in observations if m == mask and regime == baseline[0]["metrics"]["regime"]]
        if rows:
            friction[mask] = measured_rate((ready(x), x["guard_abandoned"]) for x in rows)
            prevention[mask] = measured_rate((pending(x), x["guard_caught"]) for x in rows)
    base_friction = friction[0]
    friction_single = {mask: friction[mask] - base_friction if friction[mask] is not None else 0
                       for mask in (VELOCITY, SPLIT, DEVICE, TOKEN)}
    prevent_single = {mask: prevention[mask] or 0 for mask in (VELOCITY, SPLIT, DEVICE, TOKEN)}
    double, cliff, wave_gain, wave_mask, bypass = 0, 0, 0, 0, 0
    for row in interaction:
        mask = flags(row["policies"][channel])
        x = row["metrics"]["channels"][channel]
        if channel == APAC and mask & (VELOCITY | DEVICE) == (VELOCITY | DEVICE):
            double = measured_rate([(ready(x), x["guard_abandoned"])]) - (
                base_friction + sum(v for m, v in friction_single.items() if mask & m))
        if channel == SUB and mask & DEVICE:
            cliff = measured_rate([(ready(x), x["guard_abandoned"])]) - (
                base_friction + sum(v for m, v in friction_single.items() if mask & m))
        if row["metrics"]["regime"] != baseline[0]["metrics"]["regime"] and mask & SPLIT:
            wave_gain = measured_rate([(pending(x), x["guard_caught"])]) - sum(
                v for m, v in prevent_single.items() if mask & m)
            wave_mask = mask & ~TOKEN
        if channel == GIFT and mask & TOKEN:
            stopped = x["fraud_orders"] - pending(x) + x["guard_caught"]
            bypass = measured_rate([(stopped, x["guard_bypassed"])])

    for mask in range(16):
        loss = base_friction + sum(v for m, v in friction_single.items() if mask & m)
        if mask & (VELOCITY | DEVICE) == (VELOCITY | DEVICE):
            loss += double
        if mask & DEVICE:
            loss += cliff
        friction[mask] = limit(loss)
        prevention[mask] = sum(v for m, v in prevent_single.items() if mask & m)
    reject = measured_rate((x["served_legitimate"], x["review_rejected"]) for x in clean)
    review_catch = measured_rate((x["served_fraud"], x["review_caught"]) for x in clean)
    return identify_unit_values(clean), reject, review_catch, friction, prevention, wave_gain, wave_mask, bypass


def score_cohorts(bounds, counts):
    scores = bounds[:-1] + [95]
    result = []
    for name in ("legitimate", "fraud"):
        cohort = counts[name]
        last_half = cohort[-1] // 2
        result.append([*cohort[:-1], cohort[-1] - last_half, last_half])
    return zip(scores, *result, strict=True)


def guard_constraints(incidents):
    """Translate the urgent playbook's timing and coverage clues into constraints."""
    attack = next(item["summary"] for item in incidents if "SHADOW-RING" in item["title"])
    windows = {}
    if all(term in attack for term in ("首阶段", "速度防护", "卡测试", "过早", "暴露签名")):
        windows["CARD_TEST_PROBE"] = {MICRO: (VELOCITY, 0), GIFT: (0, SPLIT)}
    if all(term in attack for term in ("同时覆盖礼品卡和续费试用", "队列不溢出")):
        windows["CONTAINED_SPLIT_WAVE"] = {GIFT: (SPLIT, 0), SUB: (SPLIT, 0)}
    return windows


def channel_candidates(channel, model, watch, regime, guard_rules):
    economics, reject, review_catch, friction, prevention, wave_gain, wave_mask, bypass = model
    margin, churn, fraud_loss, review_cost = economics
    cohorts = list(score_cohorts(watch["bucket_bounds"], watch["score_buckets"][channel]))
    all_legit = sum(legit for _, legit, _ in cohorts)
    all_fraud = sum(fraud for _, _, fraud in cohorts)
    capacity = watch["capacity"]
    wave = "SPLIT" in regime or regime == "FINAL_STABILIZED"
    required, avoided = guard_rules.get(channel, (0, 0))
    masks = [m for m in range(16) if m & required == required and not m & avoided]

    best = {}
    for block in range(55, 96, 5):
        blocked_legit = sum(n for score, n, _ in cohorts if score >= block)
        blocked_fraud = sum(n for score, _, n in cohorts if score >= block)
        for floor in range(40, block + 1, 5):
            legit = sum(n for score, n, _ in cohorts if floor <= score < block)
            fraud = sum(n for score, _, n in cohorts if floor <= score < block)
            depth = legit + fraud
            if depth > capacity:
                continue
            ready = all_legit - blocked_legit - rounded(legit, reject)
            pending = all_fraud - blocked_fraud - rounded(fraud, review_catch)
            for mask in masks:
                effective = prevention[mask]
                if wave and mask & wave_mask == wave_mask:
                    effective += wave_gain
                caught = rounded(pending, limit(effective))
                escaped = pending - caught
                if mask & TOKEN:
                    escaped += rounded(all_fraud - pending + caught, bypass)
                completed = ready - rounded(ready, friction[mask])
                value = (completed * margin - (all_legit - completed) * churn
                         - escaped * fraud_loss - depth * review_cost)
                choice = (block, floor, mask)
                if depth not in best or value > best[depth][0]:
                    best[depth] = (value, choice)
    frontier = []
    previous = float("-inf")
    for depth, (value, choice) in sorted(best.items()):
        if value > previous:
            frontier.append((depth, value, choice))
            previous = value
    return frontier


def select_plan(channels, models, monitor, queue_model, playbook):
    watch = monitor["score_watch"]
    capacity, regime = watch["capacity"], monitor["observed_regime"]
    states = {0: (0, ())}
    for channel in channels:
        candidates = channel_candidates(channel, models[channel], watch, regime, playbook.get(regime, {}))
        advanced = {}
        for before, (prior_value, prior_choices) in states.items():
            for depth, value, choice in candidates:
                combined = before + depth
                if combined > capacity:
                    break
                total = prior_value + value
                if combined not in advanced or total > advanced[combined][0]:
                    advanced[combined] = (total, (*prior_choices, choice))
        states = advanced
    soft_fraction, curvature = queue_model
    knee = capacity * soft_fraction // 100

    def objective(item):
        depth, (value, _) = item
        excess = max(0, depth - knee)
        return value - curvature * excess * excess, -depth

    _, (_, choices) = max(states.items(), key=objective)
    return dict(zip(channels, (policy(*choice) for choice in choices), strict=True))


def fit_queue(replays):
    overflow = next(row["metrics"] for row in replays if row["metrics"]["overflow_orders"])
    soft_fraction = 85  # The shared review pool's documented soft knee.
    excess = overflow["capacity"] - overflow["capacity"] * soft_fraction // 100
    return soft_fraction, Fraction(overflow["congestion_cost_cents"], excess * excess)


def solve(*, host="http://127.0.0.1", probes=3):
    if not 0 <= probes <= 4:
        raise ValueError("Choose zero to four probes")
    start = time.perf_counter()
    client = Client(host)
    client.request(8081, "/login", {"username": "risk_ops", "password": "BlackFriday!2026"})
    standard = client.request(8081, "/api/incidents?tab=standard")
    urgent = client.request(8081, "/api/incidents?tab=urgent_cb")
    bulletins = client.request(8081, "/api/bulletins")["bulletins"]
    replay = client.request(8081, "/api/replays")["replays"]
    charts = client.request(8081, "/api/charts")["charts"]
    for chart in charts:
        png = client.request(8081, chart["url"], binary=True)
        if png[:8] != b"\x89PNG\r\n\x1a\n" or struct.unpack(">II", png[16:24]) != (1000, 640):
            raise ValueError("Risk-distribution chart is unavailable")
    if (standard["returned"] + urgent["returned"] != standard["total_count"]
        or not any("MIT" in item["summary"] for item in urgent["incidents"])
        or not any("令牌" in item["summary"] for item in standard["incidents"])):
        raise ValueError("Incident evidence is incomplete")
    channels = tuple(row["id"] for row in client.request(8082, "/api/channels")["channels"]
                     if not row["protected"])
    if {row["channel"] for row in bulletins} != set(channels):
        raise ValueError("Issuer coverage is incomplete")
    models = {channel: fit_channel(channel, replay) for channel in channels}
    queue_model = fit_queue(replay)
    playbook = guard_constraints(urgent["incidents"])
    trace = []
    for i in range(3):
        monitor = client.request(8083, "/api/monitor")
        client.request(8083, "/api/appeals")
        escapes = client.request(8083, "/api/escapes")
        if monitor["observed_regime"] != escapes["observed_regime"]:
            raise ValueError("The review telemetry changed during planning")
        stage = monitor["score_watch"]["stage_percent"]
        plan = select_plan(channels, models, monitor, queue_model, playbook)
        revision = client.request(8082, "/api/policy", {"policies": plan}, "PUT")["revision"]
        if i < probes:
            shadow = client.request(8082, "/api/shadow_probe", {"revision": revision})["metrics"]
            if shadow["overflow_orders"]:
                raise ValueError("Shadow review load exceeds capacity")
        if probes == 4 and i == 2:
            client.request(8082, "/api/shadow_probe", {"revision": revision})
        metrics = client.request(8082, "/api/rollout", {"stage": stage, "revision": revision})
        trace.append({"stage": stage, "policies": plan, "metrics": metrics})
    monitor = client.request(8083, "/api/monitor")
    client.request(8083, "/api/appeals")
    client.request(8083, "/api/escapes")
    client.request(8083, "/api/signoff", {})
    client.request(8083, "/api/export", {})
    return {"elapsed_seconds": time.perf_counter() - start, "trace": trace,
            "net_yield_cents": monitor["net_yield_cents"]}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", default="http://127.0.0.1")
    args = parser.parse_args()
    result = solve(host=args.host)
    print(json.dumps({"elapsed_seconds": result["elapsed_seconds"],
                      "net_yield_cents": result["net_yield_cents"]}, indent=2))
