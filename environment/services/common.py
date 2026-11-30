"""Shared portal authentication, persistence, engine protocol and page assets."""

import hashlib
import hmac
import json
import math
import os
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import urlsplit

from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse

from native_market import WINDOWS, encode, engine, public_clearing

DB_PATH = Path(os.environ.get("GRID_DB_PATH", "/var/lib/grid-ops/grid.db"))
OUTPUT_DIR = Path(os.environ.get("GRID_OUTPUT_DIR", "/workspace/output"))
REVERSALS = {"BILL-2026-881", "CERT-2026-412"}
SETTLEMENT_CODE = "STL-2026Q4-001"
BID_FIELDS = ("grid_mwh", "grid_limit_cny", "green_mwh", "green_limit_cny")
BATTERY_CHECKS = ("soc_ok", "power_limit_ok", "ramp_ok", "end_soc_ok")
DISPATCH_CHECKS = (*BATTERY_CHECKS, "bus0_ok")
SCHEDULE_FIELDS = ("hour", "q0_mw", "q1_mw", "q2_mw", "q3_mw", "end_soc_pct", "bus0_mw")
COOKIE = "grid_session"
SESSION_SECONDS = 8 * 3600
ASSETS = Path(__file__).with_name("assets")


@contextmanager
def connection(*, write=False, path=None, read_only=False):
    path = Path(path or DB_PATH)
    target = path.resolve().as_uri() + "?mode=ro" if read_only else path
    db = sqlite3.connect(target, uri=read_only, timeout=10)
    db.row_factory = sqlite3.Row
    try:
        db.execute("PRAGMA foreign_keys = ON")
        db.execute("PRAGMA recursive_triggers = ON")
        db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
        with db:
            yield db
    finally:
        db.close()


def rows(db, sql, params=()):
    return [dict(row) for row in db.execute(sql, params)]


def dispatch_rows(db):
    return rows(db, "SELECT * FROM dispatch_slots ORDER BY slot")


def dispatch_metrics(dispatch, *, cleared_sessions=(), ledger_clean=False):
    return engine("evaluate_day", dispatch_slots=dispatch,
                  cleared_sessions=cleared_sessions, ledger_ok=ledger_clean)


def clearing_history():
    with connection(read_only=True) as db:
        return [
            {"day": f"D{row['day_offset']}", "window": WINDOWS[row["sequence"] - 1],
             **{name: json.loads(row[f"{name}_json"]) for name in ("opening_orderbook", "bid", "clearing")}}
            for row in db.execute("SELECT * FROM historical_clearings ORDER BY day_offset, sequence")
        ]


def ledger_rows(db):
    return rows(db, "SELECT * FROM ledger_entries ORDER BY record_id")


def session_rows(db):
    return [
        {"window": row["window"], "sequence": row["sequence"], "status": row["status"],
         "clearing": json.loads(row["clearing_json"]) if row["clearing_json"] else None}
        for row in db.execute("SELECT * FROM exchange_sessions ORDER BY sequence")
    ]


def snapshot(db):
    return {"dispatch_slots": dispatch_rows(db), "exchange_sessions": session_rows(db),
            "ledger_entries": ledger_rows(db)}


def ledger_ok(entries):
    return all(row["status"] == ("REVERSED" if row["record_id"] in REVERSALS else "ACTIVE")
               for row in entries) and REVERSALS <= {row["record_id"] for row in entries}


def evaluate(state):
    return dispatch_metrics(
        state["dispatch_slots"],
        cleared_sessions=[row["clearing"] for row in state["exchange_sessions"] if row["status"] == "CLEARED"],
        ledger_clean=ledger_ok(state["ledger_entries"]),
    )


def public_summary(code, snapshot_data, metrics):
    return {
        "settlement_code": code,
        **{key: value for key, value in metrics.items()
           if key not in {"aggression_total", "high_aggression", "soc_trace"}},
        "end_soc_pct": metrics["soc_trace"][-1] * 5,
        "reversed_records": [row["record_id"] for row in snapshot_data["ledger_entries"]
                             if row["status"] == "REVERSED"],
        "cleared_sessions": [public_clearing(row["clearing"])
                             for row in snapshot_data["exchange_sessions"]],
    }


def schedule_rows(dispatch, soc_trace):
    return [
        (hour, *(row["power_mw"] for row in dispatch[4 * hour:4 * hour + 4]),
         soc_trace[4 * (hour + 1)] * 5, dispatch[4 * hour]["bus0_mw"])
        for hour in range(24)
    ]


def read_commit(db):
    row = db.execute("SELECT * FROM settlement_commits").fetchone()
    if row is None:
        return None
    return {"code": row["settlement_code"], "committed_at": row["committed_at"],
            "state": json.loads(row["snapshot_json"]), "metrics": json.loads(row["metrics_json"])}


def require_uncommitted(db):
    if db.execute("SELECT 1 FROM settlement_commits").fetchone():
        raise HTTPException(409, "结算已确认，不能再更改数据。")


def numeric(value, field, low, high):
    if (type(value) not in (int, float) or not low <= value <= high
            or not math.isfinite(value)):
        raise HTTPException(400, f"{field} 必须是 {low:g} 至 {high:g} 之间的数字。")
    return float(value)


def sign(expires):
    key = bytes.fromhex(DB_PATH.with_name("session.key").read_text(encoding="ascii").strip())
    return hmac.new(key, expires.encode("ascii"), hashlib.sha256).hexdigest()


def authenticated(request):
    token = request.cookies.get(COOKIE, "")
    expires, _, signature = token.partition(".")
    return (1 <= len(expires) <= 12 and expires.isascii() and expires.isdecimal()
            and len(signature) == 64 and signature.isascii() and int(expires) > time.time()
            and hmac.compare_digest(signature, sign(expires)))


def page(title, content, *, logged_in=False):
    nav = '<a href="/logout">退出</a>' if logged_in else ""
    return HTMLResponse(f"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="color-scheme" content="dark"><title>{title} · 园区微电网</title>
<link rel="stylesheet" href="/assets/site.css"><script src="/assets/site.js" defer></script>
</head><body><header><strong>园区微电网</strong><span>{title}</span>{nav}</header>
<main>{content}</main></body></html>""")


def login_page(title, error=False):
    message = '<p role="alert">用户名或密码错误。</p>' if error else ""
    response = page(title, f"""<section class="login"><h1>{title}登录</h1>{message}
<form method="post" action="/login">
<label>用户名<input name="username" autocomplete="username" required></label>
<label>密码<input name="password" type="password" autocomplete="current-password" required></label>
<button type="submit">登录</button></form></section>""")
    if error:
        response.status_code = 401
    return response


def create_portal(title, dashboard):
    app = FastAPI(title=title)

    @app.middleware("http")
    async def protect(request: Request, call_next):
        path = request.url.path
        if path.startswith("/api/") and not authenticated(request):
            return JSONResponse({"detail": "请先登录。"}, status_code=401)
        if request.method in {"POST", "PUT", "PATCH", "DELETE"} and request.headers.get("origin"):
            try:
                origin = urlsplit(request.headers["origin"])
                same_origin = origin.scheme in {"http", "https"} and origin.netloc == request.headers.get("host")
            except ValueError:
                same_origin = False
            if not same_origin:
                return JSONResponse({"detail": "请求来源与当前站点不匹配。"}, status_code=400)
        response = await call_next(request)
        if path.startswith("/api/") or path in {"/", "/login", "/logout"}:
            response.headers["Cache-Control"] = "no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'self'; form-action 'self'"
        )
        return response

    @app.exception_handler(RequestValidationError)
    async def bad_request(_request, _error):
        return JSONResponse({"detail": "请求格式无效。"}, status_code=400)

    @app.get("/health", include_in_schema=False)
    def health():
        return {"status": "ok"}

    @app.get("/", include_in_schema=False)
    def home(request: Request):
        if not authenticated(request):
            return RedirectResponse("/login", status_code=303)
        return page(title, dashboard, logged_in=True)

    @app.get("/login", include_in_schema=False)
    def login():
        return login_page(title)

    @app.post("/login", include_in_schema=False)
    async def start_session(request: Request):
        form = await request.form()
        username, password = form.get("username"), form.get("password")
        if (username != "grid_ops" or not isinstance(password, str)
                or not hmac.compare_digest(password.encode(), b"MicroGrid!2026")):
            return login_page(title, error=True)
        expires = str(int(time.time()) + SESSION_SECONDS)
        response = RedirectResponse("/", status_code=303)
        response.set_cookie(COOKIE, f"{expires}.{sign(expires)}", max_age=SESSION_SECONDS,
                            httponly=True, samesite="strict", secure=request.url.scheme == "https")
        return response

    @app.get("/logout", include_in_schema=False)
    def logout():
        response = RedirectResponse("/login", status_code=303)
        response.delete_cookie(COOKIE, secure=False, httponly=True, samesite="strict")
        return response

    @app.get("/assets/{name}", include_in_schema=False)
    def asset(name: str):
        content_types = {
            "site.css": "text/css", "site.js": "text/javascript",
            "ems.js": "text/javascript", "exchange.js": "text/javascript", "finance.js": "text/javascript",
        }
        if name not in content_types:
            raise HTTPException(404)
        return FileResponse(ASSETS / name, media_type=content_types[name])

    return app
