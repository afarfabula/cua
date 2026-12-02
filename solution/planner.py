"""Infer market and thermal rules, then optimize discrete four-window orders."""

from bisect import bisect_right
from collections import deque
from functools import lru_cache
from itertools import product
from math import ceil, inf, log, prod

SUPPLIERS = ("SUP-ALPHA", "SUP-BETA", "SUP-GAMMA", "SUP-DELTA")
MODULES = ("MOD-PWR", "MOD-CTL", "MOD-NET", "MOD-ISP")
COMPONENTS = tuple(f"C{i}" for i in range(6))
WINDOWS = range(4)
THERMAL_PAIRS = ((1, 5), (3, 4))
MODULE_LINES = ((0, 1), (1, 2))
EPSILON = 1e-9


def cents(value):
    return round(value * 100)


def scaled(value, percentage):
    return (value * (100 + percentage) + 50) // 100


def abnormal(quote):
    return quote["lifecycle_status"] != "ACTIVE" or quote["iqc_status"] != "PASS"


def market(base, window, volumes, rules):
    """Return (price in cents, capacity, lead time) in opening quote order."""
    result = []
    for quote in base:
        supplier = SUPPLIERS.index(quote["supplier_id"])
        price = scaled(cents(quote["unit_price_cny"]), 3 * (window - 1))
        cap = quote["window_cap"]
        lead = quote["lead_time_days"] + window - 1
        if window >= 3 and quote["component_id"] in rules["tight"]:
            price = scaled(price, rules["spot_pct"][window - 1])
            lead += rules["spot_days"][window - 1]
        if window > 1 and volumes[supplier] > rules["T_win"]:
            price = scaled(price, rules["surge_pct"])
            cap = cap * (100 - rules["contraction_pct"]) // 100
            lead += rules["slip_days"]
        result.append((price, cap, lead))
    return result


def observed_volumes(orders):
    volumes = [0] * len(SUPPLIERS)
    for order in orders:
        volumes[SUPPLIERS.index(order["supplier_id"])] += order["qty"]
    return volumes


def quote_terms(quote):
    return cents(quote["unit_price_cny"]), quote["window_cap"], quote["lead_time_days"]


def percentage_range(base, observed):
    """Invert cents rounding to recover all integer percentages consistent with a price."""
    if not base:
        return range(1001) if observed == 0 else range(0)
    lower = (100 * observed - 50 + base - 1) // base - 100
    upper = (100 * observed + 49) // base - 100
    return range(max(0, lower), min(1000, upper) + 1)


def unique(values, name):
    if len(values) != 1:
        raise ValueError(f"Market history does not identify {name}")
    return next(iter(values))


def fit_market(history):
    """Fit unified market rules and verify every observed transition field."""
    if isinstance(history, dict):
        history = history["weeks"]
    transitions, samples = [], []
    below, above = [], []
    contraction = set(range(1, 101))
    spot = {}
    for week in history:
        base = week["opening_quotes"]
        for snapshot in week["windows"]:
            if snapshot["next_quotes"] is None:
                continue
            window = snapshot["window"] + 1
            volumes = observed_volumes(snapshot["orders"])
            actual = {q["quote_id"]: quote_terms(q) for q in snapshot["next_quotes"]}
            transitions.append((base, window, volumes, actual))
            for quote in base:
                old_price, old_cap, old_lead = quote_terms(quote)
                price, cap, lead = actual[quote["quote_id"]]
                volume = volumes[SUPPLIERS.index(quote["supplier_id"])]
                drifted = scaled(old_price, 3 * (window - 1))
                days = lead - old_lead - (window - 1)
                component = quote["component_id"]
                if cap != old_cap:
                    above.append(volume)
                    contraction.intersection_update(p for p in contraction
                                                    if old_cap * (100 - p) // 100 == cap)
                    samples.append((window, component, drifted, price, days))
                elif old_cap:
                    below.append(volume)
                    spot.setdefault((window, component), []).append((drifted, price, days))

    if not below or not above or max(below) + 1 != min(above):
        raise ValueError("Market history does not identify a unique surge threshold")
    tight = sorted({component for (window, component), rows in spot.items() if window >= 3
                    and any(base != price or days for base, price, days in rows)})
    spot_pct, spot_days = [0] * 4, [0] * 4
    for window in (3, 4):
        pct = set(range(1001))
        days = set()
        for component in tight:
            for base, price, lead_delta in spot.get((window, component), ()):
                pct.intersection_update(percentage_range(base, price))
                days.add(lead_delta)
        if tight:
            spot_pct[window - 1] = unique(pct, f"W{window} spot percentage")
            spot_days[window - 1] = unique(days, f"W{window} spot lead time")
    surge = set(range(1001))
    slip = set()
    for window, component, baseline, price, days in samples:
        if component in tight:
            baseline = scaled(baseline, spot_pct[window - 1])
            days -= spot_days[window - 1]
        surge.intersection_update(percentage_range(baseline, price))
        slip.add(days)
    rules = {"T_win": max(below), "surge_pct": unique(surge, "surge percentage"),
             "contraction_pct": unique(contraction, "capacity contraction"),
             "slip_days": unique(slip, "surge lead time"), "tight": tight,
             "spot_pct": spot_pct, "spot_days": spot_days}
    for base, window, volumes, actual in transitions:
        predicted = dict(zip((q["quote_id"] for q in base), market(base, window, volumes, rules), strict=True))
        if predicted != actual:
            raise ValueError(f"Fitted market fails to reproduce a W{window} observation")
    return rules


# Preserve the reference planner's historical entry point.
fit = fit_market


def infer_thermal(pilot_response, bom, curves):
    """Infer derating magnitudes. A single 50% reading cannot identify the threshold."""
    pilot = pilot_response.get("pilot", pilot_response)
    ratios = pilot["ratios"]
    if any(ratios.get(component) != 50 for component in COMPONENTS[1:]):
        raise ValueError("Thermal inference requires all alternate ratios at 50%")
    percentages = [ratios.get(component, 0) for component in COMPONENTS]
    nominal = yields([(100 - ratio, ratio) for ratio in percentages], bom, curves)
    measured = pilot["measured_line_yields"]
    factors = [measured[f"SMT-{line}"] / value for line, value in enumerate(nominal, 1)]
    pwr, both, net = factors
    if any(not -EPSILON <= value <= 1 + EPSILON for value in factors) or abs(pwr * net - both) > EPSILON:
        raise ValueError("Measured pilot yields do not match the line-module layout")
    return {"pwr": 1000 - round(1000 * pwr), "net": 1000 - round(1000 * net)}


def thermal_active(total, alternate, crit):
    # With an unknown positive threshold, budget the derate for every dual-alt pair.
    return alternate > 0 if crit is None else total > 0 and 1000 * alternate >= crit * total


def curve(knots, primary, alternate):
    total = primary + alternate
    position = 2.0 * alternate / total if total else 0
    left = int(position > 1)
    return (knots[left] + (position - left) * (knots[left + 1] - knots[left])) / 1000


def yields(counts, bom, curves, rules=None):
    component = [curve(knots, *qty) for knots, qty in zip(curves, counts, strict=True)]
    result = [prod(value for value, units in zip(component, line, strict=True) if units) for line in bom]
    if rules is not None:
        crit = rules.get("crit")
        above = [thermal_active(p + a, a, crit) for p, a in counts]
        for (a, b), lines, key in zip(THERMAL_PAIRS, MODULE_LINES, ("pwr", "net"), strict=True):
            if above[a] and above[b]:
                for line in lines:
                    result[line] *= (1000 - rules.get(key, 0)) / 1000
    return result


def quantity_tables(quotes, finance, rules):
    """Precompute legal cap, marginal cost, and per-order freight charge."""
    quiet = [market(quotes, w + 1, [0] * 4, rules) for w in WINDOWS]
    surged = [market(quotes, w + 1, [rules["T_win"] + 1] * 4, rules) for w in WINDOWS]
    tables = []
    for q in range(len(quotes)):
        levels = []
        for w in WINDOWS:
            modes = []
            for prices in (quiet, surged):
                price, cap, lead = prices[w][q]
                late = lead > finance["cut_in_deadline_days"]
                modes.append((cap, price + late * finance["freight_unit_cents"],
                              late * finance["charter_cents"]))
            levels.append(tuple(modes))
        tables.append(tuple(levels))
    return tables


def independent_costs(lanes):
    """Minimum cost to buy each quantity without aggregate window limits."""
    costs = [0]
    for cap, unit, fixed in lanes:
        updated = costs + [inf] * cap
        for qty in range(1, cap + 1):
            value = unit * qty + fixed
            for earlier, cost in enumerate(costs, qty):
                updated[earlier] = min(updated[earlier], cost + value)
        costs = updated
    return costs


def min_cost_flow(amounts, lanes, lower, upper, blocked):
    """Solve the linear allocation for one supplier and a fixed surge pattern."""
    n = len(amounts)
    source, sink = n + 4, n + 5
    graph = [[] for _ in range(sink + 1)]

    def connect(a, b, cap, cost):
        edge = [b, cap, cost, len(graph[b])]
        graph[b].append([a, 0, -cost, len(graph[a])])
        graph[a].append(edge)
        return edge

    required = sum(amounts)
    # A reward larger than the entire possible purchase cost enforces each
    # window minimum. Remove it once every required slot has been filled.
    reward = 1 + required * max(unit for row in lanes for _, unit, _ in row)
    references = []
    for q, total in enumerate(amounts):
        connect(source, q, total, 0)
        for w, (cap, unit, fixed) in enumerate(lanes[q]):
            capacity = min(cap, total, upper[w])
            if capacity and (q, w) not in blocked:
                edge = connect(q, n + w, capacity, unit)
                references.append((q, w, capacity, fixed, edge))
    minimum_edges = []
    for w in WINDOWS:
        if lower[w]:
            minimum_edges.append(connect(n + w, sink, lower[w], -reward))
        if upper[w] > lower[w]:
            connect(n + w, sink, upper[w] - lower[w], 0)

    cost = 0
    while required:
        distance, parent = [inf] * len(graph), [None] * len(graph)
        distance[source] = 0
        queue = deque([source])
        queued = [False] * len(graph)
        queued[source] = True
        while queue:
            a = queue.popleft()
            queued[a] = False
            for edge in graph[a]:
                b, cap, price, _ = edge
                value = distance[a] + price
                if cap and value < distance[b]:
                    distance[b], parent[b] = value, edge
                    if not queued[b]:
                        queue.append(b)
                        queued[b] = True
        if parent[sink] is None:
            return inf, ()
        path, amount = [], required
        node = sink
        while node != source:
            edge = parent[node]
            reverse = graph[node][edge[3]]
            path.append((edge, reverse))
            amount = min(amount, edge[1])
            node = reverse[0]
        for edge, reverse in path:
            edge[1] -= amount
            reverse[1] += amount
        cost += amount * distance[sink]
        required -= amount

    if any(edge[1] for edge in minimum_edges):
        return inf, ()
    used = [(q, w, cap - edge[1], fixed) for q, w, cap, fixed, edge in references if cap > edge[1]]
    return cost + reward * sum(lower), used


def supplier_plan(amounts, tables, threshold, allow_surge=True):
    """Optimize one supplier by enumerating trigger windows and branching on charters."""
    total = sum(amounts)
    best_cost, best_orders = inf, ()
    patterns = sorted(product((False, True), repeat=3), key=sum) if allow_surge else [(False,) * 3]
    for pattern in patterns:
        lower = [threshold + 1 if surged else 0 for surged in pattern] + [0]
        upper = [total if surged else min(threshold, total) for surged in pattern]
        upper.append(total if allow_surge else min(threshold, total))
        if sum(lower) > total:
            continue
        states = (False,) + pattern
        lanes = [tuple(table[w][states[w]] for w in WINDOWS) for table in tables]
        if any(sum(min(cap, upper[w]) for w, (cap, _, _) in enumerate(row)) < qty
               for qty, row in zip(amounts, lanes, strict=True)):
            continue
        if any(sum(min(row[w][0], qty) for qty, row in zip(amounts, lanes, strict=True)) < minimum
               for w, minimum in enumerate(lower)):
            continue

        def search(blocked, paid, fees):
            nonlocal best_cost, best_orders
            purchase, orders = min_cost_flow(amounts, lanes, lower, upper, blocked)
            if purchase + fees >= best_cost:
                return
            actual = purchase + sum(fixed for _, _, _, fixed in orders)
            if actual < best_cost:
                best_cost, best_orders = actual, orders
            for q, w, _, fixed in orders:
                lane = (q, w)
                if fixed and lane not in paid:
                    search(blocked | {lane}, paid, fees)
                    if purchase + fees + fixed < best_cost:
                        search(blocked, paid | {lane}, fees + fixed)
                    break

        search(set(), set(), 0)
    return best_cost, best_orders


def exact_plan(quotes, targets, bom, curves, finance, rules, pilot_count=1,
               mix="free", greedy=False, even_split=False, *, allow_surge=True):
    """Return four quote-to-quantity maps, component counts, and modeled cents.

    Free mixes allow every integer count. Five fixed percentages select a
    rounded recipe for calibration. Greedy uses unsurcharged windows and
    even_split redistributes the chosen mix. A quiet schedule can be requested
    with allow_surge=False. An unknown thermal threshold uses the conservative
    dual-alternate model.
    """
    if mix == "primary":
        ratios = (0,) * len(COMPONENTS)
    elif mix == "alternate":
        ratios = (0,) + (100,) * (len(COMPONENTS) - 1)
    elif mix == "free":
        ratios = (0,) + (None,) * (len(COMPONENTS) - 1)
    else:
        if isinstance(mix, str):
            raise ValueError(f"Unknown substitution policy: {mix}")
        ratios = (0,) + tuple(mix)
        if len(ratios) != len(COMPONENTS) or any(not 0 <= ratio <= 100 for ratio in ratios):
            raise ValueError("Expected five substitution percentages")

    quotes = [q for q in quotes if not abnormal(q) and q.get("status", "ACTIVE") == "ACTIVE"
              and (q["component_id"], q["role"]) != ("C0", "ALTERNATE")]
    positions = {(int(q["component_id"][1:]), int(q["role"] == "ALTERNATE")): i
                 for i, q in enumerate(quotes)}
    if len(positions) != len(quotes):
        raise ValueError("Expected one eligible quote per component and supply role")
    tables = quantity_tables(quotes, finance, rules)
    relaxed = [independent_costs([quiet for quiet, _ in table]) for table in tables]
    by_component = [(relaxed[positions[c, 0]] if (c, 0) in positions else [0],
                     relaxed[positions[c, 1]] if (c, 1) in positions else [0])
                    for c in range(len(COMPONENTS))]
    groups = [[i for i, q in enumerate(quotes) if q["supplier_id"] == supplier] for supplier in SUPPLIERS]
    columns = tuple(zip(*bom, strict=True))
    threshold = sum(map(len, relaxed)) if greedy and allow_surge else rules["T_win"]

    def scrap_cost(gross):
        return sum((g - d) * fee for g, d, fee in zip(gross, targets, finance["scrap_cents"], strict=True))

    def needed(line_yields):
        return tuple(ceil((target - EPSILON) / value) if target and value else inf if target else 0
                     for target, value in zip(targets, line_yields, strict=True))

    # Excess purchases can be trimmed to the settled gross requirements by
    # dropping alternates first. This improves yields and can only relax market
    # terms. Repeating after any resulting drop in gross gives a solution whose
    # purchases and settled gross match exactly.
    if any(a < b or b < c for a, b, c in curves):
        raise ValueError("Integer bounds require nonincreasing yield knots")
    minimum = needed(yields([(1, 0)] * len(COMPONENTS), bom, curves))
    maximum = needed(yields([(1, 0)] + [(0, 1)] * (len(COMPONENTS) - 1), bom, curves, rules))
    crit = rules.get("crit")
    factors = [(1000 - rules.get(key, 0)) / 1000 for key in ("pwr", "net")]
    nominal = yields([(1, 0)] * len(COMPONENTS), bom, curves)

    @lru_cache(None)
    def component_options(c, total):
        ratio = ratios[c]
        primary, alternate = by_component[c]
        low, high = max(0, total - len(primary) + 1), min(total, len(alternate) - 1)
        choices = range(low, high + 1) if ratio is None else (round(total * ratio / 100),)
        rows = []
        for a in choices:
            if low <= a <= high:
                value = curve(curves[c], total - a, a) * 1000 / curves[c][0]
                rows.append((primary[total - a] + alternate[a], a, value, thermal_active(total, a, crit)))
        return sorted(rows)

    @lru_cache(None)
    def pair_options(first, second, first_total, second_total, factor):
        choices = []
        for p, a, ya, above_a in component_options(first, first_total):
            for q, b, yb, above_b in component_options(second, second_total):
                derate = factor if above_a and above_b else 1
                choices.append((p + q, ya * yb * derate, yb, a, b))
        return sorted(choices)

    # For a line, the sum of logarithmic yield losses is bounded. Pricing
    # those losses gives an independent material lower bound for each gross.
    # Several multipliers help near both steep and shallow parts of the curves.
    weights = (150_000, 400_000, 750_000)
    penalties = tuple(product(range(len(bom)), weights))

    @lru_cache(None)
    def priced_options(c, total):
        return {weight: min(price - weight * log(value) for price, _, value, _ in component_options(c, total))
                for weight in weights}

    gross_options = []
    for gross in product(*(range(low, high + 1) for low, high in zip(minimum, maximum, strict=True))):
        totals = [sum(g * units for g, units in zip(gross, column, strict=True)) for column in columns]
        options = [component_options(c, total) for c, total in enumerate(totals)]
        if not all(options):
            continue
        limits = tuple((d - EPSILON) / (g * y) - EPSILON if g else 0
                       for d, g, y in zip(targets, gross, nominal, strict=True))
        overhead = scrap_cost(gross)
        direct = [rows[0][0] for rows in options]
        bound = overhead + sum(direct)
        priced = [priced_options(c, total) for c, total in enumerate(totals)]
        log_limits = [log(limit) if limit > 0 else -inf for limit in limits]
        for line, weight in penalties:
            line_bound = overhead + weight * log_limits[line] + sum(
                adjusted[weight] if used else price
                for used, price, adjusted in zip(bom[line], direct, priced, strict=True))
            bound = max(bound, line_bound)
        gross_options.append((bound, gross, totals, overhead, overhead + direct[0], limits))

    cache = {}
    best_cost, best = inf, None

    def allocate(counts, spent):
        nonlocal best_cost, best
        amounts = tuple(counts[c][role] for c, role in positions)
        schedule = [{} for _ in WINDOWS]
        for group in groups:
            picks = tuple(i for i in group if amounts[i])
            if not picks:
                continue
            requested = tuple(amounts[i] for i in picks)
            key = picks, requested
            if key not in cache:
                cache[key] = supplier_plan(requested, [tables[i] for i in picks], threshold, allow_surge)
            cost, orders = cache[key]
            spent += cost
            if spent >= best_cost:
                return
            for q, w, qty, _ in orders:
                schedule[w][quotes[picks[q]]["quote_id"]] = qty
        best_cost, best = spent, (schedule, counts, amounts)

    def candidates(floor, ceiling):
        # Relative to primary-only yield, SMT-1 uses PWR and C2.
        # SMT-2 adds NET, and SMT-3 uses NET and C5.
        for bound, gross, totals, overhead, base_cost, (l1, l2, l3) in gross_options:
            if bound >= ceiling:
                break
            net_min, shared_min = max(l2, l3), max(l1, l2)
            net = [row for row in pair_options(3, 4, totals[3], totals[4], factors[1]) if row[1] >= net_min]
            pwr = [row for row in pair_options(1, 5, totals[1], totals[5], factors[0])
                   if row[1] >= shared_min and row[2] >= l3]
            capacitors = [row for row in component_options(2, totals[2]) if row[2] >= shared_min]
            if not net or not pwr or not capacitors or base_cost + net[0][0] + pwr[0][0] + capacitors[0][0] >= ceiling:
                continue
            # For each minimum NET yield, index the cheapest pair that attains it.
            # This gives a coupled cost bound before enumerating NET integer counts.
            net_losses, net_prices = [], []
            minimum_cost = inf
            for price, value, _, _, _ in sorted(net, key=lambda row: -row[1]):
                if price < minimum_cost:
                    net_losses.append(-value)
                    net_prices.append(price)
                    minimum_cost = price

            best_net = -net_losses[0]
            best_c2 = max(row[2] for row in capacitors)
            min_c2_cost = capacitors[0][0]
            min_net_cost = net[0][0]
            for pwr_cost, pwr_yield, c5_yield, c1, c5 in pwr:
                pwr_spent = base_cost + pwr_cost
                if pwr_spent + min_c2_cost + min_net_cost >= ceiling:
                    break
                c2_minimum = max(l1, l2 / best_net) / pwr_yield
                if best_c2 < c2_minimum:
                    continue
                net_minimum = l3 / c5_yield
                index = bisect_right(net_losses, -max(net_minimum, l2 / (pwr_yield * best_c2))) - 1
                if index < 0 or pwr_spent + min_c2_cost + net_prices[index] >= ceiling:
                    continue
                for c2_cost, c2, c2_yield, _ in capacitors:
                    spent = pwr_spent + c2_cost
                    if spent + min_net_cost >= ceiling:
                        break
                    if c2_yield < c2_minimum:
                        continue
                    min_net = max(net_minimum, l2 / (pwr_yield * c2_yield))
                    index = bisect_right(net_losses, -min_net) - 1
                    if index < 0 or spent + net_prices[index] >= ceiling:
                        continue
                    for net_cost, net_yield, _, c3, c4 in net:
                        if spent + net_cost >= ceiling:
                            break
                        if net_yield < min_net:
                            continue
                        alternates = (0, c1, c2, c3, c4, c5)
                        lower_cost = spent + net_cost
                        if lower_cost >= floor:
                            quantities = [(total - alt, alt) for total, alt in zip(totals, alternates, strict=True)]
                            if needed(yields(quantities, bom, curves, rules)) == gross:
                                yield lower_cost, overhead, quantities

    # Route the cheapest relaxed candidates first. A narrow initial cost band
    # avoids solving expensive supplier subproblems before finding an incumbent.
    gross_options.sort()
    if gross_options:
        floor = gross_options[0][0]
        step = max(1, ceil(floor * 0.01))
        ceiling = floor + step
        maximum_cost = 1 + scrap_cost(maximum) + sum(
            max(cap * unit + fee for cap, unit, fee in lanes) for table in tables for lanes in table)
        while floor < min(best_cost, maximum_cost):
            for bound, overhead, quantities in sorted(candidates(floor - EPSILON, min(ceiling, best_cost))):
                if bound >= best_cost:
                    break
                allocate(quantities, overhead)
            floor, ceiling = ceiling, min(ceiling + step, maximum_cost)

    if best is None:
        raise ValueError("No full-kitting recipe has a feasible four-window schedule")
    shortages = (stop + short for target, stop, short in zip(
        targets, finance["stop_cents"], finance["short_cents"], strict=True) if target)
    if mix == "free" and best_cost >= min(shortages, default=inf):
        raise ValueError("Stoppage fees do not certify a full-kitting optimum")
    schedule, counts, amounts = best
    if even_split:
        schedule = [{} for _ in WINDOWS]
        volumes = [0] * len(SUPPLIERS)
        best_cost = scrap_cost(needed(yields(counts, bom, curves, rules)))
        for w in WINDOWS:
            terms = market(quotes, w + 1, volumes, rules)
            volumes = [0] * len(SUPPLIERS)
            for quote, total, (price, cap, lead) in zip(quotes, amounts, terms, strict=True):
                qty = total // 4 + int(w < total % 4)
                if qty > cap:
                    raise ValueError(f"Even split exceeds the W{w + 1} cap for {quote['quote_id']}")
                if qty:
                    schedule[w][quote["quote_id"]] = qty
                    volumes[SUPPLIERS.index(quote["supplier_id"])] += qty
                    best_cost += qty * price
                    if lead > finance["cut_in_deadline_days"]:
                        best_cost += finance["charter_cents"] + qty * finance["freight_unit_cents"]
            if not allow_surge and max(volumes) > threshold:
                raise ValueError(f"Even split exceeds the W{w + 1} supplier limit")
    return schedule, [list(count) for count in counts], best_cost + pilot_count * finance["pilot_fee_cents"]
