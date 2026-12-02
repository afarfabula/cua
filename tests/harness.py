"""Provision isolated current and reference states and run real TCP listeners."""

import atexit
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
from contextlib import ExitStack, contextmanager
from functools import lru_cache
from http.cookiejar import CookieJar
from pathlib import Path
from threading import Thread
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import HTTPCookieProcessor, Request, build_opener

import uvicorn

from environment.seed.build_state import build
from environment.services import bom_workbench, procurement_hall, settlement_desk
from environment.services.store import initialize

ROOT = Path(__file__).resolve().parents[1]
ANCHORS = ROOT / "environment" / "seed" / "anchors.json"
APPS = (bom_workbench.app, procurement_hall.app, settlement_desk.app)
LOCK = "/api/procurement/window/lock"
VOID = "/api/procurement/quotes/void"
STATE = "/api/procurement/state"
HISTORY = "/api/procurement/history"
SESSION = "/api/session/status"
PNG = "/api/bom/matrix_yield.png"
ECO = "/api/bom/eco_notices"
PILOT = "/api/bom/pilot_run"
PILOT_RUNS = "/api/bom/pilot_runs"
NOTICE = "/api/finance/cost_notices"
SETTLEMENT = "/api/finance/settlement/status"
CONFIRM = "/api/finance/settlement/confirm"
EXPORT = "/api/finance/settlement/export"


@lru_cache(None)
def build_tools():
    directory = tempfile.TemporaryDirectory(prefix="smt-engine-")
    atexit.register(directory.cleanup)
    engine = Path(directory.name) / "smt_bom_engine"
    generated = engine.with_suffix(".exe") if os.name == "nt" else engine
    subprocess.run(["gcc", "-std=c99", "-O2", "-Wall", "-Wextra", "-Werror", "-s",
                    str(ROOT / "environment" / "engine" / "smt_bom_engine.c"),
                    "-o", str(generated), "-lm"], check=True)
    # Exercise the engine's native suffix resolution under Windows.
    return {"SMT_ENGINE": str(engine)}


@lru_cache(None)
def instance():
    with patch.dict(os.environ, build_tools()):
        return build()


class Client:
    def __init__(self, urls):
        self.urls = urls
        self.http = build_opener(HTTPCookieProcessor(CookieJar()))

    def call(self, portal, path, payload=None):
        wire = json.dumps(payload).encode("utf-8") if payload is not None else None
        headers = {"Content-Type": "application/json"} if wire is not None else {}
        request = Request(self.urls[portal - 1] + path, data=wire, headers=headers)
        try:
            response = self.http.open(request, timeout=5)
        except HTTPError as exc:
            response = exc
        with response:
            raw = response.read()
            value = json.loads(raw) if response.headers.get_content_type() == "application/json" else raw
            return response.code, value, response.headers

    def login(self, portal=1):
        return self.call(portal, "/api/login", {"username": "pmc_ops", "password": "SmtLock!2026"})

    def clear_quotes(self):
        _, value, _ = self.call(2, STATE)
        for q in value["quotes"]:
            if q["lifecycle_status"] != "ACTIVE" or q["iqc_status"] != "PASS":
                status, _, _ = self.call(2, VOID, {"quote_id": q["quote_id"]})
                if status != 200:
                    raise AssertionError(f"Quote cleanup returned {status}")

    def complete_windows(self):
        self.clear_quotes()
        for w in range(1, 5):
            status, _, _ = self.call(2, LOCK, {"window": w, "orders": []})
            if status != 200:
                raise AssertionError(f"W{w} returned {status}")


def stop(server, thread):
    server.should_exit = True
    thread.join(5)
    if thread.is_alive():
        raise RuntimeError("Uvicorn did not stop")


@contextmanager
def live(**settings):
    baseline = instance()
    with ExitStack() as stack:
        root = Path(stack.enter_context(tempfile.TemporaryDirectory(prefix="smt-live-")))
        env = {**build_tools(), "SMT_DB": str(root / "smt.db"), "SMT_OUTPUT": str(root / "output"),
               "SMT_BASELINE": str(root / "baseline.db"), "SMT_TRUTH": str(ANCHORS),
               "SMT_VERIFIER_LOG": str(root / "verifier"),
               "SESSION_TTL_SEC": "2400", "PHASE1_TTL_SEC": "600",
               "PHASE2_TTL_SEC": "1200", "PHASE3_TTL_SEC": "600", **settings}
        stack.enter_context(patch.dict(os.environ, env))
        initialize(env["SMT_DB"], baseline)
        initialize(env["SMT_BASELINE"], baseline)
        servers, urls = [], []
        for app in APPS:
            sock = stack.enter_context(socket.socket())
            sock.bind(("127.0.0.1", 0))
            urls.append(f"http://127.0.0.1:{sock.getsockname()[1]}")
            server = uvicorn.Server(uvicorn.Config(app, log_level="error", access_log=False))
            thread = Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
            thread.start()
            stack.callback(stop, server, thread)
            servers.append(server)
        deadline = time.monotonic() + 5
        while not all(server.started for server in servers):
            if time.monotonic() >= deadline:
                raise RuntimeError("Uvicorn listeners did not start")
            time.sleep(0.01)
        yield Client(urls), root


def script(path, env=None):
    result = subprocess.run([sys.executable, "-B", str(ROOT / path)], cwd=ROOT, env={**os.environ, **(env or {})},
                            text=True, encoding="utf-8", capture_output=True, timeout=20)
    if result.returncode:
        raise AssertionError(result.stdout + result.stderr)
    return json.loads(result.stdout)
