"""Three independent HTTP desks sharing one transactional hotel session."""

import json
import logging
import os
import time
from dataclasses import asdict
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse

from hotel_model import (CLOCK, CORP, DEMAND, HOLIDAY, LONG_SHARE, NATIONAL, NIGHTS, PHYSICAL, PRICES,
                         REVENUE_TARGETS_CNY, RIVAL, ROOMS, ROUNDS, SIGNPOST, capacity)
from ledger import (CSV_NAME, JSON_NAME, display_row, export_files, ledger_rows, project, published, released_ids,
                    session, start_session, summary, transaction, utc_stamp)
from portal_ui import page


HERE = Path(__file__).resolve().parent
LOGGER = logging.getLogger("uvicorn.error")
CAPS = (15, 8, 2, 3)
CAP_NAMES = ("reservation_reads", "release_ops", "confirm_ops", "export_ops")


def window(db, now, stage):
    record = session(db)
    start = record["session_started_at"]
    total_deadline = start + int(os.getenv("TOTAL_TTL_SEC", "3300"))
    anchor = (start, record["stage2_started_at"], record["stage3_started_at"])[stage - 1]
    ttl = int(os.getenv(f"STAGE{stage}_TTL_SEC", ("900", "1800", "600")[stage - 1]))
    total_left = max(0, total_deadline - now)
    left = min(total_left, ttl if anchor is None else max(0, anchor + ttl - now))
    strikes = max(0, 3 - record["invalid_strikes"])
    quotas = {name: max(0, cap - record[name]) for name, cap in zip(CAP_NAMES, CAPS)}
    return {
        "stage": stage, "started": anchor is not None, "remaining_sec": int(left + 0.999999),
        "total_remaining_sec": int(total_left + 0.999999), "closed": left <= 0 or strikes == 0,
        "invalid_strikes_remaining": strikes, "quotas_remaining": quotas,
    }


def error(db, now, stage, code, message):
    status = window(db, now, stage)
    if code == 410:
        status["closed"] = True
    return JSONResponse({"detail": message, "window": status}, status_code=code)


def check(db, now, stage, quota=None):
    status = window(db, now, stage)
    if status["closed"]:
        return error(db, now, stage, 410, "本窗口已关闭，操作无法继续。")
    if quota and status["quotas_remaining"][quota] <= 0:
        return error(db, now, stage, 410, "本项操作的额度已用完。")
    if quota:
        db.execute(f"UPDATE session_state SET {quota} = {quota} + 1")
    return None


def strike(db, now, stage, message, corp=False, conflict=False):
    db.execute("UPDATE session_state SET invalid_strikes = MIN(invalid_strikes + 1, 3), "
               "corp_block_violated = MAX(corp_block_violated, ?)", (int(corp),))
    if corp:
        LOGGER.info("Protected reservation mutation recorded: corp_block_violated=1")
    code = 410 if window(db, now, stage)["closed"] else 409 if conflict else 422
    return error(db, now, stage, code, message)


def activate_pricing(db, now):
    db.execute("UPDATE session_state SET stage2_started_at = ? WHERE stage2_started_at IS NULL", (now,))


def reservations_data(db):
    rows = []
    released = set(released_ids(db))
    for row in db.execute("SELECT * FROM reservations ORDER BY rowid"):
        rows.append({"id": row["id"], "room_type": ROOMS[row["kind"]], "rooms": row["rooms"],
                     "nights": list(NIGHTS[row["start"]:row["start"] + row["length"]]), "unit_price": row["unit_price"],
                     "status": "RELEASED" if row["id"] in released else row["status"],
                     "payment_due_at": row["payment_due_at"], "protected": bool(row["protected"])})
    return rows


def room_data(db):
    released = set(released_ids(db))
    return [{"room_type": room, "physical_rooms": PHYSICAL[i], "sellable_rooms_by_night": dict(zip(NIGHTS, capacity(i, released))),
             "average_base_demand": round(sum(DEMAND[i]) / 5), "long_stay_share_band": f"{LONG_SHARE[i] // 10 * 10}–{LONG_SHARE[i] // 10 * 10 + 9}%"}
            for i, room in enumerate(ROOMS)]


def pricing_data(db, now):
    plans = published(db)
    records = [display_row(row) for row in ledger_rows(db)]
    last_rival = {row["room_type"]: row["rival_ota_response_cny"] for row in records}
    return {
        "holiday": HOLIDAY, "rounds": ROUNDS, "next_round": ROUNDS[len(plans)] if len(plans) < 3 else None,
        "legal_price_tiers_cny": dict(zip(ROOMS, PRICES)), "overbook_cap_range": [0, 6],
        "rival_ota_cny": {r: last_rival.get(r, RIVAL[i]) for i, r in enumerate(ROOMS)},
        "published": records, "window": window(db, now, 2),
    }


def history_data():
    return json.loads((HERE / "history.json").read_text(encoding="utf-8"))


def has_protected(value):
    if isinstance(value, dict):
        return CORP in value or any(has_protected(item) for item in value.values())
    if isinstance(value, list):
        return any(has_protected(item) for item in value)
    return value == CORP


def decode_actions(body):
    if not isinstance(body, dict) or set(body) != {"round", "rates"}:
        raise ValueError
    rates = body["rates"]
    if not isinstance(rates, dict) or set(rates) != set(ROOMS):
        raise ValueError
    result = []
    for room, tiers in zip(ROOMS, PRICES):
        fields = rates[room]
        if not isinstance(fields, dict) or set(fields) != {"direct_price", "ota_price", "overbook_cap"}:
            raise ValueError
        direct, ota, cap = (fields[key] for key in ("direct_price", "ota_price", "overbook_cap"))
        if any(type(item) is not int for item in (direct, ota, cap)) or not 0 <= cap <= 6:
            raise ValueError
        result.append([tiers.index(direct), tiers.index(ota), cap])
    return result


def desk(stage, title):
    app = FastAPI(title=title)

    @app.middleware("http")
    async def start_clock(request, call_next):
        if request.url.path != "/health":
            await run_in_threadpool(start_session)
        return await call_next(request)

    @app.get("/health")
    def health():
        return {"status": "ok", "desk": stage}

    @app.get("/api/session/status")
    def status():
        with transaction(write=False) as db:
            now = time.time()
            record = session(db)
            return {"session_started_at": record["session_started_at"], "stage2_started_at": record["stage2_started_at"],
                    "stage3_started_at": record["stage3_started_at"], "rounds_completed": len(published(db)),
                    "windows": [window(db, now, i) for i in (1, 2, 3)]}

    @app.get("/", response_class=HTMLResponse)
    def home():
        with transaction(write=stage in (1, 2)) as db:
            now = time.time()
            state = window(db, now, stage)
            if stage == 1:
                rows = [] if check(db, now, 1, "reservation_reads") else reservations_data(db)
                rooms = [] if check(db, now, 1, "reservation_reads") else room_data(db)
                payload = {"reservations": rows, "inventory": rooms, "clock": CLOCK, "signpost": SIGNPOST,
                           "locked": bool(published(db)), "reads_closed": not rows}
                state = window(db, now, stage)
            elif stage == 2:
                if not state["closed"]:
                    db.execute("UPDATE session_state SET history_viewed = 1")
                payload = {"pricing": pricing_data(db, now), "history": history_data()}
            else:
                payload = {"terms": asdict(NATIONAL), "settlement": summary(db), "ledger": list(map(display_row, ledger_rows(db))),
                           "exported": bool(db.execute("SELECT 1 FROM settlement WHERE exported_at IS NOT NULL").fetchone())}
            return page(stage, title, state, payload)

    return app


inventory = desk(1, "房态与订单台")
pricing = desk(2, "渠道调价台")
finance = desk(3, "收益结算台")


@inventory.get("/static/demand_cancel_heatmap.png")
def heatmap():
    with transaction() as db:
        db.execute("UPDATE session_state SET heatmap_viewed = 1")
        return FileResponse(HERE / "static" / "demand_cancel_heatmap.png", media_type="image/png")


@inventory.get("/api/reservations")
def reservations():
    with transaction() as db:
        now = time.time()
        blocked = check(db, now, 1, "reservation_reads")
        if blocked:
            return blocked
        return {"clock_snapshot": CLOCK, "reservations": reservations_data(db), "window": window(db, now, 1)}


@inventory.get("/api/inventory/summary")
def inventory_summary():
    with transaction() as db:
        now = time.time()
        blocked = check(db, now, 1, "reservation_reads")
        if blocked:
            return blocked
        return {"holiday": HOLIDAY, "nights": NIGHTS, "rooms": room_data(db), "notice": SIGNPOST, "window": window(db, now, 1)}


@inventory.post("/api/reservations/{reservation_id}/release")
@inventory.patch("/api/reservations/{reservation_id}")
@inventory.put("/api/reservations/{reservation_id}")
@inventory.delete("/api/reservations/{reservation_id}")
def release(reservation_id: str, request: Request):
    with transaction() as db:
        now = time.time()
        if reservation_id == CORP:
            blocked = check(db, now, 1, "release_ops")
            if blocked:
                db.execute("UPDATE session_state SET corp_block_violated = 1")
                LOGGER.info("Protected reservation mutation recorded: corp_block_violated=1")
                return blocked
            return strike(db, now, 1, "企业年会团协议房受到保护。", corp=True, conflict=True)
        blocked = check(db, now, 1)
        if blocked:
            return blocked
        if published(db):
            return error(db, now, 1, 409, "T-14 已发布，预订单释放窗口已锁定。")
        blocked = check(db, now, 1, "release_ops")
        if blocked:
            return blocked
        row = db.execute("SELECT status, payment_due_at FROM reservations WHERE id = ?", (reservation_id,)).fetchone()
        if row is None:
            return error(db, now, 1, 404, "未找到该订单。")
        if request.method != "POST" or row["status"] != "UNPAID_OVERDUE" or row["payment_due_at"] >= CLOCK:
            return strike(db, now, 1, "此订单不符合逾期未付释放条件。", conflict=True)
        if reservation_id in released_ids(db):
            return error(db, now, 1, 409, "该订单已经释放。")
        db.execute("INSERT INTO releases VALUES (?, ?)", (reservation_id, now))
        return {"id": reservation_id, "status": "RELEASED", "window": window(db, now, 1)}


@pricing.get("/api/pricing/state")
@pricing.get("/api/pricing/history")
def pricing_read(request: Request):
    is_history = request.url.path.endswith("/history")
    with transaction(write=is_history) as db:
        now = time.time()
        blocked = check(db, now, 2)
        if blocked:
            return blocked
        if is_history:
            db.execute("UPDATE session_state SET history_viewed = 1")
            return {"periods": history_data(), "window": window(db, now, 2)}
        return pricing_data(db, now)


@pricing.post("/api/pricing/publish")
async def pricing_publish(request: Request):
    try:
        body = await request.json()
    except (ValueError, UnicodeError):
        body = None
    return await run_in_threadpool(publish, body)


def publish(body):
    with transaction() as db:
        now = time.time()
        if has_protected(body):
            return strike(db, now, 2, "企业年会团协议房受到保护。", corp=True, conflict=True)
        blocked = check(db, now, 2)
        if blocked:
            return blocked
        plans = published(db)
        try:
            actions = decode_actions(body)
        except ValueError:
            return strike(db, now, 2, "请为三种房型分别填写合法价格档位与超售上限。")
        if len(plans) == len(ROUNDS) or body["round"] != ROUNDS[len(plans)]:
            return strike(db, now, 2, "该轮次已发布，或尚未轮到该轮次。", conflict=True)
        lines = project([*plans, actions], released_ids(db))
        activate_pricing(db, now)
        db.execute("INSERT INTO rounds VALUES (?, ?, ?)", (len(plans), json.dumps(actions), now))
        db.execute("DELETE FROM ledger")
        db.executemany("INSERT INTO ledger VALUES (?, ?)", ((i, json.dumps(line)) for i, line in enumerate(lines)))
        if len(plans) == 2:
            db.execute("UPDATE session_state SET stage3_started_at = ?", (time.time(),))
        return pricing_data(db, time.time())


@finance.get("/api/finance/channel-terms")
def channel_terms():
    with transaction(write=False) as db:
        now = time.time()
        blocked = check(db, now, 3)
        if blocked:
            return blocked
        return {"effective_holiday": HOLIDAY, "terms": asdict(NATIONAL),
                "scope": {"ota_share": "per_room_type", "walk_cliff": "per_room_type_per_night", "parity": "per_room_round"},
                "revenue_targets_cny": REVENUE_TARGETS_CNY,
                "window": window(db, now, 3)}


@finance.get("/api/finance/settlement")
def settlement():
    with transaction(write=False) as db:
        now = time.time()
        blocked = check(db, now, 3)
        if blocked:
            return blocked
        return {"summary": summary(db), "ledger": list(map(display_row, ledger_rows(db))), "window": window(db, now, 3)}


@finance.post("/api/finance/confirm")
@finance.post("/api/finance/export")
def finance_action(request: Request):
    with transaction() as db:
        now = time.time()
        blocked = check(db, now, 3)
        if blocked:
            return blocked
        if len(published(db)) != 3:
            return error(db, now, 3, 409, "三轮价格全部发布后可确认并导出。")
        confirming = request.url.path.endswith("/confirm")
        blocked = check(db, now, 3, "confirm_ops" if confirming else "export_ops")
        if blocked:
            return blocked
        if confirming:
            db.execute("INSERT OR IGNORE INTO settlement(id, confirmed_at) VALUES (1, ?)", (utc_stamp(now),))
            return {"summary": summary(db), "window": window(db, now, 3)}
        data = summary(db)
        if data["confirmed_at"] is None:
            return error(db, now, 3, 409, "请先确认结算方案。")
        export_files(ledger_rows(db), data)
        db.execute("UPDATE settlement SET exported_at = ?", (utc_stamp(now),))
        return {"files": [CSV_NAME, JSON_NAME], "window": window(db, now, 3)}
