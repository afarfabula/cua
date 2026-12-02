"""JSON adapter for the C99 market, pilot, and settlement engine."""

import json
import os
import subprocess
from pathlib import Path

from environment.seed.instance import SUPPLIERS


def run(command, **payload):
    installed = Path(__file__).resolve().parent / "engine" / "smt_bom_engine"
    configured = os.environ.get("SMT_ENGINE")
    path = Path(configured) if configured else installed
    if os.name == "nt" and not path.is_file():
        if path.suffix.lower() != ".exe":
            path = path.with_suffix(".exe")
        if not configured and not path.is_file():
            path = installed.parents[3] / ".local" / "smt_bom_engine.exe"
    result = subprocess.run([str(path.resolve()), command], input=json.dumps(payload),
                            encoding="utf-8", capture_output=True, check=True, timeout=5)
    return json.loads(result.stdout)


def market(base_quotes, next_window, orders, rules):
    """Apply the next window to opening quotes using only the previous lock."""
    volumes = dict.fromkeys(SUPPLIERS, 0)
    for order in orders:
        volumes[order["supplier_id"]] += order["qty"]
    return run("market", quotes=base_quotes, window=next_window, volumes=volumes, rules=rules)


def pilot(ratios, bom, curves, rules):
    """Return nominal and measured yields for percentage-point substitutions."""
    return run("pilot", ratios=ratios, bom=bom, curves=curves, rules=rules)


def settle(orders, targets, bom, curves, finance, rules, pilot_count=0):
    """Settle locked orders and the number of paid pilot runs."""
    return run("settle", orders=orders, targets=targets, bom=bom, curves=curves,
               finance=finance, rules=rules, pilot_count=pilot_count)
