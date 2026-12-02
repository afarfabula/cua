"""Infer market rules and certify an integer purchase plan from portal observations."""

from itertools import combinations, product
from math import ceil, inf, prod

SUPPLIERS = ("SUP-ALPHA", "SUP-BETA", "SUP-GAMMA", "SUP-DELTA")
HOLD = ("C1", "C2", "C5")
MODULE_LINES = ((0, 1), (1, 2))


def cents(value):
    return round(value * 100)


def scaled(value, percentage):
    return (value * (100 + percentage) + 50) // 100


def market(base, window, volumes, rules):
    result = []
    for quote in base:
        supplier = SUPPLIERS.index(quote["supplier_id"])
        tight = quote["component_id"] in rules["tight"]
        price = scaled(cents(quote["unit_price_cny"]), 3 * max(0, window - (2 if quote["component_id"] in HOLD else 1)))
        cap = quote["window_cap"]
        lead = quote["lead_time_days"] + window - 1
        if tight:
            price = scaled(price, rules["spot_percent"][window - 1])
            lead += rules["spot_days"][window - 1]
        if volumes[supplier] > rules["thresholds"][supplier] and rules["surge"][supplier]:
            price = scaled(price, rules["surge"][supplier])
            cap = cap * (100 - rules["contraction"]) // 100
            lead += rules["slip"]
        result.append((price, cap, lead))
    return result


def curve(knots, pri, alt):
    position = 4 * alt / (pri + alt) if pri + alt else 0
    left = int(position)
    if left == 4:
        return knots[4] / 1000
    return (knots[left] + (position - left) * (knots[left + 1] - knots[left])) / 1000


def yields(counts, bom, curves, rules=None):
    component = [curve(knots, *qty) for knots, qty in zip(curves, counts, strict=True)]
    output = [prod(component[c] for c in range(6) if line[c]) for line in bom]
    if rules is None:
        return output
    for (a, b), lines, delta in zip(rules["pairs"], MODULE_LINES, (rules["pwr"], rules["net"]), strict=True):
        if all(sum(counts[c]) and 1000 * counts[c][1] >= rules["crit"] * sum(counts[c]) for c in (a, b)):
            for line in lines:
                output[line] *= 1 - delta / 1000
    return output


def add_orders(counts, orders):
    for order in orders:
        counts[int(order["component_id"][1:])][order["role"] == "ALTERNATE"] += order["qty"]


def observed_volumes(orders):
    volumes = [0] * 4
    for order in orders:
        volumes[SUPPLIERS.index(order["supplier_id"])] += order["qty"]
    return volumes


def fit(history):
    transitions = []
    lots = []
    for week in history:
        counts = [[0, 0] for _ in range(6)]
        for window in week["windows"]:
            add_orders(counts, window["orders"])
            lots.append(([row[:] for row in counts], week["bom"], week["curves"], window["lots"]))
            if window["next_quotes"] is not None:
                transitions.append((window["window"] + 1, week["opening_quotes"],
                                    observed_volumes(window["orders"]), window["next_quotes"]))
    lower, upper = [0] * 4, [inf] * 4
    slip_samples, surge_samples = set(), [set() for _ in SUPPLIERS]
    contraction = set(range(1, 100))
    spot_observations = {}
    for window, base, volumes, actual in transitions:
        by_id = {quote["quote_id"]: quote for quote in actual}
        for quote in base:
            observed = by_id[quote["quote_id"]]
            supplier = SUPPLIERS.index(quote["supplier_id"])
            cap = quote["window_cap"]
            if observed["window_cap"] == cap:
                lower[supplier] = max(lower[supplier], volumes[supplier])
                component = quote["component_id"]
                price = scaled(cents(quote["unit_price_cny"]), 3 * max(0, window - (2 if component in HOLD else 1)))
                delta = (round(100 * (cents(observed["unit_price_cny"]) / price - 1)),
                         observed["lead_time_days"] - quote["lead_time_days"] - window + 1)
                spot_observations.setdefault((window, component), set()).add(delta)
            else:
                upper[supplier] = min(upper[supplier], volumes[supplier] - 1)
                contraction.intersection_update(p for p in range(1, 100)
                                                if cap * (100 - p) // 100 == observed["window_cap"])
    if any(len(values) != 1 for values in spot_observations.values()):
        raise ValueError("Inconsistent baseline observations")
    tight = sorted({component for (_, component), values in spot_observations.items() if values != {(0, 0)}})
    spot_percent, spot_days = [0] * 4, [0] * 4
    for window in range(2, 5):
        samples = set().union(*(spot_observations.get((window, c), set()) for c in tight))
        if len(samples) != 1:
            raise ValueError("Historical spot observations do not identify a unique adjustment")
        spot_percent[window - 1], spot_days[window - 1] = samples.pop()
    for window, base, _, actual in transitions:
        by_id = {quote["quote_id"]: quote for quote in actual}
        for quote in base:
            observed = by_id[quote["quote_id"]]
            if observed["window_cap"] == quote["window_cap"]:
                continue
            squeezed = quote["component_id"] in tight
            price = scaled(cents(quote["unit_price_cny"]), 3 * max(0, window - (2 if quote["component_id"] in HOLD else 1)))
            price = scaled(price, spot_percent[window - 1] if squeezed else 0)
            delta = round(100 * (cents(observed["unit_price_cny"]) / price - 1))
            surge_samples[SUPPLIERS.index(quote["supplier_id"])].add(delta)
            slip_samples.add(observed["lead_time_days"] - quote["lead_time_days"] - window + 1
                             - (spot_days[window - 1] if squeezed else 0))
    if lower != upper or len(contraction) != 1 or len(slip_samples) != 1 or any(len(s) != 1 for s in surge_samples):
        raise ValueError("Historical market observations do not identify a unique model")
    thermal = []
    baseline = [(counts, yields(counts, bom, curves), actual) for counts, bom, curves, actual in lots]
    historical_bom = history[0]["bom"]
    candidates = [[(a, b) for a, b in combinations(range(1, 6), 2)
                   if tuple(l for l in range(3) if historical_bom[l][a] and historical_bom[l][b]) == lines]
                  for lines in MODULE_LINES]
    for crit, pair1, pair2 in product((250, 500, 750), *candidates):
        inferred = [set(), set()]
        for counts, base, actual in baseline:
            for i, (a, b) in enumerate((pair1, pair2)):
                line = MODULE_LINES[i][i]
                delta = round(1000 * (1 - actual[line]["yield"] / base[line]))
                active = all(sum(counts[c]) and 1000 * counts[c][1] >= crit * sum(counts[c]) for c in (a, b))
                if active:
                    inferred[i].add(delta)
                elif delta:
                    inferred[i].add(-1)
        if all(len(values) == 1 and min(values) > 0 for values in inferred):
            thermal.append((crit, *(next(iter(values)) for values in inferred), [list(pair1), list(pair2)]))
    if len(thermal) != 1:
        raise ValueError("Historical line lots do not identify a unique model")
    crit, pwr, net, pairs = thermal[0]
    rules = {"thresholds": lower, "surge": [next(iter(s)) for s in surge_samples],
             "contraction": next(iter(contraction)), "slip": next(iter(slip_samples)),
             "spot_percent": spot_percent, "spot_days": spot_days, "crit": crit, "pwr": pwr, "net": net,
             "tight": tight, "pairs": pairs}
    for window, base, volumes, actual in transitions:
        if market(base, window, volumes, rules) != [
            (cents(q["unit_price_cny"]), q["window_cap"], q["lead_time_days"]) for q in actual
        ]:
            raise ValueError("Fitted market fails to reproduce the archive")
    for counts, bom, curves, actual in lots:
        expected = yields(counts, bom, curves, rules)
        if any(abs(a["yield"] - e) > 1e-10 for a, e in zip(actual, expected, strict=True)):
            raise ValueError("Fitted thermal model fails to reproduce the archive")
    return rules


def quote_book(quotes, finance, rules):
    markets = [market(quotes, w, [0] * 4, rules) for w in range(1, 5)]
    caps = []
    costs = []
    candidates = []
    for q, _ in enumerate(quotes):
        levels = [m[q] for m in markets]
        capacity = tuple(cap for _, cap, _ in levels)
        late = [i for i, (_, _, lead) in enumerate(levels) if lead > finance["deadline_days"]]
        variants = []
        table = [0] + [inf] * sum(capacity)
        for enabled in product((False, True), repeat=len(late)):
            blocked = {w for w, yes in zip(late, enabled, strict=True) if not yes}
            ranked = sorted((price + (finance["freight_unit_cents"] if w in late else 0), w)
                            for w, (price, _, _) in enumerate(levels) if w not in blocked)
            fixed = sum(enabled) * finance["charter_cents"]
            variants.append((fixed, ranked))
            quantity, value = 0, fixed
            for price, w in ranked:
                for _ in range(capacity[w]):
                    quantity += 1
                    value += price
                    table[quantity] = min(table[quantity], value)
        caps.append(capacity)
        costs.append(table)
        candidates.append(variants)
    return caps, costs, candidates


def optimal_counts(targets, bom, curves, scrap, rules, price_tables, suppliers, tiers):
    """Minimize relaxed purchasing and scrap cost over all full-kitting mixes."""
    component_lines = [tuple(line for line, row in enumerate(bom) if row[c]) for c in range(6)]
    primary_yields = [knots[0] / 1000 for knots in curves]
    baseline = yields([[1, 0]] * 6, bom, curves)
    worst = yields([[1, 0]] + [[0, 1]] * 5, bom, curves, rules)
    demand = [target - 1e-9 for target in targets]
    gross_ranges = [range(ceil(d / high), ceil(d / low) + 1)
                    for d, high, low in zip(demand, baseline, worst, strict=True)]
    thresholds = [tier["primary_units"] for tier in tiers]
    rebates = [tier["rebate_cents"] for tier in tiers]
    rebate_max = sum(rebates)
    thermal = {}
    for (a, b), lines, delta in zip(rules["pairs"], MODULE_LINES, (rules["pwr"], rules["net"]), strict=True):
        factor = 1 - delta / 1000
        factors = tuple(factor if line in lines else 1 for line in range(3))
        thermal[a], thermal[b] = (b, factors), (a, factors)

    candidates = []
    for gross in sorted(product(*gross_ranges), key=sum):
        required_yields = [d / g if g else 0 for d, g in zip(demand, gross, strict=True)]
        scrap_cost = sum((g - d) * fee for g, d, fee in zip(gross, targets, scrap, strict=True))
        options = []
        for c, (primary, alternate) in enumerate(price_tables):
            lines = component_lines[c]
            required = sum(gross[line] * bom[line][c] for line in lines)
            min_ratio = max((required_yields[line] / baseline[line] for line in lines), default=0)
            # Excess alternates decrease yield. Excess primaries can only help
            # by reaching the rebate tier once every required unit is primary.
            upper = min(len(primary) - 1, max(required, thresholds[suppliers[c]]))
            mixes = []
            for p in range(max(0, required - len(alternate) + 1), upper + 1):
                a = max(0, required - p)
                cost = primary[p] + alternate[a]
                if p > required and cost >= primary[required] + rebates[suppliers[c]]:
                    break
                ratio = curve(curves[c], p, a) / primary_yields[c]
                if ratio >= min_ratio and cost < inf:
                    above = p + a > 0 and 1000 * a >= rules["crit"] * (p + a)
                    mixes.append((cost, p, a, ratio, above))
            options.append(sorted(mixes))
        if not all(options):
            continue

        order = sorted(range(6), key=lambda c: len(options[c]))
        # Suffix DP uses primary units capped at the rebate threshold. The
        # minimum per supplier is a lower bound before applying joint yields.
        tail = [None] * 7
        tail[6] = [[0] * threshold + [-rebate] for threshold, rebate in zip(thresholds, rebates, strict=True)]
        cheapest = [0] * 7
        for i in range(5, -1, -1):
            c = order[i]
            s = suppliers[c]
            threshold = thresholds[s]
            later = tail[i + 1][s]
            mixes = [(cost, p) for cost, p, _, _, _ in options[c]]
            padded = later + [later[-1]] * max(p for _, p in mixes)
            tail[i] = tail[i + 1][:]
            tail[i][s] = [min(cost + padded[units + p] for cost, p in mixes)
                          for units in range(threshold + 1)]
            cheapest[i] = cheapest[i + 1] + mixes[0][0]
        bound = scrap_cost + sum(row[0] for row in tail[0])
        candidates.append((bound, required_yields, scrap_cost, options, order, tail, cheapest))

    # Search the lowest relaxed costs first to get a tight incumbent early.
    best_cost, best_counts = inf, None
    for bound, required_yields, scrap_cost, options, order, tail, cheapest in sorted(candidates, key=lambda row: row[0]):
        if bound >= best_cost:
            break
        line_options = [[(cost, p, a, above, *(ratio if row[c] else 1 for row in bom))
                         for cost, p, a, ratio, above in mixes] for c, mixes in enumerate(options)]
        selected = [None] * 6
        active = [False] * 6
        need0, need1, need2 = required_yields

        def search(i, spent, units, line_yields):
            nonlocal best_cost, best_counts
            if i == 6:
                best_cost = spent + sum(row[u] for row, u in zip(tail[i], units, strict=True))
                best_counts = selected[:]
                return

            c = order[i]
            s = suppliers[c]
            threshold = thresholds[s]
            peer, (factor0, factor1, factor2) = thermal.get(c, (c, (1, 1, 1)))
            peer_active = active[peer]
            later = tail[i + 1][s]
            other_cost = sum(row[units[k]] for k, row in enumerate(tail[i + 1]) if k != s)
            current_units = units[s]
            y0, y1, y2 = line_yields
            for cost, p, a, above, ratio0, ratio1, ratio2 in line_options[c]:
                next_spent = spent + cost
                if next_spent + cheapest[i + 1] - rebate_max >= best_cost:
                    break
                next_units = current_units + p
                if next_units > threshold:
                    next_units = threshold
                if next_spent + later[next_units] + other_cost >= best_cost:
                    continue
                next0, next1, next2 = y0 * ratio0, y1 * ratio1, y2 * ratio2
                if above and peer_active:
                    next0 *= factor0
                    next1 *= factor1
                    next2 *= factor2
                if next0 < need0 or next1 < need1 or next2 < need2:
                    continue
                selected[c] = [p, a]
                active[c] = above
                units[s] = next_units
                search(i + 1, next_spent, units, (next0, next1, next2))
                active[c] = False
            units[s] = current_units

        search(0, scrap_cost, [0] * len(tiers), baseline)
    if best_counts is None:
        raise ValueError("No full-kitting mix is feasible")
    return best_cost, best_counts


def exact_plan(quotes, targets, bom, curves, finance, rules, mix="free", greedy=False):
    """Solve a separable lower bound, then certify it with a feasible market schedule.

    Surge only worsens prices, caps and lead times. Dropping it relaxes each quote
    into an independent four-window cost table. A schedule attaining the bound
    proves optimality in the original market.
    """
    quotes = [q for q in quotes if q["lifecycle_status"] == "ACTIVE" and q["iqc_status"] == "PASS"
              and q["status"] == "ACTIVE" and q["quote_id"] != "Q-C0-ALT"]
    ids = {q["quote_id"]: i for i, q in enumerate(quotes)}
    caps, costs, variants = quote_book(quotes, finance, rules)
    tiers = [finance["rebates"].get(s, {"primary_units": 0, "rebate_cents": 0}) for s in SUPPLIERS]
    rebate_max = sum(t["rebate_cents"] for t in tiers)
    suppliers = []
    price_tables = []
    for c in range(6):
        primary_id = ids[f"Q-C{c}-PRI"]
        suppliers.append(SUPPLIERS.index(quotes[primary_id]["supplier_id"]))
        primary = costs[primary_id] if mix != "alternate" or c == 0 else [0]
        alternate = costs[ids[f"Q-C{c}-ALT"]] if c and mix != "primary" else [0]
        price_tables.append((primary, alternate))
    best_cost, best_counts = optimal_counts(targets, bom, curves, finance["scrap_cents"], rules,
                                           price_tables, suppliers, tiers)
    if min(a + b for a, b in zip(finance["stop_cents"], finance["short_cents"], strict=True)) - rebate_max <= best_cost:
        raise ValueError("The full-kitting bound cannot certify plans with shortfalls")

    quantities = {ids[f"Q-C{c}-{role}"]: qty for c, counts in enumerate(best_counts)
                  for role, qty in zip(("PRI", "ALT"), counts, strict=True) if qty}
    schedule = place_orders(quotes, quantities, caps, costs, variants, rules, greedy)
    return schedule, best_counts, best_cost


def place_orders(quotes, quantities, caps, costs, variants, rules, greedy):
    def allocations(q, quantity):
        result = set()
        for fixed, ranked in variants[q]:
            groups = {}
            for price, w in ranked:
                groups.setdefault(price, []).append(w)
            remaining = quantity
            for price, windows in groups.items():
                take = min(remaining, sum(caps[q][w] for w in windows))
                fixed += price * take
                groups[price] = (windows, take)
                remaining -= take
            if remaining or fixed != costs[q][quantity]:
                continue
            rows = [[0] * 4]
            for windows, take in groups.values():
                if not take:
                    continue
                splits = [split for split in product(*(range(min(caps[q][w], take) + 1) for w in windows))
                          if sum(split) == take]
                next_rows = []
                for row, split in product(rows, splits):
                    item = row[:]
                    for w, amount in zip(windows, split, strict=True):
                        item[w] = amount
                    next_rows.append(item)
                rows = next_rows
            result.update(map(tuple, rows))
        return sorted(result, reverse=True)

    windows = [{} for _ in range(4)]
    for supplier, name in enumerate(SUPPLIERS):
        choices = [(q, allocations(q, qty)) for q, qty in quantities.items() if quotes[q]["supplier_id"] == name]
        choices.sort(key=lambda entry: len(entry[1]))
        threshold = rules["thresholds"][supplier]

        def assign(i, volumes):
            if i == len(choices):
                # A final surge has no cost when the supplier has no orders in the following window.
                return [] if all(a <= threshold or not b for a, b in zip(volumes, volumes[1:])) else None
            q, rows = choices[i]
            if greedy:
                rows = rows[:1]
            for row in rows:
                combined = [a + b for a, b in zip(volumes, row, strict=True)]
                if not greedy and any(a > threshold and b for a, b in zip(combined, combined[1:])):
                    continue
                result = [] if greedy and i + 1 == len(choices) else assign(i + 1, combined)
                if result is not None:
                    return [(q, row), *result]
            return None

        allocation = assign(0, [0] * 4)
        if allocation is None:
            raise ValueError(f"The relaxed optimum has no certified schedule for {name}")
        for q, row in allocation:
            for w, qty in enumerate(row):
                if qty:
                    windows[w][quotes[q]["quote_id"]] = qty
    return windows
