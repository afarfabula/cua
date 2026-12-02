import json
import os
from tempfile import NamedTemporaryFile

from fastapi import Request

from environment.services.common import app_for, authorized, closed, error, login_required, page, touch, window
from environment.services.store import (
    compact, config, cost_for, current_quotes, delivery_path, locked_windows, pilot_runs, plan_for, record, state,
    transaction,
)

app = app_for("放单与财务结算台", 3, {
    ("GET", "/api/finance/settlement/status"), ("POST", "/api/finance/settlement/confirm"),
    ("POST", "/api/finance/settlement/export"),
})
NOTICE_FIELDS = ("notice_id", "class", "title", "currency", "pilot_fee_cents", "cut_in_deadline_days", "charter_cents",
                 "freight_unit_cents", "scrap_cents", "stop_cents", "short_cents")


@app.get("/")
def home(request: Request):
    return page(request, 3)


@app.get("/api/finance/cost_notices")
def notices(request: Request):
    with transaction() as db:
        row = state(db)
        if not authorized(request, row):
            return login_required(row)
        info = window(row)
        if info["closed"]:
            return closed(info)
        finance = config(db)["finance"]
        return {"notice": {key: finance[key] for key in NOTICE_FIELDS}, "window": info}


@app.get("/api/finance/ledger")
def ledger(request: Request):
    with transaction() as db:
        row = state(db)
        if not authorized(request, row):
            return login_required(row)
        return {
            "purchase_cents": sum(round(order["unit_price_cny"] * 100) * order["qty"]
                                  for batch in locked_windows(db) for order in batch["orders"]),
            "pilot_cents": sum(run["fee_cents"] for run in pilot_runs(db)),
            "confirmed": row["confirmed"] is not None, "window": window(row, 3),
        }


def write_delivery(plan, cost):
    output = delivery_path()
    output.mkdir(parents=True, exist_ok=True)
    staged = []
    try:
        for name, value in (("purchase_plan.json", plan), ("cost_summary.json", cost)):
            with NamedTemporaryFile("w", encoding="utf-8", newline="\n", dir=output, delete=False) as temp:
                staged.append((temp.name, output / name))
                json.dump(value, temp, ensure_ascii=False, indent=2, allow_nan=False)
                temp.write("\n")
        for source, destination in staged:
            if os.name != "nt":
                os.chmod(source, 0o664)
            os.replace(source, destination)
    finally:
        for source, _ in staged:
            if os.path.exists(source):
                os.unlink(source)


def settlement(request, operation=None):
    quota = {"confirm": "confirms", "export": "exports"}.get(operation)
    with transaction() as db:
        row = state(db)
        if not authorized(request, row):
            return login_required(row)
        info = window(row, 3, quota)
        if info["closed"]:
            return closed(info)
        if row["current_window"] != 5:
            if operation:
                return error("锁完 W1–W4 后才能结算。", 409, info)
            return {"ready": False, "confirmed": False, "cost": None, "window": info}
        touch(db, row, 3)
        windows = locked_windows(db)
        pilots = pilot_runs(db)
        cost = cost_for(windows, config(db), pilot_count=len(pilots))
        info = window(row, 3, quota)
        if info["closed"]:
            return closed(info)
        confirmed = row["confirmed"] is not None
        if operation == "confirm":
            db.execute("UPDATE session_state SET confirms=confirms+1, confirmed=? WHERE id=1", (compact(cost),))
            row["confirms"] += 1
            confirmed = True
            record(db, "confirm", cost)
        elif operation == "export":
            if not confirmed:
                return error("请先确认放单。", 409, window(row, 3, quota))
            voided = [quote["quote_id"] for quote in current_quotes(db) if quote["status"] == "VOIDED"]
            write_delivery(plan_for(windows, voided, pilots), cost)
            db.execute("UPDATE session_state SET exports=exports+1 WHERE id=1")
            row["exports"] += 1
            record(db, "export", {"window_count": len(windows)})
        result = {"ready": True, "confirmed": confirmed, "cost": cost, "window": window(row, 3, quota)}
        if operation == "export":
            result["files"] = ["/workspace/output/purchase_plan.json", "/workspace/output/cost_summary.json"]
        return result


@app.get("/api/finance/settlement/status")
def status(request: Request):
    return settlement(request)


@app.post("/api/finance/settlement/confirm")
def confirm(request: Request):
    return settlement(request, "confirm")


@app.post("/api/finance/settlement/export")
def export(request: Request):
    return settlement(request, "export")
