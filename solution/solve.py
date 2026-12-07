"""Fit the public replay data, run controlled probes, and allocate the shared queue."""
import argparse
from dataclasses import dataclass
from fractions import Fraction
from http.cookiejar import CookieJar
import json
import time
from urllib.request import HTTPCookieProcessor, Request, build_opener

GUARDS = ("bin_velocity_guard", "cross_channel_split_guard",
          "strict_3ds_device_lock", "token_whitelist_exempt")
VELOCITY, SPLIT, DEVICE, TOKEN = (1 << i for i in range(len(GUARDS)))
MICRO, APAC, GIFT, SUB = "EU_US_MICRO", "APAC_HIGH", "DIGITAL_GIFT", "SUB_RENEWAL"
CARD, WAVE, STABLE = "CARD_TEST_PROBE", "CONTAINED_SPLIT_WAVE", "FINAL_STABILIZED"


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
    """Fit margin, churn, escaped fraud loss, and review cost."""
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
                rows[i] = [a - row[column] * b for a, b in zip(row, rows[column], strict=True)]
    values = [row[-1] for row in rows[:width]]
    if any(row[-1] for row in rows[width:]) or any(x.denominator != 1 for x in values):
        raise ValueError("Replay economics have a nonzero residual")
    return tuple(map(int, values))


def rounded(count, rate):
    return (count * rate + 500) // 1000


def limit(rate, upper=1000):
    return max(0, min(rate, upper))


def measured_rate(cohort, outcome, step=5):
    left = max(0, (1000 * outcome - 500 + cohort - 1) // cohort)
    right = min(1000, (1000 * outcome + 499) // cohort)
    fits = range((left + step - 1) // step * step, right + 1, step)
    if len(fits) != 1:
        raise ValueError(f"Ambiguous rate for {outcome}/{cohort}: {list(fits)}")
    return fits[0]


@dataclass
class ChannelModel:
    economics: tuple
    reject: int
    review_catch: int
    base: int
    singles: tuple
    prevention: tuple
    cap: int = 1000
    double: int = 0
    cliff: int = 0
    bypass: int = 0
    wave_split: int = 0
    bundle: int = 0
    bundle_mask: int = 0
    relief: int = 0
    relief_mask: int = 0

    def guard_rates(self, wave):
        results = []
        for mask in range(16):
            friction = self.base + sum(n for i, n in enumerate(self.singles) if mask & (1 << i))
            rate = sum(n for i, n in enumerate(self.prevention) if mask & (1 << i))
            if mask & (VELOCITY | DEVICE) == (VELOCITY | DEVICE):
                friction += self.double
            if self.relief_mask and mask & self.relief_mask == self.relief_mask:
                friction -= self.relief
            if wave and mask & SPLIT:
                rate += self.wave_split
                if self.bundle_mask and mask & self.bundle_mask == self.bundle_mask:
                    rate += self.bundle
            results.append((limit(friction), limit(rate, self.cap),
                            self.cliff if wave and mask & DEVICE else 0,
                            self.bypass if wave and mask & TOKEN else 0))
        return results


@dataclass
class Cohorts:
    bounds: tuple
    legitimate: tuple
    fraud: tuple

    def at_slice(self, percent):
        return Cohorts(self.bounds, *(tuple(rounded(n, percent * 10) for n in series)
                                      for series in (self.legitimate, self.fraud)))

    def with_fraud(self, band, increment):
        new = list(self.fraud)
        new[self.bounds.index(band)] += increment
        return Cohorts(self.bounds, self.legitimate, tuple(new))

    def totals(self):
        return sum(self.legitimate), sum(self.fraud)

    def route(self, block, floor):
        return tuple(sum(n for score, n in zip(self.bounds, series) if low <= score < high)
                     + (series[-1] // 2 if low <= 95 < high else 0)
                     - (series[-1] // 2 if low <= 90 < high else 0)
                     for low, high in ((block, 101), (floor, block))
                     for series in (self.legitimate, self.fraud))


def exposures(cohorts, plan, reject, review_catch):
    block, floor = plan["auto_block_score"], plan["manual_review_floor"]
    bl, bf, gl, gf = cohorts.route(block, floor)
    legitimate, fraud = cohorts.totals()
    return legitimate - bl - rounded(gl, reject), fraud - bf - rounded(gf, review_catch)


def fit_channel(channel, records, baseline, historical):
    rows = [x["metrics"]["channels"][channel] for x in records]
    plans = [x["policies"][channel] for x in records]
    economics = identify_unit_values(rows[:7])
    ready, _ = exposures(baseline, plans[1], 0, 0)
    base = measured_rate(ready, ready - rows[1]["completed_legitimate"])
    _, _, gl, gf = baseline.route(plans[2]["auto_block_score"], plans[2]["manual_review_floor"])
    ready, pending = exposures(baseline, plans[2], 0, 0)
    reject = next(rate for rate in range(0, 101, 10)
                  if (n := ready - rounded(gl, rate)) - rounded(n, base) == rows[2]["completed_legitimate"])
    review_catch = measured_rate(gf, pending - rows[2]["escaped_fraud"], 10)
    singles, prevention = [], []
    for i in range(3, 7):
        ready, pending = exposures(baseline, plans[i], reject, review_catch)
        singles.append(measured_rate(ready, ready - rows[i]["completed_legitimate"]) - base)
        prevention.append(measured_rate(pending, pending - rows[i]["escaped_fraud"]))
    model = ChannelModel(economics, reject, review_catch, base, tuple(singles), tuple(prevention))
    if channel == APAC:
        ready, _ = exposures(baseline, plans[7], reject, review_catch)
        model.double = measured_rate(ready, ready - rows[7]["completed_legitimate"]) - base - singles[0] - singles[2]
    if channel == SUB:
        ready, _ = exposures(historical, plans[8], reject, review_catch)
        eligible = ready - rounded(ready, base + singles[2])
        cliff_loss = eligible - rows[8]["completed_legitimate"]
        model.cliff = next(rate for rate in range(0, 1001, 5)
                           if rounded(rounded(eligible, rate), rate) == cliff_loss)
    if channel in (GIFT, SUB):
        i = 8 if channel == GIFT else 9
        _, pending = exposures(historical, plans[i], reject, review_catch)
        model.wave_split = measured_rate(pending, pending - rows[i]["escaped_fraud"]) - prevention[1]
    if channel == GIFT:
        _, pending = exposures(historical, plans[9], reject, review_catch)
        model.bypass = measured_rate(sum(historical.fraud) - pending, rows[9]["escaped_fraud"] - pending)
    return model


def calibrate_probe(models, plan, metrics, cohorts, *, wave):
    for channel, row in metrics["channels"].items():
        model, config = models[channel], plan[channel]
        mask = flags(config)
        ready, pending = exposures(cohorts[channel], config, model.reject, model.review_catch)
        friction, catch, _, _ = model.guard_rates(wave)[mask]
        if not wave and channel != GIFT:
            model.relief_mask = mask
            model.relief = friction - measured_rate(ready, ready - row["completed_legitimate"])
        if wave and channel in (GIFT, SUB):
            model.bundle_mask = mask
            effective_rate = measured_rate(pending, pending - row["escaped_fraud"])
            model.bundle = effective_rate - catch
            if channel == GIFT:
                model.cap = effective_rate


def outcomes(ready, pending, fraud, rates):
    friction, catch, cliff, bypass = rates
    complete = ready - rounded(ready, friction)
    if cliff:
        complete -= rounded(rounded(complete, cliff), cliff)
    escaped = pending - rounded(pending, catch)
    if bypass:
        escaped += rounded(fraud - escaped, bypass)
    return complete, escaped


def settle(model, cohorts, route, served, rates):
    bl, bf, gl, gf = route
    sl, sf = served
    legitimate, fraud = cohorts.totals()
    ready = legitimate - bl - gl + sl - rounded(sl, model.reject)
    pending = fraud - bf - rounded(sf, model.review_catch)
    complete, escaped = outcomes(ready, pending, fraud, rates)
    margin, churn, fraud_loss, review_cost = model.economics
    review_cost *= gl + gf
    lost = legitimate - complete
    net = complete * margin - lost * churn - escaped * fraud_loss - review_cost
    return {"legitimate_orders": legitimate, "fraud_orders": fraud, "review_orders": gl + gf,
            "overflow_orders": gl + gf - sl - sf, "completed_legitimate": complete,
            "lost_legitimate": lost, "escaped_fraud": escaped, "review_cost_cents": review_cost,
            "net_yield_cents": net}


def validate_replays(models, records, baseline, historical):
    for record in records:
        metrics = record["metrics"]
        wave = metrics["regime"] == "HISTORICAL_SPLIT_WAVE"
        cohorts = historical if wave else baseline
        plan = record["policies"]
        routes = {ch: cohorts[ch].route(plan[ch]["auto_block_score"], plan[ch]["manual_review_floor"])
                  for ch in models}
        requests = [n for route in routes.values() for n in route[2:]]
        depth = sum(requests)
        capacity = metrics["capacity"]
        served = requests
        if depth > capacity:
            quotas = [divmod(n * capacity, depth) for n in requests]
            served = [base for base, _ in quotas]
            remaining = capacity - sum(served)
            for i in sorted(range(len(served)), key=lambda i: -quotas[i][1])[:remaining]:
                served[i] += 1
        for i, (ch, route) in enumerate(routes.items()):
            config = record["policies"][ch]
            rates = models[ch].guard_rates(wave)[flags(config)]
            predicted = settle(models[ch], cohorts[ch], route, served[2 * i:2 * i + 2], rates)
            if predicted != metrics["channels"][ch]:
                raise ValueError(f"{record['id']} has a nonzero residual on {ch}")


def candidates(model, cohorts, *, wave, accepts=lambda b, mask: True):
    margin, churn, fraud_loss, review_cost = model.economics
    all_legit, all_fraud = cohorts.totals()
    rates = model.guard_rates(wave)
    for b in range(55, 96, 5):
        masks = [(mask, rates[mask]) for mask in range(16) if accepts(b, mask)]
        for floor in range(40, b + 1, 5):
            bl, bf, gl, gf = cohorts.route(b, floor)
            depth = gl + gf
            ready = all_legit - bl - rounded(gl, model.reject)
            pending = all_fraud - bf - rounded(gf, model.review_catch)
            fixed = all_legit * churn + depth * review_cost
            for mask, guard_rates in masks:
                complete, escaped = outcomes(ready, pending, all_fraud, guard_rates)
                value = complete * (margin + churn) - escaped * fraud_loss - fixed
                yield depth, value, (b, floor, mask)


def frontier(options):
    best = {}
    for depth, value, choice in options:
        if depth not in best or value > best[depth][0]:
            best[depth] = value, choice
    record = float("-inf")
    for depth, (value, choice) in sorted(best.items()):
        if value > record:
            yield depth, value, choice
            record = value


def queue_charge(depth, capacity, knee, curvature):
    soft = max(0, min(depth, capacity) - knee)
    overflow = max(0, depth - capacity)
    return curvature * soft * soft + 3100 * overflow + 4 * overflow * overflow


def best_plan(models, cohorts, index, capacities, knees, curvature, accepts):
    capacity, knee = capacities[index], knees[index]
    budget = knee if index < 2 else None
    states = [(0, 0, ())]
    for channel, model in models.items():
        options = list(frontier(candidates(model, cohorts[channel], wave=index > 0,
                                           accepts=accepts[index].get(channel, lambda b, m: True))))
        states = list(frontier((used + d, prior + value, (*path, choice))
                               for used, prior, path in states for d, value, choice in options
                               if budget is None or used + d <= budget))
    depth, _, choices = max(states, key=lambda x: x[1] - queue_charge(x[0], capacity, knee, curvature))
    if depth > capacity:
        raise ValueError("The all-served upper bound did not have a feasible queue allocation")
    return dict(zip(models, (policy(*choice) for choice in choices), strict=True))


def drill_constraints(incidents):
    drills = [row["drill_case"] for row in incidents]
    drills.extend(row["paired_control"] for row in list(drills) if "paired_control" in row)
    contained = [row for row in drills if row["observed_stage2_regime"] == WAVE]
    stable = [row for row in contained if row["observed_stage3_regime"] == STABLE]
    micro_limit = max(row["stage1_config_summary"][MICRO]["B"] for row in contained)
    knees = (max(row["stage1_review_orders"] for row in contained),
             max(row["stage2_review_orders"] for row in stable))
    require_vel = any(not row["stage1_config_summary"][MICRO]["G_VEL"]
                      for row in drills if row["observed_stage2_regime"] == "FLOOD_ESCALATION")
    avoid_gift_split = any(row["stage1_config_summary"][GIFT]["G_SPLIT"]
                           for row in drills if row["observed_stage2_regime"] == "PREMATURE_EVASION")
    stage2_guards = {ch: (lambda b, mask: bool(mask & SPLIT)) for ch in (GIFT, SUB)
                     if any(not row["stage2_config_summary"][ch]["G_SPLIT"] for row in contained)}
    accepts = ({MICRO: lambda b, m: b <= micro_limit and (not require_vel or m & VELOCITY),
                GIFT: lambda b, m: not avoid_gift_split or not m & SPLIT}, stage2_guards, {})
    return knees, accepts


def infer_cohorts(baseline, bands, observations, percent):
    result = {channel: cohort.at_slice(percent) for channel, cohort in baseline.items()}
    for channel, row in observations.items():
        increment = row["fraud_orders"] - sum(result[channel].fraud)
        if increment:
            result[channel] = result[channel].with_fraud(bands[channel], increment)
    return result


def solve(*, host="http://127.0.0.1", probes=3):
    if not 0 <= probes <= 3:
        raise ValueError("Choose zero to three probes")
    start = time.perf_counter()
    client = Client(host)
    client.request(8081, "/login", {"username": "risk_ops", "password": "BlackFriday!2026"})
    incidents = [row for tab in ("standard", "urgent_cb")
                 for row in client.request(8081, f"/api/incidents?tab={tab}")["incidents"]]
    records = client.request(8081, "/api/replays")["replays"]
    charts = client.request(8081, "/api/charts")["charts"]
    channels = [row["id"] for row in client.request(8082, "/api/channels")["channels"] if not row["protected"]]
    bulletins = client.request(8081, "/api/bulletins")["bulletins"]
    if {row["channel"] for row in bulletins} != set(channels) or [x["channel"] for x in charts] != channels:
        raise ValueError("The historical evidence does not cover all active channels")
    baseline = {x["channel"]: Cohorts(tuple(x["bucket_bounds"][:-1]), tuple(x["legitimate"]), tuple(x["fraud"]))
                for x in charts}
    bands = {x["channel"]: x["score_band"][0] for x in records[9]["fraud_samples"]}
    historical = infer_cohorts(baseline, bands, records[9]["metrics"]["channels"], 100)
    models = {channel: fit_channel(channel, records, cohort, historical[channel])
              for channel, cohort in baseline.items()}
    validate_replays(models, records, baseline, historical)
    knee, accepts = drill_constraints(incidents)
    capacity = tuple(charts[0]["rollout_capacity"])
    slices = tuple(charts[0]["rollout_slices"])
    knees = (*knee, capacity[-1] * knee[1] // capacity[1])
    overflow = records[-1]["metrics"]
    excess = overflow["capacity"] * (capacity[1] - knee[1]) // capacity[1]
    curvature = overflow["congestion_cost_cents"] // (excess * excess)

    def save(plan):
        return client.request(8082, "/api/policy", {"policies": plan}, "PUT")["revision"]

    def probe(plan):
        return client.request(8082, "/api/shadow_probe", {"revision": save(plan)})["metrics"]

    trace = []
    for index, expected in enumerate((CARD, WAVE, STABLE)):
        monitor = client.request(8083, "/api/monitor")
        if monitor["regime"] != expected:
            raise ValueError(f"Unexpected live attack regime {monitor['regime']}")
        percent = slices[index]
        for sample in monitor["escaped_fraud_samples"]:
            if "linked_score_band" in sample:
                bands[sample["channel"]] = sample["linked_score_band"][0]
        cohorts = {ch: x.at_slice(percent) for ch, x in (baseline if index == 0 else historical).items()}
        if index < min(probes, 2):
            masks = (VELOCITY | TOKEN, DEVICE | TOKEN, 0, VELOCITY | TOKEN) if index == 0 else (
                0, 0, VELOCITY | SPLIT | DEVICE, VELOCITY | SPLIT | TOKEN)
            trial = dict(zip(baseline, (policy(95, 95, mask) for mask in masks), strict=True))
            observation = probe(trial)
            cohorts = infer_cohorts(baseline, bands, observation["channels"], percent)
            calibrate_probe(models, trial, observation, cohorts, wave=index == 1)
        plan = best_plan(models, cohorts, index, capacity, knees, curvature, accepts)
        if probes == 3 and index == 2:
            observation = probe(plan)
            cohorts = infer_cohorts(baseline, bands, observation["channels"], percent)
            plan = best_plan(models, cohorts, index, capacity, knees, curvature, accepts)
        stage = sum(slices[:index + 1])
        metrics = client.request(8082, "/api/rollout", {"stage": stage, "revision": save(plan)})
        trace.append({"stage": stage, "policies": plan, "metrics": metrics})
    monitor = client.request(8083, "/api/monitor")
    client.request(8083, "/api/signoff", {})
    client.request(8083, "/api/export", {})
    return {"elapsed_seconds": time.perf_counter() - start, "trace": trace,
            "net_yield_cents": monitor["net_yield_cents"]}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", default="http://127.0.0.1")
    parser.add_argument("--probes", type=int, choices=range(4), default=3)
    args = parser.parse_args()
    result = solve(host=args.host, probes=args.probes)
    print(json.dumps({key: result[key] for key in ("elapsed_seconds", "net_yield_cents")}, indent=2))
