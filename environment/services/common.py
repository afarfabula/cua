import csv
import json
import os
import secrets
import subprocess
import time
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse

from model import (
    BASE_DEPOSITS, BASE_VALUES, BLOCK_ADJUSTMENTS, BOX, CORRIDOR_ADJUSTMENTS,
    DEPOSITS, FULL, OP_LIMITS, VALUES, anchor, bid, cid, connect, finished, init, session, start_session, window,
)

HERE = Path(__file__).resolve().parent
ENGINE = os.environ.get("DUEL_ENGINE", "/opt/services/engine/grid_duel_engine")
OUTPUT = Path(os.environ.get("DELIVERY_OUTPUT", "/workspace/output"))
COOKIE = "delivery_session"
HISTORY = json.loads((HERE / "history.json").read_text(encoding="utf-8"))

init()


def authenticate(req, row):
    token = req.cookies.get(COOKIE)
    if not token or token != row["session_token"]:
        raise HTTPException(401, "请先登录")


def access(conn, req, stage, *, start_stage=True, write=True):
    conn.execute("BEGIN IMMEDIATE" if write else "BEGIN")
    row = session(conn)
    authenticate(req, row)
    now = time.time()
    if start_stage:
        row = anchor(conn, row, stage, now)
    return row, now


def with_window(payload, current):
    return {**payload, "window": current}


def reject(status, detail, current):
    return JSONResponse(with_window({"detail": detail}, current), status_code=status)


def window_headers(current):
    return {"Cache-Control": "no-store", "X-Delivery-Window": json.dumps(current, separators=(",", ":"))}


def state(conn):
    rows = conn.execute("SELECT id,corridor_id,owner FROM corridors ORDER BY id")
    blocks = conn.execute("SELECT * FROM blocks ORDER BY id")
    corridors = [
        {"corridor_id": row["corridor_id"], "status": row["owner"], "owner": row["owner"],
         "adjacent_blocks": [bid(b) for b, box in enumerate(BOX) if box & (1 << row["id"])]}
        for row in rows
    ]
    return {
        "corridors": corridors,
        "blocks": [{"block_id": bid(row["id"]), "owner": row["owner"]} for row in blocks],
        "turn": "OUR" if any(row["status"] == "OPEN" for row in corridors) else "FINISHED",
        "regional_summary": "新区 12 个街区",
        "revision": revision(conn),
    }


def revision(conn):
    return conn.execute("SELECT COUNT(*) FROM claim_audit").fetchone()[0]


def mask(conn):
    return sum(1 << row["id"] for row in conn.execute("SELECT id FROM corridors WHERE owner!='OPEN'"))


def deposits_paid(conn, owner):
    return conn.execute("SELECT COALESCE(SUM(deposit_cny),0) FROM claim_audit WHERE owner=?", (owner,)).fetchone()[0]


def summary(conn):
    blocks = [row["id"] for row in conn.execute("SELECT id FROM blocks WHERE owner='OUR' ORDER BY id")]
    paid = deposits_paid(conn, "OUR")
    return {"revision": revision(conn), "net_profit_cny": sum(VALUES[b] for b in blocks) - paid,
            "our_blocks": [bid(b) for b in blocks]}


def claim(conn, edge, owner, occupied):
    next_mask = occupied | (1 << edge)
    captured = [b for b, box in enumerate(BOX) if occupied & box != box and next_mask & box == box]
    conn.execute("UPDATE corridors SET owner=? WHERE id=?", (owner, edge))
    conn.executemany("UPDATE blocks SET owner=? WHERE id=?", [(owner, b) for b in captured])
    conn.execute(
        """INSERT INTO claim_audit(corridor_id,owner,deposit_cny,captured)
           SELECT corridor_id,?,deposit_cny,? FROM corridors WHERE id=?""",
        (owner, ",".join(map(bid, captured)), edge),
    )
    return captured


def get_state(req: Request):
    with connect() as conn:
        row, now = access(conn, req, 2)
        return with_window(state(conn), window(row, 2, now))


def history(req: Request):
    with connect() as conn:
        row, now = access(conn, req, 2)
        current = window(row, 2, now)
        return JSONResponse([with_window(quarter, current) for quarter in HISTORY], headers=window_headers(current))


def analytics_query(req):
    with connect() as conn:
        row, now = access(conn, req, 1)
        current = window(row, 1, now)
        if current["closed"]:
            return False, current
        conn.execute("UPDATE session_state SET stage1_ops=stage1_ops+1 WHERE id=1")
        return True, window(session(conn), 1, now)


def heatmap(req: Request):
    allowed, current = analytics_query(req)
    if not allowed:
        return reject(410, current["closed_reason"], current)
    return FileResponse(HERE / "order_heatmap.png", media_type="image/png",
                        headers=window_headers(current))


def revisions(req: Request):
    allowed, current = analytics_query(req)
    if not allowed:
        return reject(410, current["closed_reason"], current)
    bulletin = {
        "block_revisions": [
            {"block_id": bid(b), "base_commission_cny": BASE_VALUES[b],
             "effective_commission_cny": VALUES[b], "reason": reason}
            for b, (_, reason) in BLOCK_ADJUSTMENTS.items()
        ],
        "effective_note": "本台公示本季街区抽佣修订；通道保证金补贴与调价请核对结算与协议台（8083）本季财务费用公告。",
    }
    return JSONResponse(with_window(bulletin, current), headers=window_headers(current))


def fee_adjustments(req: Request):
    with connect() as conn:
        row, now = access(conn, req, 3, start_stage=False, write=False)
        current = window(row, 3, now)
    if not current["total_remaining_sec"]:
        return reject(410, current["closed_reason"], current)
    bulletin = {
        "corridor_revisions": [
            {"corridor_id": cid(e), "base_deposit_cny": BASE_DEPOSITS[e],
             "effective_deposit_cny": DEPOSITS[e], "reason": reason}
            for e, (_, reason) in CORRIDOR_ADJUSTMENTS.items()
        ],
        "effective_note": "本公告所列保证金已在本季竞签与结算系统生效，请在认领通道前核对。",
    }
    return JSONResponse(with_window(bulletin, current), headers=window_headers(current))


def post_claim(req: Request, data: dict):
    identifier = data.get("corridor_id")
    with connect() as conn:
        row, now = access(conn, req, 2)
        current = window(row, 2, now)
        if current["closed"]:
            conn.execute("UPDATE session_state SET bidding_locked=1 WHERE id=1")
            return reject(410, current["closed_reason"], current)

        corridor = None
        if isinstance(identifier, str):
            corridor = conn.execute("SELECT * FROM corridors WHERE corridor_id=?", (identifier,)).fetchone()
        if not corridor or corridor["owner"] != "OPEN":
            strikes = row["invalid_strikes"] + 1
            conn.execute("UPDATE session_state SET invalid_strikes=?, bidding_locked=? WHERE id=1",
                         (strikes, int(strikes == OP_LIMITS["invalid_strikes"])))
            current = window(session(conn), 2, now)
            if current["closed"]:
                return reject(410, current["closed_reason"], current)
            detail = "通道不可认领" if corridor else "通道不存在"
            return reject(409 if corridor else 404, f"{detail}，剩余违规容错 {current['invalid_strikes_remaining']} 次", current)

        occupied = mask(conn)
        edge = corridor["id"]
        captures = claim(conn, edge, "OUR", occupied)
        occupied |= 1 << edge
        rivals = []
        rival_passed = False
        if not captures:
            while occupied != FULL:
                rival_spent = deposits_paid(conn, "RIVAL")
                edge = int(subprocess.check_output([ENGINE, "rival", str(occupied), str(rival_spent)], text=True))
                if edge == -1:
                    rival_passed = True
                    break
                if not 0 <= edge < 31 or occupied & (1 << edge):
                    raise RuntimeError("Rival engine returned an invalid corridor")
                gained = claim(conn, edge, "RIVAL", occupied)
                occupied |= 1 << edge
                rivals.append({"corridor_id": cid(edge), "captured": gained})
                if not gained:
                    break
        current = window(session(conn), 2)
        return with_window({"extra_turn": bool(captures), "captured": captures,
                            "rival_claims": rivals, "rival_passed": rival_passed,
                            "state": with_window(state(conn), current)}, current)


def settlement_status(req: Request):
    with connect() as conn:
        row, now = access(conn, req, 3)
        current = window(row, 3, now)
        done = finished(conn)
        info = summary(conn)
        if not done:
            del info["net_profit_cny"]
        recorded = conn.execute("SELECT revision FROM settlement WHERE id=1").fetchone()
        return with_window({**info, "finished": done,
                            "confirmed": bool(recorded and recorded["revision"] == info["revision"])}, current)


def settlement_action(req, operation):
    with connect() as conn:
        row, now = access(conn, req, 3)
        current = window(row, 3, now, operation)
        if current["closed"]:
            return reject(410, current["closed_reason"], current)
        conn.execute(f"UPDATE session_state SET {operation}={operation}+1 WHERE id=1")
        current = window(session(conn), 3, now)
        info = summary(conn)
        if operation == "confirm_ops":
            if not finished(conn) or info["net_profit_cny"] <= 0:
                return reject(409, "尚未完成或净收益不为正", current)
            conn.execute("INSERT OR REPLACE INTO settlement VALUES(1,?,?)", (info["revision"], info["net_profit_cny"]))
            return with_window({"revision": info["revision"], "net_profit_cny": info["net_profit_cny"]}, current)

        recorded = conn.execute("SELECT * FROM settlement WHERE id=1").fetchone()
        if not recorded or recorded["revision"] != info["revision"]:
            return reject(409, "请重新确认协议", current)
        OUTPUT.mkdir(parents=True, exist_ok=True)
        csv_tmp = OUTPUT / ".corridor_claims.csv.tmp"
        json_tmp = OUTPUT / ".franchise_summary.json.tmp"
        try:
            with csv_tmp.open("w", encoding="utf-8", newline="") as file:
                writer = csv.writer(file, lineterminator="\n")
                writer.writerow(["seq", "corridor_id", "owner", "deposit_cny", "captured"])
                writer.writerows(conn.execute("SELECT seq,corridor_id,owner,deposit_cny,captured FROM claim_audit ORDER BY seq"))
            json_tmp.write_text(json.dumps(info, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
            csv_tmp.replace(OUTPUT / "corridor_claims.csv")
            json_tmp.replace(OUTPUT / "franchise_summary.json")
        finally:
            csv_tmp.unlink(missing_ok=True)
            json_tmp.unlink(missing_ok=True)
        return with_window(info, current)


def confirm(req: Request):
    return settlement_action(req, "confirm_ops")


def export(req: Request):
    return settlement_action(req, "export_ops")


def create_app(stage, title, page):
    app = FastAPI(title=title, version="0.2.2")

    @app.middleware("http")
    async def start_total_window(req: Request, call_next):
        if req.url.path != "/health":
            await run_in_threadpool(start_session, time.time())
        return await call_next(req)

    @app.get("/health", include_in_schema=False)
    def health():
        return {"ok": True}

    @app.post("/api/login")
    async def login(req: Request):
        try:
            data = await req.json() if "application/json" in req.headers.get("content-type", "") else dict(await req.form())
        except (ValueError, TypeError):
            data = {}
        if not isinstance(data, dict) or data.get("username") != "grid_ops" or data.get("password") != "Delivery!2026":
            raise HTTPException(401, "登录失败")
        with connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = session(conn)
            token = row["session_token"]
            if token is None:
                token = secrets.token_urlsafe(32)
                conn.execute("UPDATE session_state SET session_token=? WHERE id=1", (token,))
            current = window(row, stage)
        response = JSONResponse(with_window({"ok": True}, current), headers={"Cache-Control": "no-store"})
        response.set_cookie(COOKIE, token, httponly=True, samesite="strict")
        return response

    @app.get("/api/session/status")
    def session_status(req: Request):
        with connect() as conn:
            row, now = access(conn, req, stage, start_stage=False, write=False)
            return JSONResponse({"window": window(row, stage, now)}, headers={"Cache-Control": "no-store"})

    @app.get("/", response_class=HTMLResponse, include_in_schema=False)
    def home(req: Request):
        if stage != 3 and req.cookies.get(COOKIE):
            with connect() as conn:
                try:
                    access(conn, req, stage)
                except HTTPException as exc:
                    if exc.status_code != 401:
                        raise
        return HTMLResponse(page, headers={"Cache-Control": "no-store"})

    # Keep the existing URLs available across ports. Each action uses its own shared stage.
    app.add_api_route("/api/grid/order_heatmap.png", heatmap, methods=["GET"], response_class=FileResponse)
    if stage == 1:
        app.add_api_route("/api/grid/revisions", revisions, methods=["GET"], summary="本季街区抽佣修订公告")
    if stage == 3:
        app.add_api_route("/api/finance/fee-adjustments", fee_adjustments, methods=["GET"],
                          summary="本季通道保证金财务调整公告")
    app.add_api_route("/api/bidding/state", get_state, methods=["GET"])
    app.add_api_route("/api/bidding/history", history, methods=["GET"])
    app.add_api_route("/api/finance/bidding-history", history, methods=["GET"])
    app.add_api_route("/api/bidding/claim", post_claim, methods=["POST"])
    app.add_api_route("/api/finance/settlement/status", settlement_status, methods=["GET"])
    app.add_api_route("/api/finance/settlement/confirm", confirm, methods=["POST"])
    app.add_api_route("/api/finance/settlement/export", export, methods=["POST"])
    return app
