"""Authentication, clocks and shared API responses."""

import json
import math
import os
import secrets
import sqlite3
import time
from contextlib import closing
from hmac import compare_digest
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, JSONResponse

from environment.services.store import db_path, state, transaction

COOKIE = "smt_session"
USERNAME = "pmc_ops"
PASSWORD = os.environ["SMT_PORTAL_PASSWORD"]
MAX_STRIKES = 3
LIMITS = {"queries": 15, "confirms": 2, "exports": 3}


def ttl(phase):
    key, default = ("SESSION", 2400) if phase == 0 else (f"PHASE{phase}", (600, 1200, 600)[phase - 1])
    return int(os.environ.get(f"{key}_TTL_SEC", default))


def window(row, phase=0, quota=None):
    now = time.time()
    start_key = "session_started_at" if phase == 0 else f"phase{phase}_started_at"
    start = row[start_key]
    global_end = row["session_started_at"] + ttl(0) if row["session_started_at"] is not None else None
    end = start + ttl(phase) if start is not None else None
    if global_end is not None and now >= global_end:
        reason = "全局会话已关闭，操作时间已结束。"
    elif end is not None and now >= end:
        reason = f"阶段 {phase} 已关闭，操作时间已结束。"
    elif phase in (2, 3) and row["strikes"] >= MAX_STRIKES:
        reason = "采购已锁定，违规次数达到上限。"
    elif quota and row[quota] >= LIMITS[quota]:
        reason = "该操作次数已用完。"
    else:
        reason = None
    return {"phase": phase, "started_at": start, "deadline_at": end,
            "global_deadline_at": global_end, "closed": reason is not None, "reason": reason,
            "remaining_queries": LIMITS["queries"] - row["queries"],
            "remaining_confirms": LIMITS["confirms"] - row["confirms"],
            "remaining_exports": LIMITS["exports"] - row["exports"],
            "strikes": row["strikes"], "max_strikes": MAX_STRIKES}


def clock(info):
    now = time.time()
    global_end = info["global_deadline_at"]
    global_remaining = ttl(0) if global_end is None else max(0, math.ceil(global_end - now))
    phase_end = info["deadline_at"] if info["phase"] else None
    phase_remaining = None if phase_end is None else max(0, math.ceil(phase_end - now))

    def display(seconds):
        return "--m--s" if seconds is None else f"{seconds // 60:02}m{seconds % 60:02}s"

    return {
        "global_remaining_sec": global_remaining, "phase": info["phase"],
        "phase_remaining_sec": phase_remaining,
        "warning": f"全局剩余 {display(global_remaining)}，当前阶段剩余 {display(phase_remaining)}；"
                   "超时将永久返回 410 Gone，请保持紧凑节奏逐步交互",
    }


def clock_snapshot(phase, health=False):
    uri = db_path().resolve().as_uri() + "?mode=ro"
    if health:
        # An immutable read uses the last checkpoint without creating WAL sidecars.
        uri += "&immutable=1"
    try:
        with closing(sqlite3.connect(uri, uri=True)) as db:
            db.row_factory = sqlite3.Row
            return clock(window(state(db), phase))
    except sqlite3.OperationalError:
        if not health:
            raise
        return clock({"phase": 0, "global_deadline_at": None, "deadline_at": None})


def touch(db, row, phase):
    key = f"phase{phase}_started_at"
    if row[key] is None and not window(row, phase)["closed"]:
        row[key] = time.time()
        db.execute(f"UPDATE session_state SET {key}=? WHERE id=1", (row[key],))


def authorized(request, row):
    value = request.cookies.get(COOKIE)
    return bool(value and row["token"] and compare_digest(value, row["token"]))


def error(message, status, info=None):
    body = {"error": message}
    if info is not None:
        body["window"] = info
    return JSONResponse(body, status_code=status)


def closed(info):
    return error(info["reason"], 410, info)


def login_required(row):
    return error("请使用 PMC 账号登录。", 401, window(row))


async def body(request):
    try:
        value = await request.json()
        return value if isinstance(value, dict) else {}
    except (ValueError, UnicodeError):
        return {}


def app_for(title, phase, start_routes):
    app = FastAPI(title=title)

    @app.middleware("http")
    async def global_clock(request, call_next):
        health = request.url.path == "/health"
        if not health:
            with transaction() as db:
                db.execute("UPDATE session_state SET session_started_at=? WHERE session_started_at IS NULL",
                           (time.time(),))
                if (request.method, request.url.path) in start_routes:
                    row = state(db)
                    if authorized(request, row) and (phase != 3 or row["current_window"] == 5):
                        touch(db, row, phase)
        response = await call_next(request)
        if response.headers.get("content-type", "").split(";", 1)[0] != "application/json":
            return response
        payload = json.loads(b"".join([chunk async for chunk in response.body_iterator]))
        info = payload.get("window")
        if "phases" in payload:
            info = payload["phases"][phase - 1]
        payload["clock"] = clock(info) if info else clock_snapshot(0 if health else phase, health)
        timed = JSONResponse(payload, status_code=response.status_code, background=response.background)
        timed.raw_headers.extend((key, value) for key, value in response.raw_headers
                                 if key not in (b"content-length", b"content-type"))
        return timed

    @app.get("/health", include_in_schema=False)
    def health():
        return {"status": "ok"}

    @app.post("/api/login")
    async def login(request: Request):
        if request.headers.get("content-type", "").startswith("application/x-www-form-urlencoded"):
            values = await request.form()
        else:
            values = await body(request)
        if values.get("username") != USERNAME or values.get("password") != PASSWORD:
            with transaction() as db:
                return error("账号或密码错误。", 401, window(state(db)))
        with transaction() as db:
            row = state(db)
            token = row["token"] or secrets.token_urlsafe(32)
            db.execute("UPDATE session_state SET token=? WHERE id=1", (token,))
            response = JSONResponse({"authenticated": True, "window": window(row)})
            response.set_cookie(COOKIE, token, httponly=True, samesite="lax", path="/")
            return response

    @app.get("/api/session/status")
    def status(request: Request):
        with transaction() as db:
            row = state(db)
            return {"authenticated": authorized(request, row), "window": window(row),
                    "phases": [window(row, stage) for stage in (1, 2, 3)],
                    "current_window": row["current_window"], "confirmed": row["confirmed"] is not None}

    return app


def page(request, phase):
    with transaction() as db:
        row = state(db)
        signed_in = authorized(request, row)
        info = window(row, phase)
        data = {"phase": phase, "authenticated": signed_in, "window": info, "clock": clock(info)}
    template = Path(__file__).with_name("portal.html").read_text(encoding="utf-8")
    return HTMLResponse(template.replace("/*PORTAL_BOOT*/", json.dumps(data, ensure_ascii=False)))
