"""Portable fixtures for COURSE5, the verifier, and the three live services."""
import itertools
import json
import os
import random
import secrets
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
from contextlib import ExitStack, contextmanager
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from environment.seed.init_db import initialize
from environment.services.common import (
    LOCKED, STUDENTS, audit_document, csv_rows, database, export_document, first_round,
    journal, load_catalog, protected_rows, public_catalog, replace_rows,
    second_round, state,
)
from environment.services.forum import public_forum
from solution.solve import Campus, Model, draw, infer_lottery

CATALOG = load_catalog()
PUBLIC = {c["section_id"]: c for c in public_catalog(CATALOG, {"stage": 0}, protected_rows(), None)}
FORUM = public_forum(CATALOG)
CALIBRATION = ROOT / "tests" / "calibration_plans.json"


def compile_engine(folder):
    exe = Path(folder) / ("course_engine.exe" if os.name == "nt" else "course_engine")
    subprocess.run(["gcc", "-std=c99", "-O2", "-Wall", "-Wextra", "-Werror",
                    str(ROOT / "environment" / "engine" / "course_engine.c"), "-o", str(exe)], check=True)
    return exe


@contextmanager
def fixture(engine=None):
    with tempfile.TemporaryDirectory() as temp:
        root = Path(temp)
        clean, live, output = root / "clean.db", root / "live.db", root / "output"
        initialize(clean)
        shutil.copyfile(clean, live)
        output.mkdir()
        with patch.dict(os.environ, {"ENROLL_DB": str(live), "ENROLL_CLEAN_DB": str(clean),
                                     "ENROLL_ENGINE": str(engine or compile_engine(root)), "ENROLL_OUTPUT": str(output)}):
            yield live, clean, output


def materialize(plan, probes=3, *, verify=True, make_csv=True, make_json=True):
    with database(write=True) as db:
        picks, outcome, rows = first_round(plan["round1"], CATALOG)
        drafts = plan.get("probe_choices", [picks] * probes)
        if len(drafts) != probes:
            raise ValueError("replay probe count disagrees with its draft history")
        for i, choices in enumerate(drafts, 1):
            journal(db, "probe", {"number": i, "choices": choices})
        journal(db, "round1", {"choices": picks, "outcome": outcome, "rows": rows})
        stage = 1
        if "round2" in plan:
            picks, rows = second_round(plan["round2"], CATALOG, rows, outcome)
            journal(db, "round2", {"choices": picks, "rows": rows})
            stage = 2
        replace_rows(db, rows)
        db.execute("UPDATE state SET stage=?, branch=?, probes=? WHERE id=1", (stage, outcome["branch"], probes))
        doc = audit_document(CATALOG, rows, state(db))
        if verify:
            journal(db, "verify", doc)
    if make_csv:
        export_document("course_enrollment.csv", csv_rows(CATALOG, rows))
    if make_json:
        export_document("credit_audit.json", doc)
    return doc


@contextmanager
def live_services(log_directory):
    with ExitStack() as stack:
        children = []
        service_env = os.environ.copy()
        service_env["ENROLL_SESSION_SECRET"] = secrets.token_hex(32)
        service_env["PYTHONPATH"] = os.pathsep.join((str(ROOT), service_env.get("PYTHONPATH", ""))).rstrip(os.pathsep)
        for port, role in ((8081, "forum"), (8082, "portal"), (8083, "audit")):
            logfile = Path(log_directory) / f"{role}.log"
            stream = stack.enter_context(logfile.open("w", encoding="utf-8"))
            env = service_env | {"PORT": str(port), "SERVICE_ROLE": role}
            child = subprocess.Popen([sys.executable, "-m", "environment.services.app"], cwd=ROOT, env=env,
                                     stdout=stream, stderr=subprocess.STDOUT)
            children.append((port, role, child, logfile))
        client = Campus("127.0.0.1")
        try:
            deadline = time.monotonic() + 18
            for port, role, child, logfile in children:
                while True:
                    if child.poll() is not None or time.monotonic() > deadline:
                        raise RuntimeError(f"{role} did not start.\n{logfile.read_text(encoding='utf-8')}")
                    try:
                        response = client.request(port, "/health")
                        if response == {"status": "ready", "role": role}:
                            break
                    except (OSError, urllib.error.URLError):
                        time.sleep(0.1)
            yield client
        finally:
            for _, _, child, _ in children:
                if child.poll() is None:
                    child.terminate()
            for _, _, child, _ in children:
                try:
                    child.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    child.kill()
                    child.wait()


class SurfaceGreedyProxy:
    """Choose by published reputation, low workload, and some archived picks."""
    def __init__(self, variant):
        self.variant = variant
        self.courses = PUBLIC
        self.model = Model(PUBLIC, FORUM)
        self.archive = max(FORUM["history"], key=lambda record: record["total_net"])["choices"]
        self.rng = random.Random(8110 + variant)
        self.reputation = self.rng.uniform(0.9, 1.5)
        self.workload = self.rng.uniform(0.6, 2.0)
        self.heat = 0
        self.archive_bonus = (0, 0.8, 1.6, 3.5, 5.5)[variant % 5]
        if variant in (17, 18):
            self.heat, self.archive_bonus = {17: (3.6, 2), 18: (4.6, 0.5)}[variant]
            self.workload *= 1.4
        self.noise = {(u, sid): self.rng.uniform(-2, 2) for u in STUDENTS for sid in self.courses}

    def utility(self, u, sid):
        c = self.courses[sid]
        return (self.reputation * c["reputation"] - self.workload * c["workload"] - self.heat * c["heat"]
                + self.archive_bonus * (sid in self.archive[u]) + self.noise[u, sid])

    def legal(self, ids):
        slots = {self.courses[sid]["time_slot"]: self.courses[sid]["building"] for sid in (LOCKED, *ids)}
        if len(slots) != 6:
            return False
        for slot, building in slots.items():
            if slot[-1] in "13":
                after = slots.get(slot[:-1] + str(int(slot[-1]) + 1), "")
                if {building[0], after[:1]} == {"N", "S"}:
                    return False
        return True

    def choices(self, u, available, retained):
        groups = sorted(available, key=lambda sid: (-self.utility(u, sid), sid))
        req, gen, lab = ([s for s in groups if self.courses[s]["category"] == cat] for cat in ("REQ", "GEN", "LAB"))
        ranked = {}
        for a, b, c in itertools.product(itertools.combinations(req, 2), itertools.combinations(gen, 2), lab):
            choices = (*a, *b, c)
            if not retained.issubset(choices) or not self.legal(choices):
                continue
            surface = sum(self.utility(u, sid) for sid in choices)
            if c not in ranked or surface > ranked[c][0]:
                ranked[c] = surface, list(choices)
        return ranked

    def pick(self, availability, retained):
        options = {u: self.choices(u, availability[u], retained[u]) for u in STUDENTS}
        labs = sorted(options["S2"].keys() & options["S3"].keys(), reverse=True,
                      key=lambda lab: (options["S2"][lab][0] + options["S3"][lab][0], lab))
        if options["S1"]:
            s1 = max(options["S1"].values())[1]
            for lab in labs:
                yield {"S1": s1, "S2": options["S2"][lab][1], "S3": options["S3"][lab][1]}

    def nudge(self, choices, available):
        """Try one or two one-slot switches using a coarse archive/heat preference."""
        moves = 1 + self.variant % 2
        schedule_copy = {u: list(groups) for u, groups in choices.items()}
        for _ in range(moves):
            candidates = []
            for u in STUDENTS:
                for i, previous in enumerate(schedule_copy[u]):
                    if u != "S1" and self.courses[previous]["category"] == "LAB":
                        continue
                    for sid in available[u] - set(schedule_copy[u]):
                        if self.courses[previous]["category"] != self.courses[sid]["category"]:
                            continue
                        replacement = [*schedule_copy[u][:i], sid, *schedule_copy[u][i + 1:]]
                        if self.legal(replacement):
                            improvement = (self.utility(u, sid) - self.utility(u, previous)
                                           + 1.5 * (self.courses[previous]["heat"] - self.courses[sid]["heat"])
                                           + (1.5 if sid in self.archive[u] else 0))
                            candidates.append((improvement, u, replacement))
            if candidates:
                improvement, u, replacement = max(candidates)
                if improvement > 0:
                    schedule_copy[u] = replacement
        return schedule_copy

    def plan(self):
        available = {u: set(self.model.options[u]) - self.model.bad[u] for u in STUDENTS}
        r1_open = {u: {sid for sid in ids if self.courses[sid]["open_status"] == "OPEN_R1"} for u, ids in available.items()}
        empty = {u: set() for u in STUDENTS}
        for ranked in self.pick(r1_open, empty):
            first = self.nudge(ranked, r1_open)
            surge, dropped, cancelled = draw(PUBLIC, first, infer_lottery(FORUM["lottery_logs"]))
            fixed = {u: {sid for sid in first[u] if sid not in cancelled and (u, sid) not in dropped} for u in STUDENTS}
            r2_open = {u: {sid for sid in ids if sid not in cancelled and (u, sid) not in dropped
                          and (not surge or sid in r1_open[u])} for u, ids in available.items()}
            final = next(self.pick(r2_open, fixed), None)
            if final is not None:
                return {"round1": first, "round2": final}
        raise RuntimeError("the surface proxy could not complete its roommate lab")
