"""Shared FastAPI setup and minimal server-rendered page shell."""
from html import escape
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles

import clinic_store as store


def app_for(title, module, content):
    app = FastAPI(title=title)
    app.mount("/static", StaticFiles(directory=Path(__file__).with_name("static")), name="static")

    @app.get("/health")
    def health():
        with store.transaction() as db:
            store.state(db)
        return {"status": "ok"}

    @app.get("/", response_class=HTMLResponse, include_in_schema=False)
    def home():
        return f"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{escape(title)} · 心脑代谢中心</title>
<link rel="stylesheet" href="/static/clinic.css">
<script type="module" src="/static/{module}.js"></script>
</head><body>
<header class="mast"><div class="frame mast-inner">
<a class="brand" href="/"><span class="brand-mark" aria-hidden="true">+</span>心脑代谢中心</a>
<nav aria-label="业务入口">
<a href="http://127.0.0.1:8081">医患服务</a>
<a href="http://127.0.0.1:8082">HIS 排班</a>
<a href="http://127.0.0.1:8083">医务核验</a>
</nav></div></header>
<main class="frame"><h1>{escape(title)}</h1>{content}
<p id="feedback" role="status" aria-live="polite"></p>
</main></body></html>"""

    return app
