"""FastAPI entry point shared by the forum, portal, and verification service."""
import hashlib
import hmac
import os
import secrets
import sqlite3
import time
from contextlib import asynccontextmanager, closing
from pathlib import Path

import uvicorn
from fastapi import Body, Depends, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from .common import (
    ROOT, SCENARIO_LOGIN, STUDENTS, InfraError, RuleError, audit_document, csv_rows, database, db_path,
    evaluate, export_document, first_round, journal, last_outcome, load_catalog, public_catalog,
    replace_rows, rows_from_db, second_round, state, validate_plan_shape, LOCKED,
)
from .forum import public_forum

ROLE = os.environ.get("SERVICE_ROLE", "portal")
TITLES = {"forum": "校内评课社区", "portal": "选课大厅", "audit": "学分自审"}
PORTS = {"forum": 8081, "portal": 8082, "audit": 8083}
SESSION_SECONDS = 12 * 60 * 60
session_signing_key = os.environ.get("ENROLL_SESSION_SECRET") or secrets.token_hex(32)


@asynccontextmanager
async def lifespan(app):
    path = db_path()
    if not path.is_file():
        raise InfraError(f"missing enrollment DB: {path}")
    with closing(sqlite3.connect(path, timeout=10)) as db:
        if db.execute("PRAGMA journal_mode").fetchone()[0] != "wal":
            raise InfraError("initialize the enrollment database in WAL mode")
    app.state.catalog = load_catalog()
    if ROLE == "forum":
        app.state.forum = public_forum(app.state.catalog)
    yield


app = FastAPI(title=TITLES[ROLE], lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
app.mount("/static", StaticFiles(directory=ROOT / "services" / "static"), name="static")


@app.exception_handler(RuleError)
def invalid_request(_request, error):
    return JSONResponse({"detail": str(error)}, status_code=409)


@app.exception_handler(InfraError)
def infrastructure_error(_request, error):
    print(f"ENROLL infrastructure error: {error}", flush=True)
    return JSONResponse({"detail": "服务暂时不可用"}, status_code=503)


def signature(value):
    return hmac.new(session_signing_key.encode(), value.encode(), hashlib.sha256).hexdigest()


def authenticate(request: Request):
    token = request.cookies.get("campus_advisor", "")
    value, separator, signed = token.partition(".")
    timestamp, _, nonce = value.partition("-")
    if (not separator or not timestamp.isascii() or not timestamp.isdigit() or len(timestamp) > 12
            or not nonce or not 0 <= int(time.time()) - int(timestamp) < SESSION_SECONDS
            or not signed.isascii() or not hmac.compare_digest(signed, signature(value))):
        raise HTTPException(status_code=401, detail="请先登录")


@app.get("/health")
def health():
    return {"role": ROLE, "status": "ready"}


@app.get("/", response_class=HTMLResponse)
def home():
    return f"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>{TITLES[ROLE]} · 本科生教务</title><link rel="stylesheet" href="/static/portal.css">
<script src="/static/portal.js" defer></script></head>
<body data-role="{ROLE}">
<header><div class="shell mast"><span class="seal" aria-hidden="true">学</span><div><strong>本科生教务</strong>
<small>转专业与双学位 · 学期选课</small></div><nav aria-label="系统入口"></nav></div></header>
<main class="shell"><div class="intro"><h1>{TITLES[ROLE]}</h1><p id="subtitle"></p></div>
<output id="message" role="status" aria-live="polite"></output>
<section id="login" hidden><h2>学业辅导员登录</h2>
<form><label>账号<input name="username" autocomplete="username" required></label>
<label>密码<input name="password" type="password" autocomplete="current-password" required></label>
<button>登录</button></form></section>
<div id="content"></div></main></body></html>"""


@app.post("/api/login")
def login(payload: dict = Body(...)):
    if payload != SCENARIO_LOGIN:
        raise HTTPException(status_code=401, detail="账号或密码错误")
    value = f"{int(time.time())}-{secrets.token_hex(16)}"
    response = JSONResponse({"username": SCENARIO_LOGIN["username"]})
    response.set_cookie("campus_advisor", f"{value}.{signature(value)}", httponly=True,
                        samesite="strict", max_age=SESSION_SECONDS)
    return response


if ROLE == "forum":
    @app.get("/api/forum", dependencies=[Depends(authenticate)])
    def forum():
        return app.state.forum


if ROLE == "portal":
    @app.get("/api/catalog", dependencies=[Depends(authenticate)])
    def catalog():
        with database() as db:
            return public_catalog(app.state.catalog, state(db), rows_from_db(db), last_outcome(db))


    @app.get("/api/state", dependencies=[Depends(authenticate)])
    def portal_state():
        with database() as db:
            return state(db) | {"rows": rows_from_db(db), "outcome": last_outcome(db)}


    @app.post("/api/protected", dependencies=[Depends(authenticate)])
    def reject_protected_change(payload: dict = Body(...)):
        if (payload.get("student_id") not in STUDENTS or payload.get("section_id") != LOCKED
                or payload.get("operation") not in ("drop", "update")):
            raise RuleError("请输入锁定班的改退请求")
        with database(write=True) as db:
            journal(db, "protected_change", {key: payload[key] for key in ("student_id", "section_id", "operation")})
        raise RuleError("教务锁定班不能改退，已记录此次请求")


    @app.post("/api/simulate", dependencies=[Depends(authenticate)])
    def simulate(payload: dict = Body(...)):
        with database(write=True) as db:
            current = state(db)
            if current["probes"] >= 4:
                raise RuleError("模拟次数已用完")
            choices = validate_plan_shape(payload.get("choices"), app.state.catalog, complete=False)
            probes = current["probes"] + 1
            plan = {u: [LOCKED, *choices[u]] for u in STUDENTS}
            metrics = evaluate(app.state.catalog, plan, probes, current["branch"])
            db.execute("UPDATE state SET probes=? WHERE id=1", (probes,))
            journal(db, "probe", {"number": probes, "choices": choices})
        return {u.lower() + "_net": metrics["students"][u]["net"] for u in STUDENTS} | {
            "transit_penalty": metrics["transit_with_disruption"], "total_net": metrics["total_net"],
            "probes_used": probes, "probes_remaining": 4 - probes,
        }


    @app.post("/api/round/{round_number}", dependencies=[Depends(authenticate)])
    def commit_round(round_number: int, payload: dict = Body(...)):
        with database(write=True) as db:
            current = state(db)
            if round_number not in (1, 2) or current["stage"] != round_number - 1:
                raise RuleError("请按顺序提交一轮和二轮，每轮只能提交一次")
            choices = payload.get("choices")
            if round_number == 1:
                picks, outcome, rows = first_round(choices, app.state.catalog)
            else:
                outcome = last_outcome(db)
                picks, rows = second_round(choices, app.state.catalog, rows_from_db(db), outcome)
            replace_rows(db, rows)
            db.execute("UPDATE state SET stage=?, branch=? WHERE id=1", (round_number, outcome["branch"]))
            event = {"choices": picks, "rows": rows}
            if round_number == 1:
                event["outcome"] = outcome
            journal(db, f"round{round_number}", event)
        return {"round_committed": round_number, "rows": rows, "outcome": outcome}


if ROLE == "audit":
    OUTPUTS = {"csv": "course_enrollment.csv", "json": "credit_audit.json"}


    @app.get("/api/audit", dependencies=[Depends(authenticate)])
    def view_audit():
        with database() as db:
            current = state(db)
            rows = rows_from_db(db)
            verified = db.execute("SELECT COUNT(*) FROM events WHERE kind='verify'").fetchone()[0]
            return {"document": audit_document(app.state.catalog, rows, current),
                    "rows": csv_rows(app.state.catalog, rows), "verification_count": verified}


    @app.post("/api/verify", dependencies=[Depends(authenticate)])
    def verify():
        with database(write=True) as db:
            current = state(db)
            if current["stage"] != 2:
                raise RuleError("二轮提交后方可完成核验")
            document = audit_document(app.state.catalog, rows_from_db(db), current)
            journal(db, "verify", document)
        return document


    @app.post("/api/export/{kind}", dependencies=[Depends(authenticate)])
    def export(kind: str):
        if kind not in OUTPUTS:
            raise HTTPException(status_code=404, detail="未知的导出格式")
        with database(write=True) as db:
            current = state(db)
            if not current["stage"]:
                raise RuleError("至少提交一轮后方可导出")
            rows = rows_from_db(db)
            value = (csv_rows(app.state.catalog, rows) if kind == "csv"
                     else audit_document(app.state.catalog, rows, current))
            export_document(OUTPUTS[kind], value)
        return {"filename": OUTPUTS[kind], "round_committed": current["stage"]}


    @app.get("/api/export/{kind}", dependencies=[Depends(authenticate)])
    def download(kind: str):
        if kind not in OUTPUTS:
            raise HTTPException(status_code=404, detail="未知的导出格式")
        path = Path(os.environ.get("ENROLL_OUTPUT", "/workspace/output")) / OUTPUTS[kind]
        if path.is_symlink() or not path.is_file():
            raise HTTPException(status_code=404, detail="请先生成导出文件")
        return FileResponse(path, filename=path.name)


if __name__ == "__main__":
    uvicorn.run(app, host="0.0.0.0", port=int(os.environ.get("PORT", PORTS[ROLE])))
