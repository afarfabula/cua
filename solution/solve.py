#!/usr/bin/env python3
"""Solve one fresh live SMT lock-in session."""

import io
import json
import os
import time
from http.cookiejar import CookieJar
from urllib.error import HTTPError
from urllib.request import HTTPCookieProcessor, Request, build_opener

if __package__:
    from .dashboard import decode
    from .planner import COMPONENTS, MODULES, abnormal, exact_plan, fit_market, infer_thermal
else:
    from dashboard import decode
    from planner import COMPONENTS, MODULES, abnormal, exact_plan, fit_market, infer_thermal

URLS = [os.environ.get(f"SMT_{name}_URL", f"http://127.0.0.1:{port}").rstrip("/")
        for name, port in (("BOM", 8081), ("PROCUREMENT", 8082), ("FINANCE", 8083))]


def effective(chart, eco):
    base = [row[:] for row in chart["base_bom"]]
    curves = [row[:] for row in chart["curves"]]
    for change in eco["bom_changes"]:
        base[MODULES.index(change["module"])][int(change["component"][1:])] += change["delta"]
    for change in eco["yield_changes"]:
        for ratio, value in change["knots"].items():
            curves[int(change["component"][1:])][int(ratio) // 50] = value
    bom = [[sum(base[m][c] for m in line) for c in range(6)] for line in chart["line_modules"]]
    return bom, curves


def solve():
    client = build_opener(HTTPCookieProcessor(CookieJar()))

    def request(portal, path, payload=None, raw=False):
        data = json.dumps(payload).encode("utf-8") if payload is not None else None
        req = Request(URLS[portal] + path, data=data,
                      headers={"Content-Type": "application/json"} if data is not None else {})
        try:
            with client.open(req, timeout=10) as response:
                content = response.read()
        except HTTPError as error:
            with error:
                detail = error.read().decode("utf-8", errors="replace")
            raise RuntimeError(f"{req.method} {path} returned HTTP {error.code}: {detail}") from error
        return content if raw else json.loads(content)

    request(0, "/api/login", {"username": "pmc_ops", "password": "SmtLock!2026"})
    chart = decode(io.BytesIO(request(0, "/api/bom/matrix_yield.png", raw=True)))
    eco = request(0, "/api/bom/eco_notices")["notice"]
    pilot = request(0, "/api/bom/pilot_run", {"ratios": dict.fromkeys(COMPONENTS[1:], 50)})
    if pilot["pilots_used"] != 1:
        raise RuntimeError("The solver requires a fresh pilot session")
    finance = request(2, "/api/finance/cost_notices")["notice"]
    opening = request(1, "/api/procurement/state")
    archive = request(1, "/api/procurement/history")["weeks"]
    if opening["current_window"] != 1:
        raise RuntimeError("The solver requires an uncommitted opening window")
    start = time.perf_counter()
    bom, curves = effective(chart, eco)
    # The pilot isolates the penalties. Plan conservatively for positive use
    # of both alternates in a pair because the activation point is unknown.
    rules = fit_market(archive) | infer_thermal(pilot, bom, curves)
    plan, _, expected = exact_plan(opening["quotes"], chart["targets"], bom, curves, finance, rules, pilot_count=1)
    elapsed = time.perf_counter() - start
    for quote in opening["quotes"]:
        if quote["status"] != "VOIDED" and abnormal(quote):
            request(1, "/api/procurement/quotes/void", {"quote_id": quote["quote_id"]})
    for w, window in enumerate(plan, 1):
        result = request(1, "/api/procurement/window/lock",
                         {"window": w, "orders": [{"quote_id": q, "qty": n} for q, n in sorted(window.items())]})
        if result["current_window"] != w + 1:
            raise RuntimeError("Unexpected lock sequence")
    confirmed = request(2, "/api/finance/settlement/confirm", {})
    cost = confirmed["cost"]
    if not confirmed["confirmed"] or cost["total_cents"] != expected or any(line["shortfall"] for line in cost["lines"]):
        raise RuntimeError("The confirmed settlement does not match the optimized plan")
    exported = request(2, "/api/finance/settlement/export", {})
    print(json.dumps({"solve_seconds": round(elapsed, 6), "total_cents": expected, "files": exported["files"]}))


if __name__ == "__main__":
    solve()
