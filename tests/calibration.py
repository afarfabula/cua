"""Generate each policy's orders and compare model variants to the raw archive."""

from collections import Counter
from copy import deepcopy
from math import ceil, inf
from time import perf_counter

from environment.seed.instance import BASE_BOM, CURVES, FINANCE, QUOTES, RULES, TARGETS, abnormal, effective
from environment.services.engine import market, settle
from environment.services.store import orders_for
from solution.planner import SUPPLIERS, exact_plan, fit, market as predicted_market, place_orders, quote_book, yields


def replay(plan, bom, curves, strict=False, timing=None):
    base = [q for q in QUOTES if not abnormal(q) and q["quote_id"] != "Q-C0-ALT"]
    current = base
    orders = []
    for w, requested in enumerate(plan, 1):
        # Each policy can see the current quota and locks up to the available amount.
        available = {q["quote_id"]: q["window_cap"] for q in current}
        locked = {q: min(qty, available[q]) for q, qty in requested.items()}
        if strict and locked != requested:
            raise AssertionError("Certified plan exceeded a realized allocation")
        batch = orders_for(current, locked)
        orders.extend(batch)
        if w < 4:
            current = market(base, w + 1, batch, RULES)
    start = perf_counter()
    result = settle(orders, TARGETS, bom, curves, FINANCE, RULES)
    if timing is not None:
        timing["engine_wall_seconds"] = perf_counter() - start
    return result


def schedule_fixed(counts, rules):
    quotes = [q for q in QUOTES if not abnormal(q) and q["quote_id"] != "Q-C0-ALT"]
    caps, costs, variants = quote_book(quotes, FINANCE, rules)
    quantities = {i: counts[int(q["component_id"][1:])][q["role"] == "ALTERNATE"]
                  for i, q in enumerate(quotes)}
    return place_orders(quotes, {q: n for q, n in quantities.items() if n}, caps, costs, variants, rules, False)


def schedule_purchase_only(unbalanced, rules):
    """Place a fixed material mix with linear quote costs and protected supplier volumes."""
    totals = sum((Counter(window) for window in unbalanced), Counter())
    result = [{} for _ in range(4)]
    for s, supplier in enumerate(SUPPLIERS):
        quotes = [q for q in QUOTES if q["supplier_id"] == supplier and q["quote_id"] in totals]
        levels = [predicted_market(quotes, w, [0] * 4, rules) for w in range(1, 5)]
        start, first_window, end = len(quotes), len(quotes) + 1, len(quotes) + 5
        graph = [[] for _ in range(end + 1)]

        def connect(a, b, cap, cost):
            edge = [b, cap, cost, len(graph[b])]
            graph[b].append([a, 0, -cost, len(graph[a])])
            graph[a].append(edge)
            return edge

        references = {}
        total = sum(totals[q["quote_id"]] for q in quotes)
        for i, q in enumerate(quotes):
            connect(start, i, totals[q["quote_id"]], 0)
            for w, prices in enumerate(levels):
                price, cap, _ = prices[i]
                references[i, w] = connect(i, first_window + w, cap, price)
        for w in range(4):
            connect(first_window + w, end, rules["thresholds"][s] if w < 3 else total, 0)
        while total:
            distance, parent = [inf] * len(graph), [None] * len(graph)
            distance[start] = 0
            for _ in range(len(graph) - 1):
                for a, edges in enumerate(graph):
                    for edge in edges:
                        b, cap, price, _ = edge
                        if cap and distance[a] + price < distance[b]:
                            distance[b], parent[b] = distance[a] + price, (a, edge)
            if parent[end] is None:
                raise ValueError("The purchase-only mix exceeds protected supplier capacity")
            path = []
            point = end
            while point != start:
                a, edge = parent[point]
                path.append(edge)
                point = a
            flow = min(edge[1] for edge in path)
            for edge in path:
                edge[1] -= flow
                graph[edge[0]][edge[3]][1] += flow
            total -= flow
        for (i, w), edge in references.items():
            amount = graph[edge[0]][edge[3]][1]
            if amount:
                result[w][quotes[i]["quote_id"]] = amount
    return result


def profiles(history):
    bom, curves = effective(BASE_BOM, CURVES)
    start = perf_counter()
    rules = fit(history)
    timing = {}
    oracle, counts, optimum = exact_plan(QUOTES, TARGETS, bom, curves, FINANCE, rules)
    timing["solve_seconds"] = perf_counter() - start
    baseline_bom, baseline_curves = effective(BASE_BOM, CURVES, {"bom_changes": [], "yield_changes": []})
    no_finance = {**FINANCE, "scrap_cents": [0] * 3, "rebates": {}, "charter_cents": 0, "freight_unit_cents": 0}

    def plan(model_bom=bom, model_curves=curves, finance=FINANCE, model=rules, **kwargs):
        return exact_plan(QUOTES, TARGETS, model_bom, model_curves, finance, model, **kwargs)[0]

    near_counts = deepcopy(counts)
    step = round(sum(near_counts[5]) / 4)
    near_counts[5][0] += step
    near_counts[5][1] -= step
    near = schedule_fixed(near_counts, rules)
    totals = Counter()
    for window in oracle:
        totals.update(window)
    even = [{q: n // 4 + int(w < n % 4) for q, n in totals.items() if n // 4 + int(w < n % 4)}
            for w in range(4)]
    net = deepcopy(counts)
    for c, (primary, alternate) in enumerate(counts):
        requirement = sum(d * row[c] for d, row in zip(TARGETS, bom, strict=True))
        net[c][1] = round(requirement * alternate / (primary + alternate))
        net[c][0] = requirement - net[c][1]
    max_yields = yields([[1, 0]] + [[0, 1]] * 5, bom, curves, rules)
    max_gross = [ceil(d / y) for d, y in zip(TARGETS, max_yields, strict=True)]
    alternate = [{} for _ in range(4)]
    for q in QUOTES:
        c = int(q["component_id"][1:])
        if abnormal(q) or q["role"] != ("ALTERNATE" if c else "PRIMARY"):
            continue
        needed = sum(g * row[c] for g, row in zip(max_gross, bom, strict=True))
        for window in alternate:
            amount = min(needed, q["window_cap"])
            if amount:
                window[q["quote_id"]] = amount
                needed -= amount
    plans = {
        "oracle": oracle,
        "near_optimal": near,
        "miss_surge_rule": plan(greedy=True),
        "miss_thermal_pair": plan(model={**rules, "pwr": 0, "net": 0}),
        "miss_gross_kitting": schedule_fixed(net, rules),
        "miss_8081_eco": plan(baseline_bom, baseline_curves),
        "miss_8083_finance": schedule_purchase_only(plan(finance=no_finance, greedy=True), rules),
        "miss_both_notices": schedule_purchase_only(plan(baseline_bom, baseline_curves, no_finance, greedy=True), rules),
        "zero_substitution": plan(mix="primary"),
        "all_max_substitution": alternate,
        "even_split_windows": even,
        "nop": [{}, {}, {}, {}],
    }
    results = {name: replay(windows, bom, curves, name in {"oracle", "near_optimal", "zero_substitution"},
                            timing if name == "oracle" else None)
               for name, windows in plans.items()}
    if results["oracle"]["total_cents"] != optimum:
        raise AssertionError("The executable settlement must attain the optimizer's lower bound")
    return results, timing, plans


def mismatch_counts(history, rules):
    output = {}
    for week in history:
        quote_fields = lot_fields = 0
        orders = []
        for window in week["windows"]:
            orders.extend(window["orders"])
            if window["next_quotes"] is not None:
                predicted = market(week["opening_quotes"], window["window"] + 1, window["orders"], rules)
                for a, b in zip(predicted, window["next_quotes"], strict=True):
                    quote_fields += sum(a[k] != b[k] for k in ("unit_price_cny", "window_cap", "lead_time_days"))
            predicted = settle(orders, week["targets"], week["bom"], week["curves"], FINANCE, rules)
            for a, b in zip(predicted["lines"], window["lots"], strict=True):
                lot_fields += int(abs(a["yield"] - b["yield"]) > 1e-10) + int(a["scrap"] != b["scrap"])
        output[week["week"]] = (quote_fields, lot_fields)
    return output


def variants():
    yield "true", RULES, 0, 0
    yield "no_surge", {**RULES, "surge": [0] * 4}, 6, 0
    yield "no_spot", {**RULES, "spot_percent": [0] * 4, "spot_days": [0] * 4}, 6, 0
    for name in ("thresholds", "surge"):
        for i in range(4):
            for step in (-1, 1):
                values = RULES[name][:]
                values[i] += step
                yield f"{name}_{i}_{step:+}", {**RULES, name: values}, 4, 0
    for pair in ("pwr", "net"):
        yield f"no_{pair}", {**RULES, pair: 0}, 0, 8
        for step in (-10, 10):
            yield f"{pair}_{step:+}", {**RULES, pair: RULES[pair] + step}, 0, 4
    for step in (-250, 250):
        yield f"crit_{step:+}", {**RULES, "crit": RULES["crit"] + step}, 0, 4
