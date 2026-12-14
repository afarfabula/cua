"""Compiled simulator and isolated HTTP/SQLite fixtures for the cluster suites."""

import contextlib
import json
import os
import pathlib
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

ROOT = pathlib.Path(__file__).resolve().parents[1]
for directory in (ROOT / "environment/services", ROOT / "environment/seed", ROOT / "solution"):
    sys.path.insert(0, str(directory))

import common
import finops_cab
import grade
import init_db
import rack_console
import solve
import team_desk


INSERT_ALLOCATION = """INSERT INTO allocations (rack, bay, shift, team, rdma, priority_iops)
                       VALUES (:rack, :bay, :shift, :team, :rdma, :priority_iops)"""
PUT_SIMULATION = """INSERT INTO simulations (state_hash, status, hard_feasible, monthly_cost_usd,
                    u_total, raw_json, created_at) VALUES (?, ?, ?, ?, ?, ?, 'calibration')"""


PROTECTED = [
    dict(rack="R0", bay=bay, shift="24H", team="PROD-ONLINE-INFERENCE", rdma=False, priority_iops=False)
    for bay in range(4)
]


class ClusterTestCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.build = pathlib.Path(cls.enterClassContext(tempfile.TemporaryDirectory()))
        cls.engine = str(cls.build / ("sim_engine.exe" if os.name == "nt" else "sim_engine"))
        subprocess.run(
            ["gcc", "-O2", "-Wall", "-Wextra", "-s", str(ROOT / "environment/engine/sim_engine.c"),
             "-lm", "-o", cls.engine], check=True, capture_output=True, text=True,
        )
        cls.enterClassContext(patch.object(common, "SIM_ENGINE_BIN", cls.engine))
        init_db.seed_database(cls.build / "seed.db", cls.build / "seed-base.db", cls.build / "truth.json", cls.build / "secret")

    def setUp(self):
        self.directory = pathlib.Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.path = self.directory / "cluster.db"
        self.baseline = self.directory / "baseline.db"
        self.truth = self.directory / "ground_truth.json"
        self.output = self.directory / "output"
        for dest, source in ((self.path, "seed.db"), (self.baseline, "seed-base.db"), (self.truth, "truth.json")):
            dest.write_bytes((self.build / source).read_bytes())
        for service in (rack_console, team_desk, finops_cab):
            self.enterContext(patch.object(service, "get_conn", lambda: common.get_conn(self.path)))
        for name, value in (
            ("CLUSTER_DB", self.path), ("BASELINE_DB", self.baseline), ("TRUTH_PATH", self.truth),
            ("OUTPUT_DIR", self.output), ("SIM_ENGINE_BIN", self.engine),
        ):
            self.enterContext(patch.object(grade, name, value))
        self.enterContext(patch.object(common, "SECRET_FILE", self.build / "secret"))
        self.rack = self.enterContext(TestClient(rack_console.app, base_url=solve.RACK_URL))
        self.team = self.enterContext(TestClient(team_desk.app, base_url=solve.TEAM_URL))
        self.finops = self.enterContext(TestClient(finops_cab.app, base_url=solve.FINOPS_URL))
        user, code = common.get_portal_login()
        for client in (self.rack, self.team, self.finops):
            response = client.post("/login", data={"username": user, "password": code},
                                   headers={"Accept": "application/json"})
            response.raise_for_status()

    @contextlib.contextmanager
    def db(self):
        with contextlib.closing(common.get_conn(self.path)) as conn, conn:
            yield conn

    def engine_result(self, payload):
        return common.call_sim_engine(payload, engine_bin=self.engine)

    def install_layout(self, layout, runs, saved_tickets=None, signoffs=True):
        ledger = self.finops.get("/api/finops/ledger").json()
        tickets = self.team.get("/api/tickets").json()
        solve._negotiate(self.team, ledger, tickets)
        with self.db() as conn:
            conn.execute("DELETE FROM allocations")
            conn.executemany(INSERT_ALLOCATION, layout)
            for run_id, row in enumerate(sorted((a for a in layout if a["team"] in common.AUTOBU_TEAMS),
                                                key=lambda a: a["team"] == "SHARED-AUTO-BU-HIGH"), 1):
                conn.execute("""INSERT INTO auto_bu_claims (run_id, rack, bay, shift, team, created_at)
                                VALUES (?, ?, ?, ?, ?, 'calibration')""",
                             (run_id, row["rack"], row["bay"], row["shift"], row["team"]))
            if saved_tickets:
                conn.executemany("UPDATE team_tickets SET status=? WHERE team_id=?", [
                    (row["status"], row["team_id"]) for row in saved_tickets
                ])
            payload = common.build_sim_payload(conn)
            raw = self.engine_result(payload)
            conn.executemany(PUT_SIMULATION, [(common.compute_state_hash(payload), raw["status"],
                             raw["hard_feasible"], raw["monthly_cost_usd"], raw["u_total"], json.dumps(raw))] * runs)
        if runs:
            self.rack.get("/api/simulations/heatmap.png").raise_for_status()
        if raw["hard_feasible"]:
            if signoffs and not saved_tickets:
                for team in common.TEAM_ORDER[:6]:
                    self.team.post(f"/api/tickets/{team}/signoff").raise_for_status()
            release = self.finops.post("/api/release/commit")
            release.raise_for_status()
            final_tickets = {r["team_id"]: r for r in self.team.get("/api/tickets").json()["tickets"]}
            by_team = self.finops.get("/api/finops/ledger").json()["draft_cost"]["by_team"]
            sim = self.rack.get("/api/simulations/latest").json()
            solve.write_deliverables(self.output, release.json(), sim, final_tickets, by_team, layout)
        return grade.evaluate()

    def oracle(self):
        release, sim = solve.run_workflow(self.rack, self.team, self.finops, self.output)
        self.assertEqual(sim["runs_used"], 2)
        return release, sim, grade.evaluate()
