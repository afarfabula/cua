"""Native engine protocol shared by seeding, live portals, and verification."""

import json
import os
import subprocess

WINDOWS = ("W1", "W2", "W3", "W4")
PUBLIC_CLEARING_FIELDS = (
    "window", "cleared_grid_mwh", "grid_clearing_price", "cleared_green_mwh",
    "green_clearing_price", "total_cleared_mwh", "trade_cost_cny",
)


def encode(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False, separators=(",", ":"))


def engine(mode, **fields):
    binary = os.environ.get("SIM_ENGINE_BIN", "/opt/services/engine/sim_engine")
    result = subprocess.run(
        [binary], input=encode({"mode": mode, **fields}), capture_output=True,
        encoding="utf-8", check=True, timeout=10,
    )
    return json.loads(result.stdout)


def public_clearing(clearing, *, include_advisory=True):
    fields = (*PUBLIC_CLEARING_FIELDS, "advisory") if include_advisory else PUBLIC_CLEARING_FIELDS
    return {key: clearing[key] for key in fields}
