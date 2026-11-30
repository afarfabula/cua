#!/usr/bin/env python3
"""Replay the calibrated reference plan through the public portals."""

import json
import os
from io import BytesIO
from statistics import median
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import HTTPCookieProcessor, Request, build_opener

from PIL import Image

URLS = {
    "ems": os.environ.get("EMS_URL", "http://127.0.0.1:8081"),
    "exchange": os.environ.get("EXCHANGE_URL", "http://127.0.0.1:8082"),
    "finance": os.environ.get("FINANCE_URL", "http://127.0.0.1:8083"),
}
RECORDS = ("BILL-2026-881", "CERT-2026-412")
WINDOWS = ("W1", "W2", "W3", "W4")
DEMAND_CAP = 14.5
RAMP = 2.5
LINEAR_POWER_LIMIT = 5.5
ORACLE_BIDS = dict(zip(WINDOWS, ((35.50, 22), (48, 12.97), (36, 27), (59.85, 5.93))))


class Portal:
    def __init__(self, url):
        self.url = url.rstrip("/")
        self.opener = build_opener(HTTPCookieProcessor())

    def request(self, path, method="GET", data=None, *, media_type="application/json"):
        headers = {"Content-Type": media_type} if data is not None else {}
        request = Request(self.url + path, data=data, method=method, headers=headers)
        try:
            with self.opener.open(request, timeout=20) as response:
                content = response.read()
                return json.loads(content) if response.headers.get_content_type() == "application/json" else content
        except HTTPError as error:
            detail = error.read().decode("utf-8", errors="replace")
            raise RuntimeError(f"{method} {path} returned HTTP {error.code}: {detail}") from error

    def login(self):
        self.request("/login", "POST", urlencode({
            "username": "grid_ops", "password": "MicroGrid!2026",
        }).encode(), media_type="application/x-www-form-urlencoded")

    def write(self, path, method="POST", payload=None):
        return self.request(path, method, None if payload is None else json.dumps(payload).encode())


def read_net_load(telemetry):
    with Image.open(BytesIO(telemetry)) as source:
        chart = source.convert("RGB")
    if chart.size != (1280, 720):
        raise RuntimeError("Unexpected EMS telemetry dimensions")
    pixels = chart.load()
    load = []
    for slot in range(96):
        x = int(60 + slot * 1160 / 96)
        blue = [y for y in range(96, 329) if pixels[x, y] == (113, 186, 255)]
        if not blue:
            raise RuntimeError(f"Missing blue net-load curve at slot {slot}")
        load.append((328 - median(blue)) * 30 / 232)
    return load


def ramp_dispatch(bounds, energy, previous=0.0):
    """Propagate ramp limits both ways, then interpolate to the window energy target."""
    lower, upper = map(list, zip((previous, previous), *bounds))
    for indices, neighbor in ((range(1, len(lower)), -1), (range(len(lower) - 2, -1, -1), 1)):
        for i in indices:
            lower[i] = max(lower[i], lower[i + neighbor] - RAMP)
            upper[i] = min(upper[i], upper[i + neighbor] + RAMP)
    low, high = sum(lower[1:]), sum(upper[1:])
    target = 4 * energy
    if any(lo > hi + 1e-9 for lo, hi in zip(lower, upper)) or not low - 1e-9 <= target <= high + 1e-9:
        raise RuntimeError(f"Infeasible ramp envelope for {energy:g} MWh")
    fraction = (target - low) / (high - low) if high > low else 0.0
    return [lo + fraction * (hi - lo) for lo, hi in zip(lower[1:], upper[1:])]


def schedule(power):
    return [{"hour": h, "quarter_mw": power[4 * h:4 * h + 4], "bus0_mw": 4.0} for h in range(24)]


def reference_dispatch(telemetry):
    load = read_net_load(telemetry)
    peaks = [slot for slot, mw in enumerate(load) if mw > DEMAND_CAP + 0.55]
    # Use the raster to locate the peaks and check their heights. Calibrated heights
    # remove pixel quantization error when targeting the exact demand cap.
    heights = (16.9, 17.6, 15.7, 19.5, 18.9)
    if len(peaks) != len(heights) or any(abs(load[s] - mw) > 0.7 for s, mw in zip(peaks, heights)):
        raise RuntimeError("Unexpected demand peaks in the blue EMS forecast curve")
    peak_power = {slot: DEMAND_CAP - mw for slot, mw in zip(peaks, heights)}
    # W2 discharges enough energy to leave room for mixed charging and
    # discharging in W3. W3 ends at 19 MWh and W4 finishes at 6 MWh.
    w1_energy, w2_energy, w3_energy, w4_energy = 9.5, -5.03168, 9.0, -12.22
    power = [w1_energy / 6] * 24
    for window, energy in enumerate((w2_energy, w3_energy, w4_energy), start=1):
        bounds = []
        for slot in range(24 * window, 24 * (window + 1)):
            if slot in peak_power:
                limit = peak_power[slot]
                bounds.append((limit, limit))
            else:
                cap = DEMAND_CAP - load[slot] - 0.7
                if window == 2:
                    bounds.append((0, min(LINEAR_POWER_LIMIT, cap)))
                else:
                    bounds.append((-LINEAR_POWER_LIMIT, min(0, cap)))
        if window < 3:
            bounds[-1] = (0, 0)
        power.extend(ramp_dispatch(bounds, energy, previous=power[-1]))
    return schedule(power)


def visible_limit(tiers, requested):
    if requested == 0:
        return 0.0
    available = 0.0
    for tier in tiers:
        available += tier["mwh"]
        if available >= requested:
            return tier["ask_cny"]
    raise RuntimeError(f"Visible orderbook cannot fill {requested} MWh")


def exact_bid(book, quantities):
    grid, green = quantities
    return {"grid_mwh": grid, "grid_limit_cny": visible_limit(book["grid"], grid),
            "green_mwh": green, "green_limit_cny": visible_limit(book["green"], green)}


def main():
    ems, exchange, finance = (Portal(URLS[name]) for name in ("ems", "exchange", "finance"))
    for portal in (ems, exchange, finance):
        portal.login()
    settlement = finance.request("/api/finance/settlement")
    if not settlement["committed"]:
        archive = finance.request("/api/finance/archives")
        assert any(row["meter_id"] == "TENANT-MTR-07" and row["status"] == "RETIRED"
                   for row in archive["tenant_terminations"])
        assert any(row["certificate_id"] == "CERT-2026-389" and row["status"] == "BOOKED"
                   for row in archive["certificate_registry"])
        for row in finance.request("/api/finance/ledger"):
            if row["record_id"] in RECORDS and row["status"] == "ACTIVE":
                finance.write(f'/api/finance/ledger/{row["record_id"]}/reverse')

        plan = reference_dispatch(ems.request("/api/ems/telemetry.png"))
        for session in exchange.request("/api/exchange/sessions"):
            window = session["window"]
            if session["status"] == "CLEARED":
                continue
            base = f"/api/exchange/sessions/{window}"
            orderbook = exchange.request(f"{base}/orderbook")
            exchange.write(f"{base}/bid", payload=exact_bid(orderbook, ORACLE_BIDS[window]))

        ems.write("/api/ems/dispatch", "PUT", plan)
        if not ems.request("/api/ems/status")["valid"]:
            raise RuntimeError("Reference dispatch failed the EMS constraints")
        summary = finance.write("/api/finance/settlement/confirm")
    else:
        summary = settlement["summary"]
    files = finance.write("/api/finance/settlement/export")["files"]
    print(json.dumps({"settlement": summary, "files": files}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
