"""Typed adapter for the stripped engine's numeric wire protocol."""

import json
import os
import subprocess
from decimal import Decimal
from pathlib import Path

from environment.seed.instance import SUPPLIERS


def cents(value):
    return int(Decimal(str(value)) * 100)


def run(command, values):
    path = Path(os.environ.get("SMT_ENGINE", Path(__file__).parent / "engine" / "smt_bom_engine"))
    if os.name == "nt" and not path.exists() and path.suffix.lower() != ".exe":
        path = path.with_suffix(".exe")
    result = subprocess.run([str(path.resolve()), command], input=" ".join(map(str, values)),
                            text=True, capture_output=True, check=True, timeout=5)
    return json.loads(result.stdout)


def market(base_quotes, next_window, orders, rules):
    volumes = [0] * 4
    for order in orders:
        volumes[SUPPLIERS.index(order["supplier_id"])] += order["qty"]
    values = [next_window, len(base_quotes), rules["contraction"], rules["slip"],
              rules["spot_percent"][next_window - 1], rules["spot_days"][next_window - 1]]
    for s in range(4):
        values.extend((volumes[s], rules["thresholds"][s], rules["surge"][s]))
    for quote in base_quotes:
        values.extend((cents(quote["unit_price_cny"]), quote["window_cap"], quote["lead_time_days"],
                       SUPPLIERS.index(quote["supplier_id"]), int(quote["component_id"] not in ("C2", "C5")),
                       int(quote["component_id"] in ("C1", "C2", "C5"))))
    return [{**quote, "unit_price_cny": price / 100, "window_cap": cap, "lead_time_days": lead}
            for quote, (price, cap, lead) in zip(base_quotes, run("market", values), strict=True)]


def settle(orders, targets, bom, curves, finance, rules):
    values = [rules["crit"], rules["pwr"], rules["net"]]
    counts = [[0, 0] for _ in range(6)]
    for order in orders:
        counts[int(order["component_id"][1:])][order["role"] == "ALTERNATE"] += order["qty"]
    for quantities, knots in zip(counts, curves, strict=True):
        values.extend((*quantities, *knots))
    for line in range(3):
        values.extend((targets[line], finance["scrap_cents"][line], finance["stop_cents"][line],
                       finance["short_cents"][line], *bom[line]))
    values.extend((finance["deadline_days"], finance["charter_cents"], finance["freight_unit_cents"], len(orders)))
    for order in orders:
        values.extend((order["qty"], cents(order["unit_price_cny"]), order["lead_time_days"],
                       SUPPLIERS.index(order["supplier_id"]), int(order["role"] == "PRIMARY")))
    for supplier in SUPPLIERS:
        tier = finance["rebates"].get(supplier, {"primary_units": 1, "rebate_cents": 0})
        values.extend((tier["primary_units"], tier["rebate_cents"]))
    return run("settle", values)
