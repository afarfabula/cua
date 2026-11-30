#!/usr/bin/env python3
"""Replay the calibrated reference plan through the public portals."""

import json
import os
from io import BytesIO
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


def read_spike_slots(telemetry):
    # With a neutral dispatch, the upper plot's red point markers identify load peaks.
    with Image.open(BytesIO(telemetry)) as source:
        chart = source.convert("RGB")
    if chart.size != (1280, 720):
        raise RuntimeError("Unexpected EMS telemetry dimensions")
    pixels = chart.load()
    marked = [x for x in range(60, 1221)
              if sum(pixels[x, y] == (255, 103, 123) for y in range(96, 213)) >= 3]
    blocks = []
    for x in marked:
        if not blocks or x > blocks[-1][-1] + 1:
            blocks.append([])
        blocks[-1].append(x)
    slots = tuple(round(((block[0] + block[-1]) / 2 - 60) * 96 / 1160) for block in blocks)
    if len(slots) != 2 or not (24 <= slots[0] < 48 and 72 <= slots[1] < 96):
        raise RuntimeError("Expected two demand peaks in the EMS telemetry")
    return slots


def reference_dispatch(hourly_only=False, end_soc=6.0, spike_slots=(41, 78)):
    """Allocate battery energy by window and use the calibrated telemetry readings."""
    eta = 0.94
    w1_charge, w3_charge = (19 - 7) / eta, (19 - 2) / eta
    w2_discharge, w4_discharge = (19 - 2) * eta, (19 - end_soc) * eta
    w1, w3 = [w1_charge / 6] * 24, [w3_charge / 6] * 24
    if hourly_only:
        w2 = [-w2_discharge / 4] * 16 + [0.0] * 8
        w4 = [0.0] * 8 + [-w4_discharge / 4] * 16
    else:
        w2 = [-(4 * w2_discharge - 3.0) / 23] * 24
        w4 = [-(4 * w4_discharge - 5.4) / 23] * 24
        w2[spike_slots[0] - 24], w4[spike_slots[1] - 72] = -3.0, -5.4
    power = w1 + w2 + w3 + w4
    return [{"hour": h, "quarter_mw": power[4 * h:4 * h + 4], "bus0_mw": 4.0} for h in range(24)]


def reference_bids(*, end_soc=6.0, extra_solar_green=0.0):
    pairs = (
        (35.0, 48 + (19 - 7) / 0.94 - 35),
        (66 - (19 - 2) * 0.94, 0.0),
        (35.0 - extra_solar_green, 54 + (19 - 2) / 0.94 - 35 + extra_solar_green),
        (60.0, 78 - (19 - end_soc) * 0.94 - 60),
    )
    return dict(zip(WINDOWS, pairs))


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

        dispatch = ems.request("/api/ems/dispatch")
        if not any(power for row in dispatch for power in row["quarter_mw"]):
            plan = reference_dispatch(spike_slots=read_spike_slots(ems.request("/api/ems/telemetry.png")))
        else:
            plan = reference_dispatch()
        quantities = reference_bids()
        for session in exchange.request("/api/exchange/sessions"):
            window = session["window"]
            if session["status"] == "CLEARED":
                continue
            base = f"/api/exchange/sessions/{window}"
            orderbook = exchange.request(f"{base}/orderbook")
            exchange.write(f"{base}/bid", payload=exact_bid(orderbook, quantities[window]))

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
