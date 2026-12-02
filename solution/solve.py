#!/usr/bin/env python3
"""Solve one fresh live SMT lock-in session."""

import io
import json
import os
import time
from http.cookiejar import CookieJar
from urllib.request import HTTPCookieProcessor, Request, build_opener

from dashboard import decode
from planner import exact_plan, fit

MODULES = ("MOD-PWR", "MOD-CTL", "MOD-NET", "MOD-ISP")
URLS = [os.environ.get(f"SMT_{name}_URL", f"http://127.0.0.1:{port}").rstrip("/")
        for name, port in (("BOM", 8081), ("PROCUREMENT", 8082), ("FINANCE", 8083))]


def effective(chart, eco):
    base = chart["base_bom"]
    curves = chart["curves"]
    for change in eco["bom_changes"]:
        base[MODULES.index(change["module"])][int(change["component"][1:])] += change["delta"]
    for change in eco["yield_changes"]:
        for ratio, value in change["knots"].items():
            curves[int(change["component"][1:])][int(ratio) // 25] = value
    bom = [[sum(base[m][c] for m in line) for c in range(6)] for line in chart["line_modules"]]
    return bom, curves


def solve():
    client = build_opener(HTTPCookieProcessor(CookieJar()))

    def request(portal, path, payload=None, raw=False):
        data = json.dumps(payload).encode("utf-8") if payload is not None else None
        req = Request(URLS[portal] + path, data=data, headers={"Content-Type": "application/json"} if data else {})
        with client.open(req, timeout=10) as response:
            content = response.read()
        return content if raw else json.loads(content)

    request(0, "/api/login", {"username": "pmc_ops", "password": "SmtLock!2026"})
    chart = decode(io.BytesIO(request(0, "/api/bom/matrix_yield.png", raw=True)))
    eco = request(0, "/api/bom/eco_notices")["notice"]
    finance = request(2, "/api/finance/cost_notices")["notice"]
    opening = request(1, "/api/procurement/state")
    archive = request(1, "/api/procurement/history")["weeks"]
    if opening["current_window"] != 1:
        raise RuntimeError("The solver requires an uncommitted opening window")
    start = time.perf_counter()
    bom, curves = effective(chart, eco)
    rules = fit(archive)
    plan, _, expected = exact_plan(opening["quotes"], chart["targets"], bom, curves, finance, rules)
    elapsed = time.perf_counter() - start
    for quote in opening["quotes"]:
        if quote["status"] == "ACTIVE" and (quote["lifecycle_status"] != "ACTIVE" or quote["iqc_status"] != "PASS"):
            request(1, "/api/procurement/quotes/void", {"quote_id": quote["quote_id"]})
    for w, window in enumerate(plan, 1):
        result = request(1, "/api/procurement/window/lock",
                         {"window": w, "orders": [{"quote_id": q, "qty": n} for q, n in sorted(window.items())]})
        if result["current_window"] != w + 1:
            raise RuntimeError("Unexpected lock sequence")
    settlement = request(2, "/api/finance/settlement/status")
    if settlement["cost"]["total_cents"] != expected or any(l["shortfall"] for l in settlement["cost"]["lines"]):
        raise RuntimeError("The settlement does not match the certified optimum")
    request(2, "/api/finance/settlement/confirm", {})
    exported = request(2, "/api/finance/settlement/export", {})
    print(json.dumps({"solve_seconds": round(elapsed, 6), "total_cents": expected, "files": exported["files"]}))


if __name__ == "__main__":
    solve()
