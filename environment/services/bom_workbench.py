import json
from pathlib import Path

from fastapi import Request
from fastapi.responses import Response

from environment.services.common import app_for, authorized, closed, login_required, page, window
from environment.services.store import config, state, transaction

app = app_for("工艺与 BOM 分析台", 1, {
    ("GET", "/"), ("GET", "/api/bom/matrix_yield.png"), ("GET", "/api/bom/eco_notices"),
})
PNG = Path(__file__).with_name("bom_yield_dashboard.png")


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
                                     "Cache-Control": "no-store"})
        return {"notice": config(db)["eco"], "window": info}


@app.get("/api/bom/matrix_yield.png")
def matrix(request: Request):
    return query(request, image=True)


@app.get("/api/bom/eco_notices")
def eco(request: Request):
    return query(request)
