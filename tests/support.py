"""Live HTTP fixture with isolated state and real C99 subprocesses."""
import asyncio
import io
import json
import os
import socket
import sqlite3
from contextlib import closing
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from functools import lru_cache
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError

import httpx
import uvicorn

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / part) for part in ("environment/services", "environment/seed", "solution")]
from common import GROUPS, connect, encode
from grade import grade
from init_db import initialize
from portal_8081 import app as profiles
from portal_8082 import app as planner
from portal_8083 import app as qc
from solve import Portals, optimize, submit

APPS = {8081: profiles, 8082: planner, 8083: qc}


@lru_cache(maxsize=1)
def cached_optimum(data):
    return optimize(json.loads(data))


class ASGIPortals(Portals):
    """Exercise the same HTTP routes without a listener in network-restricted sandboxes."""

    def request(self, port, path, method="GET", payload=None, *, headers=None):
        async def invoke():
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=APPS[port]),
                                         base_url=f"http://localhost:{port}") as client:
                task = asyncio.create_task(client.request(method, path, json=payload, headers=headers))
                # Poll thread-pool callbacks when the sandbox suppresses
                # asyncio's cross-thread socket wakeups.
                while not task.done():
                    await asyncio.sleep(0.001)
                return task.result()

        response = asyncio.run(invoke())
        if response.is_error:
            raise HTTPError(path, response.status_code, response.reason_phrase,
                            response.headers, io.BytesIO(response.content))
        if response.headers["content-type"].startswith("application/json"):
            return response.json()
        return response.content


class LiveTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.runtime = tempfile.TemporaryDirectory(prefix="health-camp-runtime-")
        cls.addClassCleanup(cls.runtime.cleanup)
        cls.engine = Path(cls.runtime.name) / ("meal_engine.exe" if os.name == "nt" else "meal_engine")
        subprocess.run(["gcc", "-std=c99", "-O2", "-Wall", "-Wextra", "-Werror", "-s",
                        str(ROOT / "environment/engine/meal_engine.c"), "-o", str(cls.engine)], check=True)
        try:
            with socket.socket() as probe:
                probe.bind(("127.0.0.1", 0))
        except PermissionError:
            cls.portals = ASGIPortals()
            cls.live_http = False
            return
        cls.portals = Portals()
        cls.live_http = True
        for port, app in APPS.items():
            listener = socket.socket()
            listener.bind(("127.0.0.1", 0))
            address = f"http://127.0.0.1:{listener.getsockname()[1]}"
            server = uvicorn.Server(uvicorn.Config(app, log_level="error", lifespan="off"))
            thread = threading.Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
            thread.start()
            cls.addClassCleanup(cls.stop_server, server, thread, listener)
            deadline = time.monotonic() + 5
            while not server.started and time.monotonic() < deadline:
                time.sleep(0.01)
            if not server.started:
                raise RuntimeError(f"Uvicorn did not start for portal {port}")
            override = patch.dict(os.environ, {f"HEALTH_CAMP_{port}_URL": address})
            override.start()
            cls.addClassCleanup(override.stop)

    @staticmethod
    def stop_server(server, thread, listener):
        server.should_exit = True
        thread.join(5)
        listener.close()

    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="health-camp-test-")
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        self.db, self.baseline, self.output = (root / value for value in ("live.db", "baseline.db", "output"))
        self.reward = root / "logs/reward.txt"
        self.env = {
            "HEALTH_CAMP_DB_PATH": str(self.db), "HEALTH_CAMP_BASELINE_DB_PATH": str(self.baseline),
            "HEALTH_CAMP_ENGINE_BIN": str(self.engine), "HEALTH_CAMP_OUTPUT_DIR": str(self.output),
            "HEALTH_CAMP_WORKSPACE": str(ROOT / "environment/workspace_init"),
            "REWARD_OUTPUT_PATH": str(self.reward),
        }
        override = patch.dict(os.environ, self.env)
        override.start()
        self.addCleanup(override.stop)
        self.reseed()

    def reseed(self):
        if os.name == "nt" and self.baseline.exists():
            self.baseline.chmod(0o666)
        for path in (self.db, self.baseline, Path(f"{self.db}-wal"), Path(f"{self.db}-shm")):
            path.unlink(missing_ok=True)
        for path in self.output.glob("*"):
            path.unlink()
        initialize(self.db, self.baseline, self.engine)

    def events(self):
        with connect() as db:
            return [dict(event) for event in db.execute("SELECT * FROM audit_events ORDER BY ts_ns")]

    def optimum(self):
        return cached_optimum(json.dumps(self.portals.planning_data()))

    def oracle(self, **options):
        plan, _ = self.optimum()
        submit(self.portals, plan, **options)
        return plan

    def assert_grade(self, reward=1.0, failed=()):
        result = grade()
        self.assertEqual({key for key, passed in result["checkpoints"].items() if not passed}, set(failed))
        self.assertEqual(result["reward"], reward)

    def mutate_final(self, substitutions):
        with closing(sqlite3.connect(self.db)) as db, db:
            lock_id, raw = db.execute(
                "SELECT lock_id,snapshot FROM phase_locks WHERE phase='PHASE2' ORDER BY plan_revision DESC LIMIT 1"
            ).fetchone()
            state = json.loads(raw)
            for group, day, slot, dish in substitutions:
                state["plan"][group][day][slot] = dish
                db.execute("UPDATE plan_slots SET dish_id=? WHERE group_id=? AND day=? AND meal_slot=?",
                           (dish, group, day, slot))
            db.execute("UPDATE phase_locks SET snapshot=? WHERE lock_id=?", (encode(state), lock_id))
        self.portals.request(8083, "/api/qc/verify", "POST")
        self.portals.request(8083, "/api/qc/export", "POST")

    def save_slot(self, group, day, slot, dish):
        return self.portals.request(8082, "/api/plan/slot", "PUT",
                                    {"group_id": group, "day": day, "meal_slot": slot, "dish_id": dish})

    def assert_full_nop(self):
        self.assert_grade(0, tuple(f"C{i}" for i in range(1, 15)))
