"""Reproducible WK-3 through WK-1 observations under the unified market rules."""

from environment.seed.instance import RULES, SUPPLIERS
from environment.services.engine import market

# Each week crosses the 42/43 boundary. Vary supplier shares and surge counts,
# and observe each supplier with and without surge at each next-window index.
VOLUMES = (
    ((42, 10, 10, 10), (43, 42, 15, 12), (42, 43, 44, 45)),  # WK-3
    ((43, 44, 42, 46), (12, 43, 46, 42), (44, 42, 43, 13)),  # WK-2
    ((12, 42, 43, 44), (46, 12, 42, 43), (43, 45, 12, 42)),  # WK-1
)

# Historical price and capacity start from their own observations.
# Each row is quote suffix, primary or alternate supplier, cents, and days.
OPENING = (
    ("C0-PRI", 0, 8117, 3),
    ("C1-PRI", 0, 4892, 3), ("C1-ALT", 2, 2049, 3),
    ("C2-PRI", 1, 1817, 2), ("C2-ALT", 3, 987, 2),
    ("C3-PRI", 0, 4701, 3), ("C3-ALT", 2, 1763, 3),
    ("C4-PRI", 1, 5408, 3), ("C4-ALT", 3, 1649, 3),
    ("C5-PRI", 1, 4247, 2), ("C5-ALT", 2, 1981, 2),
)


def build_history():
    history = []
    for i, week_volumes in enumerate(VOLUMES):
        opening = [
            {"quote_id": f"Q-{suffix}", "component_id": suffix[:2], "supplier_id": SUPPLIERS[supplier],
             "unit_price_cny": (price + 39 * i) / 100, "lead_time_days": lead, "window_cap": 50 + 3 * i + 2 * j}
            for j, (suffix, supplier, price, lead) in enumerate(OPENING)
        ]
        windows = []
        current = opening
        for w, volumes in enumerate(week_volumes, 1):
            orders = []
            for supplier, qty in zip(SUPPLIERS, volumes, strict=True):
                pool = [q for q in current if q["supplier_id"] == supplier]
                first = (i + w - 1) % len(pool)
                for quote in pool[first:] + pool[:first]:
                    ordered = min(qty, quote["window_cap"])
                    orders.append({"quote_id": quote["quote_id"], "supplier_id": supplier, "qty": ordered})
                    qty -= ordered
                    if not qty:
                        break
                if qty:
                    raise ValueError("Historical lock exceeds the observed quote capacity")
            current = market(opening, w + 1, orders, RULES)
            windows.append({"window": w, "orders": orders, "next_quotes": current})
        history.append({"week": f"WK-{3 - i}", "targets": [22 + i, 27 + i, 24 + i],
                        "opening_quotes": opening, "windows": windows})
    return history
