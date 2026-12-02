"""Reproducible archive construction. The service publishes only observed outcomes."""

from random import Random

from environment.seed.instance import BASE_BOM, CURVES, FINANCE, QUOTES, RULES, SUPPLIERS, abnormal, effective
from environment.services.engine import market, settle

OPENING_LOTS = [
    [[20, 5, 18], [30, 30, 6], [11, 4, 11], [16, 14]],
    [[20, 18, 5], [28, 7, 31], [5, 18, 3], [8, 22]],
    [[34, 4, 5], [40, 13, 13], [6, 6, 14], [12, 18]],
    [[16, 12, 15], [22, 22, 22], [8, 9, 9], [15, 15]],
    [[22, 4, 17], [36, 12, 18], [11, 12, 3], [9, 21]],
]
FOLLOW_ON_WEIGHTS = [
    [[5, 1, 4], [4, 4, 1], [5, 1, 5], [5, 2]],
    [[5, 5, 1], [5, 1, 5], [1, 8, 1], [2, 8]],
    [[8, 1, 1], [8, 1, 1], [3, 3, 6], [2, 5]],
    [[1, 2, 3], [2, 3, 1], [2, 1, 2], [3, 2]],
    [[2, 1, 3], [4, 1, 3], [2, 3, 1], [1, 4]],
]


def build_history():
    rng = Random(20261120)
    history = []
    for i in range(5):
        targets = [15 + i, 20 + i, 16 + i]
        bom, curves = effective(BASE_BOM, CURVES)
        base = []
        for j, quote in enumerate(QUOTES):
            if abnormal(quote) or quote["quote_id"] == "Q-C0-ALT":
                continue
            base.append({**quote, "unit_price_cny": round(quote["unit_price_cny"] * (1.11 + i * 0.052), 2),
                         "window_cap": quote["window_cap"] + 18 + i * 5 + j % 3})
        quotes, windows, accumulated = base, [], []
        for w in range(1, 5):
            orders = []
            for s, supplier in enumerate(SUPPLIERS):
                pool = [q for q in quotes if q["supplier_id"] == supplier]
                if w == 1:
                    quantities = OPENING_LOTS[i][s][:]
                    quantities[0] += (i + s) % 2
                else:
                    volume = (rng.randint(6, 16) if s < 2 else rng.randint(13, 23)) if w < 4 else rng.randint(4, 17)
                    quantities = [0] * len(pool)
                    for _ in range(volume):
                        available = [j for j, q in enumerate(pool) if quantities[j] < q["window_cap"]]
                        weights = [FOLLOW_ON_WEIGHTS[i][s][j] for j in available]
                        quantities[rng.choices(available, weights=weights)[0]] += 1
                if any(n > q["window_cap"] for q, n in zip(pool, quantities, strict=True)):
                    raise ValueError("Archive volume exceeds observed caps")
                orders.extend({**q, "qty": qty} for q, qty in zip(pool, quantities, strict=True) if qty)
            accumulated.extend(orders)
            next_quotes = market(base, w + 1, orders, RULES) if w < 4 else None
            windows.append({"window": w, "orders": orders, "next_quotes": next_quotes,
                            "lots": settle(accumulated, targets, bom, curves, FINANCE, RULES)["lines"]})
            quotes = next_quotes
        history.append({"week": f"WK-{5 - i}", "targets": targets, "bom": bom, "curves": curves,
                        "opening_quotes": base, "windows": windows})
    return history
