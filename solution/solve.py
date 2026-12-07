"""Infer the rollout economics from historical observations and act on live HTTP."""
import argparse
from dataclasses import dataclass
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


def rate_interval(pairs):
    """Invert the engine's integer rounding for every observed cohort."""
    low, high = 0, 1000
    for n, count in pairs:
        if n:
            low = max(low, (1000 * count - 500 + n - 1) // n)
            high = min(high, (1000 * count + 499) // n)
    return low, high


def measured_rate(pairs):
    low, high = rate_interval(pairs)
    if low > high:
        raise ValueError("Observed rates have a nonzero residual")
    return (low + high) // 2


def rounded(count, rate):
    return (count * rate + 500) // 1000


def limit(rate):
    return max(0, min(rate, 1000))


def split_wave(regime):
    return "SPLIT" in regime or regime == "FINAL_STABILIZED"


def pending(x):
    return x["fraud_orders"] - x["blocked_fraud"] - x["review_caught"]


def ready(x):
    return x["completed_legitimate"] + x["guard_abandoned"]


@dataclass
class ChannelModel:
    economics: tuple
    reject: int
    review_catch: int
    friction: tuple
    prevention: tuple
    wave_split: int
    split_synergy: int
    token_bypass: int
    renewal_cliff: int
    double_friction: int
    micro_token_relief: int

    def abandoned(self, count, mask):
        loss = rounded(count, self.friction[mask])
        if mask & DEVICE and self.renewal_cliff:
            loss += rounded(rounded(count, self.renewal_cliff), self.renewal_cliff)
        return min(count, loss)

    def caught(self, count, mask, wave):
        rate = self.prevention[mask]
        if wave and mask & SPLIT:
            rate += self.wave_split
            if mask & (VELOCITY | SPLIT | DEVICE) == (VELOCITY | SPLIT | DEVICE):
                rate += self.split_synergy
        return rounded(count, limit(rate))


def fit_renewal_device(observations, base, singles):
    """Fit the device rate and two successive challenge losses together."""
    trials = [(ready(x), x["guard_abandoned"], base + sum(
        value for bit, value in singles.items() if bit != DEVICE and mask & bit))
              for mask, _, x in observations if mask & DEVICE]
    fits = []
    for cliff in range(1001):
        low, high = -1000, 1000
        for cohort, abandoned, without_device in trials:
            residual = abandoned - rounded(rounded(cohort, cliff), cliff)
            left, right = rate_interval([(cohort, residual)])
            low = max(low, left - without_device)
            high = min(high, right - without_device)
        if low <= high:
            fits.append(((low + high) // 2, cliff))
    if not fits:
        raise ValueError("Renewal device trials have a nonzero residual")
    return fits[len(fits) // 2]


def fit_channel(channel, records):
    observations = [(flags(row["policies"][channel]), row["metrics"]["regime"],
                     row["metrics"]["channels"][channel]) for row in records]
    switches = (VELOCITY, SPLIT, DEVICE, TOKEN)

    def friction_rate(mask):
        return measured_rate((ready(x), x["guard_abandoned"]) for m, _, x in observations if m == mask)

    def catch_rate(mask, wave=False):
        return measured_rate((pending(x), x["guard_caught"]) for m, regime, x in observations
                             if m == mask and (split_wave(regime) == wave or not mask & SPLIT))

    base = friction_rate(0)
    singles = {bit: friction_rate(bit) - base for bit in switches if channel != SUB or bit != DEVICE}
    catches = {bit: catch_rate(bit) for bit in switches}
    double, cliff, relief, wave_split, synergy, bypass = 0, 0, 0, 0, 0, 0
    if channel == APAC:
        double = friction_rate(VELOCITY | DEVICE) - base - singles[VELOCITY] - singles[DEVICE]
    if channel == MICRO:
        relief = base + singles[VELOCITY] + singles[TOKEN] - friction_rate(VELOCITY | TOKEN)
    if channel == SUB:
        singles[DEVICE], cliff = fit_renewal_device(observations, base, singles)
    if channel in (GIFT, SUB):
        wave_split = catch_rate(SPLIT, wave=True) - catches[SPLIT]
    if channel == GIFT:
        synergy = catch_rate(VELOCITY | SPLIT | DEVICE | TOKEN, wave=True) - sum(catches.values()) - wave_split
        bypass = measured_rate((x["fraud_orders"] - pending(x) + x["guard_caught"], x["guard_bypassed"])
                               for mask, _, x in observations if mask & TOKEN)

    friction, prevention = [], []
    for mask in range(16):
        loss = base + sum(v for m, v in singles.items() if mask & m)
        if mask & (VELOCITY | DEVICE) == (VELOCITY | DEVICE):
            loss += double
        if mask & (VELOCITY | TOKEN) == (VELOCITY | TOKEN):
            loss -= relief
        friction.append(limit(loss))
        prevention.append(sum(v for m, v in catches.items() if mask & m))
    rows = [x for _, _, x in observations]
    reject = measured_rate((x["served_legitimate"], x["review_rejected"]) for x in rows)
    review_catch = measured_rate((x["served_fraud"], x["review_caught"]) for x in rows)
    return ChannelModel(identify_unit_values(rows), reject, review_catch, tuple(friction), tuple(prevention),
                        wave_split, synergy, bypass, cliff, double, relief)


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


def channel_candidates(channel, model, watch, regime, guard_rules, capture_value):
    margin, churn, fraud_loss, review_cost = model.economics
    cohorts = list(score_cohorts(watch["bucket_bounds"], watch["score_buckets"][channel]))
    all_legit = sum(legit for _, legit, _ in cohorts)
    all_fraud = sum(fraud for _, _, fraud in cohorts)
    capacity = watch["capacity"]
    wave = split_wave(regime)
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
            review_caught = rounded(fraud, model.review_catch)
            ready_orders = all_legit - blocked_legit - rounded(legit, model.reject)
            pending_orders = all_fraud - blocked_fraud - review_caught
            for mask in masks:
                caught = model.caught(pending_orders, mask, wave)
                escaped = pending_orders - caught
                if mask & TOKEN:
                    escaped += rounded(all_fraud - escaped, model.token_bypass)
                completed = ready_orders - model.abandoned(ready_orders, mask)
                value = (completed * margin - (all_legit - completed) * churn
                         - escaped * fraud_loss - depth * review_cost + review_caught * capture_value)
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


def select_plan(channels, models, monitor, queue_model, playbook, capture_value):
    watch = monitor["score_watch"]
    capacity, regime = watch["capacity"], monitor["observed_regime"]
    states = {0: (0, ())}
    for channel in channels:
        candidates = channel_candidates(channel, models[channel], watch, regime, playbook.get(regime, {}),
                                        capture_value)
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
    if not 0 <= probes <= 3:
        raise ValueError("Choose zero to three probes")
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
    # Direct review captures provide defense in depth when a guard loses coverage.
    # Value each capture at one high-cost review slot per rollout stage.
    capture_value = 3 * max(model.economics[-1] for model in models.values())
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
        plan = select_plan(channels, models, monitor, queue_model, playbook, capture_value)
        revision = client.request(8082, "/api/policy", {"policies": plan}, "PUT")["revision"]
        if i < probes:
            shadow = client.request(8082, "/api/shadow_probe", {"revision": revision})["metrics"]
            if shadow["overflow_orders"]:
                raise ValueError("Shadow review load exceeds capacity")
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
