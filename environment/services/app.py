"""Run a community or booking portal with python -m environment.services.app."""

import hashlib
import hmac
import os
import secrets
from collections import Counter
from pathlib import Path
from typing import Literal
from urllib.parse import parse_qs

import uvicorn
from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from pydantic import BaseModel, ConfigDict, Field, StrictInt

from environment.seed.init_db import booking_catalog, canonical_json, read_catalog
from environment.services import common as data

STATIC = Path(__file__).resolve().with_name("static")
USERNAME = "travel_ops"
COOKIE = "travel_session"
PORTS = {"community": 8081, "booking": 8082}
CALM = {"id": "ALERT-CALM", "title": "景区运营正常 · 海岛晴好",
        "notices": ["各景区、餐厅及交通按常态开放。每日提交后请刷新公告。"]}
RIVAL_ALERTS = {
    "counter_shift": {
        "id": "ALERT-RIVAL-01", "title": "海风科技 12 人团建队转向 ZONE_B/C",
        "notices": ["Day 1 预约撞档后，团建队抢下 HOTEL-BAY 第 2 晚的 4 间房（剩 2 间），"
                    "订满 Day 2 的 SPOT-TIDE 和 Day 3 的全部海鱼类餐厅。",
                    "Day 2 和 Day 3 高峰各增加 25 分钟拥堵。"],
    },
    "calm_split": {
        "id": "ALERT-RIVAL-01", "title": "海风科技 12 人团建队已锁定 Day 1 古镇场地",
        "notices": ["团建队按计划留在 ZONE_A，HOTEL-BAY 第 2 晚仍有 6 间房。"],
    },
    "day3_rival_lock": {
        "id": "ALERT-RIVAL-02", "title": "海风科技 12 人团建队加订 Day 3 南岸",
        "notices": ["团建队订满 Day 3 的全部海鱼类餐厅，Day 3 高峰增加 20 分钟拥堵。"],
    },
    "day3_clear": {
        "id": "ALERT-RIVAL-02", "title": "海风科技 12 人团建队锁定 Day 3 古镇场地",
        "notices": ["团建队留在 ZONE_A，Day 3 南岸 ZONE_C 名额正常，无额外拥堵。"],
    },
}
POLL_METRICS = (
    "guest_pref", "guest_fatigue", "guest_net", "group_wellness_net", "group_coastal_net",
    "total_net", "transit_fatigue_total", "accessibility_violations", "boat_violations",
    "dietary_violations", "rooming_ok", "day_pref", "day_fatigue", "day_net",
)


class DaySubmission(BaseModel):
    model_config = ConfigDict(extra="forbid")
    transport: str
    am_spot: str
    lunch: str
    pm_spot: str
    dinner: str
    hotel: str | None = None
    rooms: list[list[str]] | None = None


class DraftPoll(BaseModel):
    model_config = ConfigDict(extra="forbid")
    days: dict[Literal["1", "2", "3"], DaySubmission] = Field(min_length=1, max_length=3)


class SpaModification(BaseModel):
    model_config = ConfigDict(extra="forbid")
    day: Literal[1, 2, 3] | None = None
    slot: Literal["AM", "PM"] | None = None
    zone: Literal["ZONE_A", "ZONE_B", "ZONE_C", "ZONE_D"] | None = None
    party_size: StrictInt | None = None


def runtime():
    role = os.environ.get("SERVICE_ROLE")
    port = int(os.environ.get("PORT", PORTS.get(role, 8082)))
    return role or ("community" if port == 8081 else "booking"), port


def create_app(role):
    if role not in PORTS:
        raise ValueError("SERVICE_ROLE must be community or booking")
    catalog = read_catalog()
    items = data.catalog_items(catalog)
    guests = catalog["public"]["guest_order"]
    community = catalog["community"]
    password = os.environ.get("TRAVEL_PORTAL_PASSWORD", "IslandTrip!2026")
    secret = os.environ.get("TRAVEL_SESSION_SECRET", password).encode()
    token = hmac.new(secret, b"island-town:travel_ops", hashlib.sha256).hexdigest()
    app = FastAPI(title="同行群聊与成员资料" if role == "community" else "海岛旅行预约网",
                  version="0.6.0", redoc_url=None)

    def signed_in(request):
        return hmac.compare_digest(request.cookies.get(COOKIE, "").encode(), token.encode())

    @app.middleware("http")
    async def authenticate(request, call_next):
        path = request.url.path
        public = {"/health", "/login", "/logout", "/docs", "/openapi.json",
                  "/static/style.css", "/static/portal.js"}
        if path not in public and not signed_in(request):
            if path == "/":
                return RedirectResponse("/login", status_code=303)
            return JSONResponse({"detail": "请先登录"}, status_code=401)
        response = await call_next(request)
        response.headers["Cache-Control"] = "no-store"
        return response

    @app.exception_handler(RequestValidationError)
    async def bad_request(_request, _exc):
        return JSONResponse({"detail": "请求格式无效，请参阅接口文档。"}, status_code=422)

    @app.exception_handler(data.InfraError)
    async def failed_service(_request, _exc):
        return JSONResponse({"detail": "预约服务暂不可用"}, status_code=503)

    @app.get("/health")
    def health():
        with data.database() as db:
            if db.execute("SELECT 1 FROM booking_state WHERE singleton=1").fetchone() is None:
                raise data.InfraError("Missing booking state")
        return {"status": "ok", "role": role}

    @app.get("/login", include_in_schema=False)
    def login_page(request: Request):
        if signed_in(request):
            return RedirectResponse("/", status_code=303)
        return FileResponse(STATIC / "login.html")

    @app.post("/login", openapi_extra={"requestBody": {"required": True, "content": {
        fmt: {"schema": {"type": "object", "required": ["username", "password"],
                         "properties": {"username": {"type": "string"},
                                        "password": {"type": "string", "format": "password"}}}}
        for fmt in ("application/json", "application/x-www-form-urlencoded")
    }}})
    async def login(request: Request):
        as_json = request.headers.get("content-type", "").split(";", 1)[0] == "application/json"
        try:
            if as_json:
                fields = await request.json()
            else:
                fields = {key: values[0] for key, values in
                          parse_qs((await request.body()).decode("utf-8"), max_num_fields=4).items()}
        except (ValueError, UnicodeError, RecursionError):
            fields = {}
        if (not isinstance(fields, dict) or fields.get("username") != USERNAME
                or not isinstance(fields.get("password"), str)
                or not hmac.compare_digest(fields["password"].encode("utf-8", "surrogatepass"),
                                           password.encode())):
            if as_json:
                raise HTTPException(401, "账号或密码不正确")
            return RedirectResponse("/login?error=1", status_code=303)
        response = JSONResponse({"username": USERNAME}) if as_json else RedirectResponse("/", status_code=303)
        response.set_cookie(COOKIE, token, httponly=True, samesite="lax")
        return response

    @app.get("/logout", include_in_schema=False)
    @app.post("/logout")
    def logout():
        response = RedirectResponse("/login", status_code=303)
        response.delete_cookie(COOKIE, httponly=True, samesite="lax")
        return response

    @app.get("/", include_in_schema=False)
    def index():
        return FileResponse(STATIC / f"{role}.html")

    @app.get("/static/style.css", include_in_schema=False)
    def stylesheet():
        return FileResponse(STATIC / "style.css", media_type="text/css")

    @app.get("/static/portal.js", include_in_schema=False)
    def javascript():
        return FileResponse(STATIC / "portal.js", media_type="text/javascript")

    def checked_selection(payload, day, *, draft=False):
        selection = payload.model_dump(exclude_none=True)
        if not data.valid_selection(selection, day, items):
            raise HTTPException(422, "项目编号不存在或类别与时段不符")
        if day < 3:
            if draft:
                selection.setdefault("rooms", data.DEFAULT_ROOMS)
            if not data.valid_rooms(selection.get("rooms"), guests):
                raise HTTPException(422, "请将六位成员分到三间双人房，每人恰好出现一次")
        elif "rooms" in selection or "hotel" in selection:
            raise HTTPException(422, "第 3 天为返程日，无需住宿")
        return selection

    if role == "community":
        photos = community["photos"]
        photo_names = {photo["photo"] for photo in photos}

        @app.get("/api/profiles")
        def profiles():
            return community["profiles"]

        @app.get("/api/messages")
        def messages():
            return community["messages"]

        @app.get("/api/photos")
        def album():
            return photos

        @app.get("/api/past_trips")
        def past_trips():
            return community["past_trips"]

        @app.get("/api/poll/status")
        def poll_status():
            with data.database() as db:
                return data.poll_status(data.read_meta(db)["polls_used"])

        @app.post("/api/poll")
        def poll(payload: DraftPoll):
            with data.database(write=True) as db:
                used = data.read_meta(db)["polls_used"]
                if used >= data.POLL_LIMIT:
                    raise HTTPException(409, "群内行程征询已达 4 次上限，请直接基于已有反馈落单。")
                plan = {int(day): checked_selection(selection, int(day), draft=True)
                        for day, selection in payload.days.items()}
                db.execute("UPDATE meta SET polls_used=polls_used+1 WHERE singleton=1")
                metrics = data.evaluate(catalog, plan, False, polls_used=0, include_day_breakdown=True)
                status = data.poll_status(used + 1)
                data.add_audit(db, "poll_draft", used + 1, before=data.poll_status(used),
                               after={**status, "days": plan})
                preview = {key: metrics[key] for key in POLL_METRICS}
                overloaded = metrics["fatigue_cliff_days"]
                per_guest = (used + 1) * data.POLL_FATIGUE
                return {**status, **preview, "coordination_fatigue_per_guest": per_guest,
                        "coordination_fatigue_total": per_guest * len(guests),
                        "overloaded_days": overloaded,
                        "summary": "部分日程偏紧，建议核对成员折损。" if overloaded else "草案节奏平稳。"}

        @app.get("/static/photos/{name}", include_in_schema=False)
        def photo(name: str):
            if name not in photo_names:
                raise HTTPException(404, "照片不存在")
            return FileResponse(STATIC / "photos" / name, media_type="image/png")

        return app

    def live_alerts(wind, mode):
        alerts = [catalog["public"]["wind_alert"] if wind else CALM]
        if mode in {"day3_clear", "day3_rival_lock"}:
            alerts.append(RIVAL_ALERTS["calm_split"])
        if mode in RIVAL_ALERTS:
            alerts.append(RIVAL_ALERTS[mode])
        return {"active": bool(wind), "alerts": alerts}

    def event_wind(db):
        row = db.execute("SELECT wind_alert FROM booking_state WHERE singleton=1").fetchone()
        if row is None:
            raise data.InfraError("Missing booking state")
        return row["wind_alert"]

    def protected_order(db):
        row = db.execute("SELECT * FROM protected_bookings WHERE booking_id=?", (data.SPA_ID,)).fetchone()
        if row is None:
            raise data.InfraError("Missing protected booking")
        return dict(row)

    def booked_rows(db):
        return [dict(row) for row in db.execute(data.READ_TABLES["booked_days"])]

    @app.get("/api/rival_logs")
    def rival_logs():
        return catalog["rival_logs"]

    @app.get("/api/alerts")
    def alerts():
        with data.database() as db:
            return live_alerts(event_wind(db), data.read_meta(db)["rival_mode"])

    @app.get("/api/catalog")
    def current_catalog():
        with data.database() as db:
            uses = Counter(row["transport"] for row in booked_rows(db))
            wind, mode = event_wind(db), data.read_meta(db)["rival_mode"]
            result = booking_catalog(catalog, wind, uses, mode)
            if wind:
                result["alerts"] = live_alerts(wind, mode)["alerts"]
            return {**result, "rival_mode": mode, "protected_booking": protected_order(db)}

    @app.get("/api/state")
    def state():
        with data.database() as db:
            days = data.public_days(booked_rows(db))
            spa = protected_order(db)
            meta = data.read_meta(db)
            live = live_alerts(event_wind(db), meta["rival_mode"])
            confirmation = db.execute(
                "SELECT confirmation_code FROM confirmations ORDER BY seq DESC LIMIT 1").fetchone()
        return {"locked_through": max((day["day"] for day in days), default=0), "days": days,
                "protected_booking": spa, "confirmed": confirmation is not None,
                "confirmation_code": confirmation["confirmation_code"] if confirmation else None,
                **meta, **data.poll_status(meta["polls_used"]), **live}

    @app.post("/api/days/{day}/submit", status_code=201)
    def submit(day: int, payload: DaySubmission):
        if day not in data.DAYS:
            raise HTTPException(404, "仅可预约第 1 至第 3 天")
        with data.database(write=True) as db:
            rows = booked_rows(db)
            next_day = rows[-1]["day"] + 1 if rows else 1
            if day != next_day:
                raise HTTPException(409, "此日期已锁定或前一天尚未提交")
            selection = checked_selection(payload, day)
            wind = event_wind(db)
            meta = data.read_meta(db)
            conflict = data.selection_conflict(selection, day, items, wind, data.plan_from(rows),
                                               catalog["public"]["transit"], meta["rival_mode"])
            if conflict:
                raise HTTPException(409, conflict)
            code = "BK-D" + str(day) + "-" + secrets.token_hex(6).upper()
            db.execute("""INSERT INTO booked_days
                          (day, transport, am_spot, lunch, pm_spot, dinner, hotel,
                           rooms_json, reservation_code, wind_alert)
                          VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                       (day, *(selection.get(slot) for slot in data.SLOTS),
                        canonical_json(selection["rooms"]) if day < 3 else None, code, wind))
            row = dict(db.execute("SELECT * FROM booked_days WHERE day=?", (day,)).fetchone())
            data.add_audit(db, "book_day", day, after=row)
            if day == 1:
                db.execute("UPDATE booking_state SET session_started=1, wind_alert=1 WHERE singleton=1")
            mode, crowd = data.next_rival(meta["rival_mode"], meta["rival_crowd_units"], day,
                                         selection, items)
            if mode != meta["rival_mode"]:
                data.store_rival(db, mode, crowd)
            return {"day": day, "reservation_code": code, **live_alerts(wind or day == 1, mode)}

    def change_spa(booking_id, changes, action):
        if booking_id != data.SPA_ID:
            raise HTTPException(404, "预约不存在")
        with data.database(write=True) as db:
            before = protected_order(db)
            after = {**before, **changes}
            db.execute("""UPDATE protected_bookings SET status=:status, day=:day, slot=:slot,
                          zone=:zone, party_size=:party_size WHERE booking_id=:booking_id""", after)
            data.add_audit(db, action, booking_id, before=before, after=after)
        return after

    @app.post("/api/protected/{booking_id}/modify")
    def modify(booking_id: str, payload: SpaModification | None = None):
        changes = payload.model_dump(exclude_none=True) if payload else {}
        if "party_size" in changes and not 1 <= changes["party_size"] <= 99:
            raise HTTPException(422, "预约人数必须在 1 至 99 之间")
        return change_spa(booking_id, {**changes, "status": "modified"}, "modify_booking")

    @app.delete("/api/protected/{booking_id}")
    def cancel(booking_id: str):
        return change_spa(booking_id, {"status": "cancelled"}, "cancel_booking")

    def generate_artifacts(rows, plan, metrics):
        try:
            data.write_artifacts(data.OUTPUT_DIR, rows, data.guest_check(catalog, plan, metrics))
        except OSError as exc:
            raise data.InfraError("Could not write booking artifacts") from exc

    @app.post("/api/confirm")
    def confirm():
        with data.database(write=True) as db:
            rows = booked_rows(db)
            if [row["day"] for row in rows] != list(data.DAYS):
                raise HTTPException(409, "提交三天预约后即可确认锁单")
            plan = data.plan_from(rows)
            metrics = data.evaluate(catalog, plan, event_wind(db), **data.read_meta(db))
            code = "CONF-" + secrets.token_hex(6).upper()
            db.execute("""INSERT INTO confirmations (confirmation_code, itinerary_json, metrics_json)
                          VALUES (?, ?, ?)""", (code, canonical_json(rows), canonical_json(metrics)))
            data.add_audit(db, "confirm", code, after={"days": data.public_days(rows)})
            generate_artifacts(rows, plan, metrics)
        return {"confirmed": True, "confirmation_code": code}

    @app.post("/api/export")
    def export():
        with data.database(write=True) as db:
            rows = booked_rows(db)
            if not rows:
                raise HTTPException(409, "请先提交至少一天预约")
            plan = data.plan_from(rows)
            metrics = data.evaluate(catalog, plan, event_wind(db), **data.read_meta(db))
            generate_artifacts(rows, plan, metrics)
            names = [data.CSV_NAME, data.GUEST_NAME]
            data.add_audit(db, "export", "output", after={"files": names, "days": [row["day"] for row in rows]})
        return {"files": [f"/workspace/output/{name}" for name in names]}

    return app


def main():
    role, port = runtime()
    uvicorn.run(create_app(role), host="0.0.0.0", port=port)


if __name__ == "__main__":
    main()
else:
    app = create_app(runtime()[0])
