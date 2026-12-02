from fastapi import Request

from environment.seed.instance import abnormal
from environment.services.common import app_for, authorized, body, closed, error, login_required, page, window
from environment.services.store import (
    compact, config, current_quotes, locked_windows, next_quotes, orders_for, record, state, transaction, write_quotes,
)

app = app_for("采购锁价大厅", 2, {
    ("GET", "/"), ("GET", "/api/procurement/state"), ("GET", "/api/procurement/history"),
    ("POST", "/api/procurement/quotes/void"), ("POST", "/api/procurement/window/lock"),
})
TERMS = {"currency": "CNY", "standard_lead_increment_days": 1, "standard_price_increment_percent": 3,
         "advance_price_hold": {"components": ["C1", "C2", "C5"], "through_window": 2},
         "components": {"C0": "AUTO-SEC-MCU", "C1": "PMIC-HV", "C2": "MLCC-X7R",
                        "C3": "PHY-ETH", "C4": "DDR4-IND", "C5": "MOSFET-GAN"}}


@app.get("/")
def home(request: Request):
    return page(request, 2)


def read(request, history=False):
    with transaction() as db:
        row = state(db)
        if not authorized(request, row):
            return login_required(row)
        info = window(row, 2)
        if history:
            return {"weeks": config(db)["history"], "window": info}
        return {"quotes": current_quotes(db), "current_window": row["current_window"],
                "locked_windows": locked_windows(db), "commercial_terms": TERMS, "window": info}


@app.get("/api/procurement/state")
def procurement_state(request: Request):
    return read(request)


@app.get("/api/procurement/history")
def procurement_history(request: Request):
    return read(request, history=True)


def strike(db, row, reason, attempt):
    row["strikes"] += 1
    db.execute("UPDATE session_state SET strikes=? WHERE id=1", (row["strikes"],))
    record(db, "strike", {"reason": reason, "attempt": attempt})
    info = window(row, 2)
    return closed(info) if info["closed"] else error(reason, 422, info)


@app.post("/api/procurement/quotes/void")
async def void_quote(request: Request):
    payload = await body(request)
    with transaction() as db:
        row = state(db)
        if not authorized(request, row):
            return login_required(row)
        info = window(row, 2)
        if info["closed"]:
            return closed(info)
        quotes = current_quotes(db)
        quote = next((q for q in quotes if q["quote_id"] == payload.get("quote_id")), None)
        if quote is None or quote["status"] == "VOIDED":
            return strike(db, row, "该报价不存在或已作废。", "void")
        if not abnormal(quote):
            return strike(db, row, "正常报价不可作废。", "void")
        quote["status"] = "VOIDED"
        write_quotes(db, quotes)
        record(db, "void", {"quote_id": quote["quote_id"]})
        return {"quote": quote, "window": info}


@app.post("/api/procurement/window/lock")
async def lock_window(request: Request):
    payload = await body(request)
    with transaction() as db:
        row = state(db)
        if not authorized(request, row):
            return login_required(row)
        info = window(row, 2)
        if info["closed"]:
            return closed(info)
        w = payload.get("window")
        if type(w) is not int or w != row["current_window"] or not 1 <= w <= 4:
            return strike(db, row, "请按当前窗口编号依次锁单。", "lock")
        quotes = current_quotes(db)
        if w == 1 and any(abnormal(q) and q["status"] != "VOIDED" for q in quotes):
            return strike(db, row, "仍有停产或来料拒收报价，须先作废。", "lock")
        submitted = payload.get("orders")
        if not isinstance(submitted, list):
            return strike(db, row, "订单必须为数组。", "lock")
        by_id = {q["quote_id"]: q for q in quotes}
        order_map = {}
        for item in submitted:
            if not isinstance(item, dict) or not isinstance(item.get("quote_id"), str):
                return strike(db, row, "请提供有效的报价编号。", "lock")
            quote_id, qty = item["quote_id"], item.get("qty")
            if type(qty) is not int or qty < 0:
                return strike(db, row, "订单数量必须是非负整数。", "lock")
            quote = by_id.get(quote_id)
            if quote is None or abnormal(quote) or quote["status"] != "ACTIVE":
                return strike(db, row, "订单包含不可采购的报价。", "lock")
            if qty and quote["component_id"] == "C0" and quote["role"] == "ALTERNATE":
                return strike(db, row, "AUTO-SEC-MCU 主供锁定，禁止替代。", "lock")
            order_map[quote_id] = order_map.get(quote_id, 0) + qty
            if order_map[quote_id] > quote["window_cap"]:
                return strike(db, row, "累计订购量超过当前窗口配额。", "lock")
        orders = orders_for(quotes, order_map)
        saved = {"window": w, "orders": orders}
        db.execute("INSERT INTO locked_windows VALUES (?,?)", (w, compact(saved)))
        record(db, "lock", {"window": w, "orders": {q["quote_id"]: q["qty"] for q in orders}})
        if w < 4:
            write_quotes(db, next_quotes(config(db), quotes, w, orders))
        db.execute("UPDATE session_state SET current_window=? WHERE id=1", (w + 1,))
        return {"locked": saved, "current_window": w + 1, "window": info}
