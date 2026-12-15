"""Isolated database, engine compilation, and three-port HTTP fixtures."""
from functools import lru_cache
import json
import os
import secrets
from pathlib import Path
import subprocess
import sys
import tempfile
import time
from unittest import TestCase
from urllib.error import HTTPError, URLError

from environment.seed import init_db
from environment.services import common as data
from grade import grade
from solution.solve import Client

ROOT = data.ROOT
PLANS = json.loads((ROOT / "tests" / "calibration_plans.json").read_text(encoding="utf-8"))
# 场景登录 fixture：与 environment/services/app.py 校验值、workspace README 公布值一致
LOGIN = {"username": "risk_ops", "password": "BlackFriday!2026"}
HOST = "http://127.0.0.1"
CHART_NAMES = tuple(f"chart_{i:02}.png" for i in range(1, 5))
VAULT_RESOURCES = ("incidents:standard", "incidents:urgent_cb", "bulletins",
                   *(f"chart:{name}" for name in CHART_NAMES))
ROLES = {8081: "vault", 8082: "decision", 8083: "monitor"}
BUILD = tempfile.TemporaryDirectory(prefix="fraud4-engine-")


@lru_cache(maxsize=1)
def compile_engine():
    binary = Path(BUILD.name) / ("fraud_engine.exe" if os.name == "nt" else "fraud_engine")
    subprocess.run(["gcc", "-std=c99", "-O2", "-Wall", "-Wextra", "-Werror", "-s",
                    str(ROOT / "environment/engine/fraud_engine.c"), "-o", str(binary)],
                   check=True, cwd=ROOT)
    return binary


def as_plan(raw):
    return dict(zip(data.CHANNELS, (data.policy_from_tuple(*p) for p in raw), strict=True))


def plans_for_changes(changes=(), *, base=PLANS["reference"]):
    result = [[list(p) for p in stage] for stage in base]
    for stage, channel, policy in changes:
        result[data.STAGES.index(stage)][data.CHANNELS.index(channel)] = policy
    return result


def deliver(db, output, *, signoff=True, export=True):
    if signoff:
        data.record_signoff(db)
    if export:
        history = data.stages(db)
        doc, rows = data.artifact_values(history, [r["metrics"] for r in history], data.state(db))
        data.write_artifacts(output, doc, rows)
        data.audit(db, "export", history[-1]["stage"])


def populate(db_path, output, engine, plans, *, probes=3, signoff=True, export=True,
             vault_views=True, monitor_views=True):
    with data.database(db_path, write=True) as db:
        if vault_views:
            for resource in VAULT_RESOURCES:
                data.record_view(db, "vault", resource)
        for i, (stage, raw) in enumerate(zip(data.STAGES, plans)):
            data.update_draft(db, as_plan(raw))
            if i < probes:
                data.probe(db, engine)
            if i == 2 and probes == 4:
                data.probe(db, engine)
            data.rollout(db, engine, stage)
            if monitor_views:
                data.record_view(db, "monitor", "monitor")
        deliver(db, output, signoff=signoff, export=export)


class WorkspaceCase(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.catalog = data.load_catalog()
        cls.binary = compile_engine()
        cls.engine = data.Engine(cls.catalog, cls.binary)

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="fraud4-test-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.clean = self.root / "clean.db"
        init_db.initialize(self.clean, self.catalog)
        self.db, self.output = self.fresh("run")

    def fresh(self, name):
        place = self.root / name
        output = place / "output"
        output.mkdir(parents=True)
        db = place / "live.db"
        init_db.initialize(db, self.catalog)
        return db, output

    def grade(self, db=None, output=None):
        return grade(db or self.db, output or self.output, self.binary, self.clean)

    def populate(self, raw=None, *, probes=3, signoff=True, export=True,
                 vault_views=True, monitor_views=True):
        populate(self.db, self.output, self.engine, raw or PLANS["reference"], probes=probes,
                 signoff=signoff, export=export, vault_views=vault_views, monitor_views=monitor_views)


class HTTPCase(WorkspaceCase):
    def setUp(self):
        super().setUp()
        self.processes = []
        self.addCleanup(self.stop_portals)
        self.client = Client(HOST)
        session_secret = secrets.token_hex(16)
        for port, role in ROLES.items():
            env = os.environ | {"SERVICE_ROLE": role, "PORT": str(port), "FRAUD_HOST": "127.0.0.1",
                                "FRAUD_ENGINE": str(self.binary), "FRAUD_DB": str(self.db),
                                "FRAUD_OUTPUT": str(self.output), "FRAUD_SESSION_SECRET": session_secret,
                                "PYTHONIOENCODING": "UTF-8"}
            process = subprocess.Popen([sys.executable, "-m", "environment.services.app"],
                                       cwd=ROOT, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                       encoding="utf-8")
            self.processes.append((process, port, role))
        deadline = time.monotonic() + 12
        for process, port, role in self.processes:
            while time.monotonic() < deadline:
                if process.poll() is not None:
                    break
                try:
                    if self.client.request(port, "/health") == {"status": "ok", "role": role}:
                        break
                except (URLError, TimeoutError):
                    time.sleep(.035)
            if process.poll() is not None or time.monotonic() >= deadline:
                if process.poll() is None:
                    process.terminate()
                log, _ = process.communicate(timeout=3)
                self.fail(f"{role} did not boot: {log}")

    def stop_portals(self):
        for process, _, _ in self.processes:
            if process.poll() is None:
                process.terminate()
        for process, _, _ in self.processes:
            try:
                process.communicate(timeout=3)
            except subprocess.TimeoutExpired:
                process.kill()
                process.communicate(timeout=3)

    def login(self):
        return self.client.request(8081, "/login", LOGIN)

    def expect_http(self, status, port, path, body=None, method=None):
        with self.assertRaises(HTTPError) as caught:
            self.client.request(port, path, body, method)
        with caught.exception as error:
            self.assertEqual(error.code, status)
            return json.load(error)

    def read_vault(self, resources=VAULT_RESOURCES):
        for resource in resources:
            if resource.startswith("incidents:"):
                self.client.request(8081, "/api/incidents?tab=" + resource.split(":")[1])
            elif resource.startswith("chart:"):
                self.client.request(8081, "/static/charts/" + resource.split(":")[1], binary=True)
            else:
                self.client.request(8081, "/api/" + resource)

    def run_rollout(self, raw, probes=0, *, vault_resources=VAULT_RESOURCES, monitor_stages=data.STAGES,
                    after_stage=None, after_signoff=None):
        self.login()
        self.read_vault(vault_resources)
        for i, (stage, stage_plan) in enumerate(zip(data.STAGES, raw, strict=True)):
            revision = self.client.request(8082, "/api/policy",
                                           {"policies": as_plan(stage_plan)}, "PUT")["revision"]
            if i < probes:
                self.client.request(8082, "/api/shadow_probe", {"revision": revision})
            if i == 2 and probes == 4:
                self.client.request(8082, "/api/shadow_probe", {"revision": revision})
            self.client.request(8082, "/api/rollout", {"stage": stage, "revision": revision})
            if stage in monitor_stages:
                self.client.request(8083, "/api/monitor")
            if after_stage is not None:
                after_stage(stage)
        self.client.request(8083, "/api/signoff", {})
        if after_signoff is not None:
            after_signoff()
        self.client.request(8083, "/api/export", {})
