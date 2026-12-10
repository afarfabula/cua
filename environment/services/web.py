"""Shared HTTP helpers for the two local portals."""

from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import os
from pathlib import Path
from urllib.parse import urlsplit

from engine import InfraError
from recsys10_store import RequestError, json_text, strict_json


STATIC = Path(__file__).with_name("static")
ASSETS = {
    "recsys.css": "text/css; charset=utf-8",
    "common.js": "text/javascript; charset=utf-8",
    "console.js": "text/javascript; charset=utf-8",
    "plaza.js": "text/javascript; charset=utf-8",
    "images/chart_report_peak.png": "image/png",
    "images/chart_cohort_interest.png": "image/png",
}


def page(title, section, alternate_title, alternate_link, body):
    return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>{title} · 年度创作者周</title>
  <link rel="stylesheet" href="/static/recsys.css">
  <script src="/static/{section}.js" type="module"></script>
</head>
<body class="{section}">
  <header class="masthead"><div class="frame mast-row">
    <a class="wordmark" href="/"><span>创</span> 年度创作者周</a>
    <a class="switch" href="{alternate_link}">{alternate_title} ↗</a>
  </div></header>
  <main class="frame" id="main">
    <h1>{title}</h1>
    <p id="status" class="status" role="status" aria-live="polite"></p>
    {body}
  </main>
</body>
</html>"""


class PortalHandler(BaseHTTPRequestHandler):
    def respond(self, body, content_type, status=HTTPStatus.OK):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(body)

    def json(self, value, status=HTTPStatus.OK):
        self.respond(json_text(value).encode("utf-8"), "application/json; charset=utf-8", status)

    def request_json(self):
        try:
            size = int(self.headers.get("Content-Length", "0"))
        except ValueError as exc:
            raise RequestError("无效的请求长度。") from exc
        if not 0 <= size <= 65536:
            raise RequestError("请求正文过长。", 413)
        if not size:
            return {}
        try:
            data = strict_json(self.rfile.read(size).decode("utf-8"))
        except (ValueError, RecursionError) as exc:
            raise RequestError("请求正文必须为有效 JSON。") from exc
        if type(data) is not dict:
            raise RequestError("请求正文必须为 JSON 对象。")
        return data

    def on_static(self, name):
        pass

    def dispatch(self, method):
        url = urlsplit(self.path).path
        try:
            if method == "GET" and url.startswith("/static/"):
                name = url.removeprefix("/static/")
                if name in ASSETS:
                    body = (STATIC / name).read_bytes()
                    self.on_static(name)
                    self.respond(body, ASSETS[name])
                    return
            self.route(method, url)
        except RequestError as exc:
            self.json({"error": str(exc)}, exc.status)
        except (InfraError, OSError) as exc:
            self.log_error("%s", exc)
            self.json({"error": "服务暂时不可用，请查看服务日志。"}, 503)

    def do_GET(self):
        self.dispatch("GET")

    def do_POST(self):
        self.dispatch("POST")


def serve(handler, default_port):
    import argparse

    parser = argparse.ArgumentParser()
    parser.add_argument("--host", default=os.environ.get("RECSYS10_HOST", "0.0.0.0"))
    parser.add_argument("--port", type=int, default=default_port)
    args = parser.parse_args()
    with ThreadingHTTPServer((args.host, args.port), handler) as server:
        print(f"Listening on {server.server_address[0]}:{server.server_address[1]}", flush=True)
        server.serve_forever()
