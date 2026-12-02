"""Generate policy plans, replay them in C99, and challenge the historical market."""

from collections import Counter
from math import ceil, inf
from time import perf_counter

from environment.seed.instance import BASE_BOM, CURVES, FINANCE, QUOTES, RULES, TARGETS, abnormal, effective
from environment.services.engine import market, pilot, settle
from solution.planner import exact_plan

MARKET_FIELDS = ("unit_price_cny", "window_cap", "lead_time_days")


def scale(cents, percent):
    return (cents * (100 + percent) + 50) // 100


def market_values(quote, w, surged, rules):
    """Predict cents, cap, and days from the opening quote and prior supplier volume."""
    price = scale(round(100 * quote["unit_price_cny"]), 3 * w)
    cap, days = quote["window_cap"], quote["lead_time_days"] + w
    if quote["component_id"] in rules["tight"]:
        price = scale(price, rules["spot_pct"][w])
        days += rules["spot_days"][w]
    if surged:
        price = scale(price, rules["surge_pct"])
        cap = cap * (100 - rules["contraction_pct"]) // 100
        days += rules["slip_days"]
    return price, cap, days


def variants():
    yield "true", RULES
    yield "no_surge", {**RULES, "T_win": inf}
    yield "no_spot", {**RULES, "tight": []}
    for field in ("T_win", "surge_pct", "contraction_pct", "slip_days"):
        for delta in (-1, 1):
            yield f"{field}{delta:+}", {**RULES, field: RULES[field] + delta}


def mismatch_counts(history, rules):
    counts = {}
    for week in history:
        mismatches = 0
        opening = {q["quote_id"]: q for q in week["opening_quotes"]}
        for transition in week["windows"]:
            volumes = Counter()
            for order in transition["orders"]:
                supplier = opening[order["quote_id"]]["supplier_id"]
                volumes[supplier] += order["qty"]
            observed = {q["quote_id"]: q for q in transition["next_quotes"]}
            mismatches += len(opening.keys() ^ observed.keys())
            for quote_id in opening.keys() & observed.keys():
                quote = opening[quote_id]
                surged = volumes[quote["supplier_id"]] > rules["T_win"]
                price, cap, days = market_values(quote, transition["window"], surged, rules)
                actual = tuple(observed[quote_id][field] for field in MARKET_FIELDS)
                mismatches += sum(a != b for a, b in zip(actual, (price / 100, cap, days), strict=True))
        counts[week["week"]] = mismatches
    return counts


def replay(quotes, plan, bom, curves, pilot_count, allow_clipping=False):
    current = quotes
    orders = []
    for w, requested in enumerate(plan, 1):
        batch = []
        for quote in current:
            qty = requested.get(quote["quote_id"], 0)
            if qty > quote["window_cap"] and not allow_clipping:
                raise AssertionError(f"W{w} {quote['quote_id']} exceeds the realized allocation")
            if qty and quote["window_cap"]:
                batch.append({**quote, "qty": min(qty, quote["window_cap"])})
        orders.extend(batch)
        if w < 4:
            current = market(quotes, w + 1, batch, RULES)
    return settle(orders, TARGETS, bom, curves, FINANCE, RULES, pilot_count=pilot_count)


def requirements(bom, gross):
    return [sum(qty * n for qty, n in zip(col, gross, strict=True)) for col in zip(*bom, strict=True)]


def net_kitting(quotes, oracle, counts, bom):
    """Keep the oracle mix while dropping the units added for yield loss."""
    targets = requirements(bom, TARGETS)
    net = {}
    for quote in quotes:
        component = int(quote["component_id"][1:])
        primary, alternate = counts[component]
        qty = targets[component]
        alt_qty = round(qty * alternate / (primary + alternate))
        net[quote["quote_id"]] = alt_qty if quote["role"] == "ALTERNATE" else qty - alt_qty

    plan = []
    for window in oracle:
        batch = {}
        for quote_id, ordered in window.items():
            qty = min(ordered, net[quote_id])
            if qty:
                batch[quote_id] = qty
                net[quote_id] -= qty
        plan.append(batch)
    if any(net.values()):
        raise AssertionError("Oracle schedule cannot supply the net material mix")
    return plan


def max_substitution(quotes, bom, curves):
    """Fill each window to its opening cap for the all-alternate recipe."""
    ratios = {f"C{i}": 100 for i in range(1, 6)}
    measured = pilot(ratios, bom, curves, RULES)["measured_line_yields"]
    gross = [ceil((d - 1e-9) / measured[f"SMT-{line}"]) for line, d in enumerate(TARGETS, 1)]
    remaining = requirements(bom, gross)
    plan = []
    for _ in range(4):
        batch = {}
        for quote in quotes:
            component = int(quote["component_id"][1:])
            if (quote["role"] == "ALTERNATE") != (component > 0):
                continue
            qty = min(remaining[component], quote["window_cap"])
            if qty:
                batch[quote["quote_id"]] = qty
                remaining[component] -= qty
        plan.append(batch)
    return plan


def semi_naive_baseline():
    """Replay a conservative C4 substitute mix with a packed first window."""
    bom, curves = effective(BASE_BOM, CURVES)
    orders, _, _ = exact_plan(QUOTES, TARGETS, bom, curves, FINANCE, RULES,
                              mix=(50, 50, 50, 12, 0), pilot_count=3)
    return replay(QUOTES, orders, bom, curves, 3)


def profiles():
    quotes = [q for q in QUOTES if not abnormal(q) and q["quote_id"] != "Q-C0-ALT"]
    bom, curves = effective(BASE_BOM, CURVES)
    base_bom, base_curves = effective(BASE_BOM, CURVES, {"bom_changes": [], "yield_changes": []})
    no_finance = {**FINANCE, "freight_unit_cents": 0, "charter_cents": 0, "scrap_cents": [0, 0, 0]}

    def plan(model_bom=bom, model_curves=curves, finance=FINANCE, rules=RULES, **policy):
        return exact_plan(quotes, TARGETS, model_bom, model_curves, finance, rules, **policy)[0]

    start = perf_counter()
    oracle, counts, modeled = exact_plan(quotes, TARGETS, bom, curves, FINANCE, RULES, pilot_count=1)
    timing = {"solve_seconds": perf_counter() - start}
    totals = sum((Counter(window) for window in oracle), Counter())
    even = [{q: qty // 4 + int(w < qty % 4) for q, qty in totals.items() if qty // 4 + int(w < qty % 4)}
            for w in range(4)]

    policies = {
        "oracle": (oracle, 1),
        "near_optimal": (plan(mix=(25, 50, 25, 50, 50)), 2),
        "qwen_r8_style": (plan(mix=(50, 50, 50, 22, 0)), 3),
        "no_pilot_blind": (plan(rules={**RULES, "pwr": 0, "net": 0}, pilot_count=0), 0),
        "over_pilot_suboptimal": (even, 3),
        "miss_surge_rule": (plan(greedy=True), 1),
        "miss_gross_kitting": (net_kitting(quotes, oracle, counts, bom), 1),
        "miss_8081_eco": (plan(base_bom, base_curves), 1),
        "miss_8083_finance": (plan(finance=no_finance), 1),
        "miss_both_notices": (plan(base_bom, base_curves, no_finance), 1),
        "zero_substitution": (plan(mix="primary"), 1),
        "all_max_substitution": (max_substitution(quotes, bom, curves), 1),
        "even_split_windows": (even, 1),
        "nop": ([{} for _ in range(4)], 0),
    }
    start = perf_counter()
    results = {
        name: replay(quotes, orders, bom, curves, pilots,
                     allow_clipping=name in {"all_max_substitution", "miss_surge_rule"})
        for name, (orders, pilots) in policies.items()
    }
    if results["oracle"]["total_cents"] != modeled:
        raise AssertionError("Oracle modeled cost differs from the C99 settlement")
    timing["engine_wall_seconds"] = perf_counter() - start
    return results, timing, {name: orders for name, (orders, _) in policies.items()}
