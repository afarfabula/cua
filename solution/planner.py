"""Infer market and thermal rules, then optimize discrete four-window orders."""

from collections import deque
from heapq import heappop, heappush
from itertools import product
from math import ceil, inf, prod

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


def infer_thermal(pilot_response):
    """Read the active pair penalties from the all-half pilot."""
    pilot = pilot_response.get("pilot", pilot_response)
    ratios = pilot.get("ratios")
    if ratios is not None and any(ratios.get(component) != 50 for component in COMPONENTS[1:]):
        raise ValueError("Thermal inference requires all alternate ratios at 50%")
    factors = {row["module"]: row["measured_factor"] for row in pilot["module_diagnostics"]}
    result = {"crit": 500}
    for module, key in (("MOD-PWR", "pwr"), ("MOD-NET", "net")):
        factor = factors.get(module)
        if factor is None or not 0 <= factor <= 1:
            raise ValueError(f"Missing or invalid thermal factor for {module}")
        result[key] = 1000 - round(1000 * factor)
    return result


def curve(knots, primary, alternate):
    total = primary + alternate
    position = 2.0 * alternate / total if total else 0
    left = int(position > 1)
    return (knots[left] + (position - left) * (knots[left + 1] - knots[left])) / 1000


def yields(counts, bom, curves, rules=None):
    component = [curve(knots, *qty) for knots, qty in zip(curves, counts, strict=True)]
    result = [prod(value for value, units in zip(component, line, strict=True) if units) for line in bom]
    if rules is not None:
        crit = rules.get("crit", 500)
        above = [p + a > 0 and 1000 * a >= crit * (p + a) for p, a in counts]
        for (a, b), lines, key in zip(THERMAL_PAIRS, MODULE_LINES, ("pwr", "net"), strict=True):
            if above[a] and above[b]:
                for line in lines:
                    result[line] *= (1000 - rules.get(key, 0)) / 1000
    return result


def material_counts(recipe, gross, columns):
    counts = []
    for ratio, column in zip(recipe, columns, strict=True):
        total = sum(g * units for g, units in zip(gross, column, strict=True))
        alternate = (ratio * total + 99) // 100
        counts.append((total - alternate, alternate))
    return tuple(counts)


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


def independent_costs(table):
    """Lower bound for a quote when all windows open without supplier surge."""
    costs = [0]
    for quiet, _ in table:
        cap, unit, fixed = quiet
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


def supplier_plan(amounts, tables, threshold):
    """Optimize one supplier by enumerating trigger windows and branching on charters."""
    total = sum(amounts)
    best_cost, best_orders = inf, ()
    patterns = sorted(product((False, True), repeat=3), key=sum)
    for pattern in patterns:
        lower = [threshold + 1 if surged else 0 for surged in pattern] + [0]
        upper = [total if surged else min(threshold, total) for surged in pattern] + [total]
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
               mix="free", greedy=False, even_split=False):
    """Return four quote-to-quantity maps, component counts, and modeled cents.

    The default solves the actual market. The greedy policy plans against
    unsurcharged windows. The even-split policy redistributes the chosen mix.
    """
    recipes = {"free": (0, 50, 100), "primary": (0,), "alternate": (100,)}
    if mix not in recipes:
        raise ValueError(f"Unknown substitution policy: {mix}")
    quotes = [q for q in quotes if not abnormal(q) and q.get("status", "ACTIVE") == "ACTIVE"
              and (q["component_id"], q["role"]) != ("C0", "ALTERNATE")]
    quote_positions = [(int(q["component_id"][1:]), int(q["role"] == "ALTERNATE")) for q in quotes]
    if len(set(quote_positions)) != len(quotes):
        raise ValueError("Expected one eligible quote per component and supply role")
    tables = quantity_tables(quotes, finance, rules)
    relaxed = [independent_costs(table) for table in tables]
    groups = [[i for i, q in enumerate(quotes) if q["supplier_id"] == supplier] for supplier in SUPPLIERS]
    columns = tuple(zip(*bom, strict=True))
    threshold = rules["T_win"]
    if greedy:
        threshold = sum(len(costs) for costs in relaxed)

    def scrap_cost(gross):
        return sum((g - d) * fee for g, d, fee in zip(gross, targets, finance["scrap_cents"], strict=True))

    def needed(line_yields):
        gross = []
        for target, factor in zip(targets, line_yields, strict=True):
            if not target:
                gross.append(0)
            else:
                gross.append(ceil((target - EPSILON) / factor) if factor else inf)
        return tuple(gross)

    def candidate(recipe, gross, minimum_scrap):
        counts = material_counts(recipe, gross, columns)
        amounts = tuple(counts[c][role] for c, role in quote_positions)
        if sum(amounts) != sum(p + a for p, a in counts):
            return None
        if any(qty >= len(costs) for qty, costs in zip(amounts, relaxed, strict=True)):
            return None
        return minimum_scrap + sum(costs[qty] for qty, costs in zip(amounts, relaxed, strict=True)), amounts

    # Round-up never improves a recipe's nominal yield on the descending
    # curves. Increasing gross never reduces either role's order quantity.
    # The heap uses both facts to bound gross quantities above the first
    # feasible rounded recipe, where a change in parity can improve yield.
    if any(a < b or b < c for a, b, c in curves):
        raise ValueError("Recipe bounds require nonincreasing yield knots")
    pending, seen = [], set()
    for ratios in product(recipes[mix], repeat=5):
        recipe = (0,) + ratios
        nominal = tuple((100 - percent, percent) for percent in recipe)
        gross = needed(yields(nominal, bom, curves, rules))
        if inf in gross:
            continue
        minimum_scrap = scrap_cost(gross)
        options = candidate(recipe, gross, minimum_scrap)
        if options is not None:
            bound, amounts = options
            heappush(pending, (bound, recipe, gross, minimum_scrap, amounts))
            seen.add((recipe, gross))

    cache = {}
    best_cost, best = inf, None
    while pending:
        bound, recipe, gross, minimum_scrap, amounts = heappop(pending)
        if bound >= best_cost:
            break
        counts = material_counts(recipe, gross, columns)
        actual = needed(yields(counts, bom, curves, rules))
        if all(quantity >= minimum for quantity, minimum in zip(gross, actual, strict=True)):
            schedule = [{} for _ in WINDOWS]
            spent = scrap_cost(actual)
            for group in groups:
                picks = tuple(i for i in group if amounts[i])
                if not picks:
                    continue
                requested = tuple(amounts[i] for i in picks)
                key = picks, requested
                if key not in cache:
                    cache[key] = supplier_plan(requested, [tables[i] for i in picks], threshold)
                cost, orders = cache[key]
                spent += cost
                if spent >= best_cost:
                    break
                for q, w, qty, _ in orders:
                    schedule[w][quotes[picks[q]]["quote_id"]] = qty
            if spent < best_cost:
                best_cost, best = spent, (schedule, counts, amounts)

        # Extra kits can only help by changing a rounded half ratio.
        adjustable = [line for line, row in enumerate(bom)
                      if any(units and ratio == 50 for units, ratio in zip(row, recipe, strict=True))]
        for line in adjustable:
            more = gross[:line] + (gross[line] + 1,) + gross[line + 1:]
            key = recipe, more
            if key in seen:
                continue
            seen.add(key)
            options = candidate(recipe, more, minimum_scrap)
            if options is not None and options[0] < best_cost:
                next_bound, next_amounts = options
                heappush(pending, (next_bound, recipe, more, minimum_scrap, next_amounts))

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
    return schedule, [list(count) for count in counts], best_cost + pilot_count * finance["pilot_fee_cents"]
