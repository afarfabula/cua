import json
from pathlib import Path

from fastapi import Request
from fastapi.responses import Response

from environment.services.common import app_for, authorized, body, clock, closed, error, login_required, page, window
from environment.services.engine import pilot, pilot_measurements
from environment.services.store import add_pilot_run, config, pilot_runs, record, state, transaction

app = app_for("工艺与 BOM 分析台", 1, {
    ("GET", "/"), ("GET", "/api/bom/matrix_yield.png"), ("GET", "/api/bom/eco_notices"),
    ("POST", "/api/bom/pilot_run"),
})
PNG = Path(__file__).with_name("bom_yield_dashboard.png")
SUBSTITUTABLE = {f"C{index}" for index in range(1, 6)}


@app.get("/")
def home(request: Request):
    return page(request, 1)


def query(request, image=False):
    with transaction() as db:
        row = state(db)
        if not authorized(request, row):
            return login_required(row)
        info = window(row, 1, "queries")
        if info["closed"]:
            return closed(info)
        db.execute("UPDATE session_state SET queries=queries+1 WHERE id=1")
        row["queries"] += 1
        info = window(row, 1, "queries")
        if image:
            # HTTP headers carry ASCII. JSON escaping preserves localized closed reasons.
            return Response(PNG.read_bytes(), media_type="image/png",
                            headers={"X-SMT-Window": json.dumps(info, separators=(",", ":")),
                                     "X-SMT-Clock": json.dumps(clock(info), separators=(",", ":")),
                                     "Cache-Control": "no-store"})
        return {"notice": config(db)["eco"], "window": info}


@app.get("/api/bom/matrix_yield.png")
def matrix(request: Request):
    return query(request, image=True)


@app.get("/api/bom/eco_notices")
def eco(request: Request):
    return query(request)


def pilot_totals(runs, limit):
    return {"pilots_used": len(runs), "pilots_remaining": max(0, limit - len(runs)),
            "total_pilot_cents": sum(run["fee_cents"] for run in runs)}


@app.get("/api/bom/pilot_runs")
def list_pilots(request: Request):
    with transaction() as db:
        row = state(db)
        if not authorized(request, row):
            return login_required(row)
        runs = [
            {**{key: run[key] for key in ("pilot_id", "ratios", "fee_cents", "fee_cny")},
             **pilot_measurements(run)}
            for run in pilot_runs(db)
        ]
        return {"pilot_runs": runs, **pilot_totals(runs, config(db)["max_pilots"]), "window": window(row, 1)}


@app.post("/api/bom/pilot_run")
async def run_pilot(request: Request):
    ratios = (await body(request)).get("ratios")
    with transaction() as db:
        row = state(db)
        if not authorized(request, row):
            return login_required(row)
        info = window(row, 1)
        if info["closed"]:
            return closed(info)
        instance = config(db)
        runs = pilot_runs(db)
        limit = instance["max_pilots"]
        if len(runs) >= limit:
            return closed({**info, "closed": True, "reason": "打样次数已用完。"})
        if (not isinstance(ratios, dict) or not (SUBSTITUTABLE <= ratios.keys() <= (SUBSTITUTABLE | {"C0"}))
                or any(type(value) is not int or not 0 <= value <= 100 for value in ratios.values())
                or ratios.get("C0", 0) != 0):
            return error("请为 C1–C5 提供 0 至 100 的整数替代比例。C0 固定为 0。", 400, info)
        ratios = {"C0": 0, **ratios}
        measured = pilot(ratios, instance["bom"], instance["curves"], instance["rules"])
        info = window(row, 1)
        if info["closed"]:
            return closed(info)
        fee = instance["finance"]["pilot_fee_cents"]
        result = add_pilot_run(db, {"ratios": ratios, "fee_cents": fee, "fee_cny": round(fee / 100, 2), **measured})
        record(db, "pilot", result)
        # A newly incurred fee changes the total a prior confirmation covered.
        if row["confirmed"] is not None:
            db.execute("UPDATE session_state SET confirmed=NULL WHERE id=1")
        runs.append(result)
        return {"pilot": result, **pilot_totals(runs, limit), "window": info}
