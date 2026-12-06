"""Isolated compiler, database, HTTP, and verifier fixtures."""

import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
from contextlib import closing
from copy import deepcopy
from http.cookiejar import CookieJar
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import HTTPCookieProcessor, ProxyHandler, Request, build_opener
from unittest import TestCase

from environment.seed.init_db import initialize, read_catalog
from environment.services import common as data

ROOT = Path(__file__).resolve().parents[1]
PLANS = json.loads((ROOT / "tests" / "calibration_plans.json").read_text(encoding="utf-8"))
COMMUNITY = "http://127.0.0.1:8081"
BOOKING = "http://127.0.0.1:8082"
PASSWORD = "IslandTrip!2026"
LOGIN = {"username": "travel_ops", "password": PASSWORD}


def blank_database(path, catalog):
    with closing(sqlite3.connect(path)) as db, db:
        initialize(db, catalog)


class WorkspaceCase(TestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        build = Path(cls.enterClassContext(tempfile.TemporaryDirectory()))
        cls.engine = build / ("travel_engine.exe" if os.name == "nt" else "travel_engine")
        subprocess.run([os.environ.get("CC", "gcc"), "-std=c99", "-O2", "-Wall", "-Wextra",
                        "-Werror", str(ROOT / "environment/engine/travel_engine.c"),
                        "-o", str(cls.engine)], check=True, timeout=25)
        cls.catalog = read_catalog()
        cls.baseline = build / "baseline.db"
        blank_database(cls.baseline, cls.catalog)

    def new_workspace(self):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        db = folder / "travel.db"
        shutil.copyfile(self.baseline, db)
        return db, folder / "output", folder / "logs"

    def edit_catalog(self, folder, edit):
        """Stage one changed seed value for a mutation fixture."""
        catalog = deepcopy(self.catalog)
        field = catalog
        for key in edit["path"][:-1]:
            field = field[key]
        key = edit["path"][-1]
        self.assertNotEqual(field[key] if isinstance(field, list) else field.get(key), edit["value"])
        field[key] = edit["value"]
        (folder / "catalog.json").write_text(data.canonical_json(catalog), encoding="utf-8", newline="\n")
        return catalog

    def verifier(self, db, output, logs, *, engine=None, baseline=None):
        return subprocess.run(
            [sys.executable, str(ROOT / "tests/grade.py"), "--db", str(db),
             "--engine", str(engine or self.engine), "--output", str(output),
             "--logs", str(logs), "--baseline", str(baseline or self.baseline)],
            capture_output=True, encoding="utf-8", timeout=25, cwd=ROOT,
        )


class Client:
    def __init__(self):
        self.opener = build_opener(ProxyHandler({}), HTTPCookieProcessor(CookieJar()))

    def request(self, base, path, *, method="GET", body=None, content_type="application/json"):
        if body is not None and not isinstance(body, bytes):
            body = json.dumps(body).encode("utf-8")
        request = Request(base + path, method=method, data=body,
                          headers={"Content-Type": content_type} if body is not None else {})
        try:
            response = self.opener.open(request, timeout=10)
        except HTTPError as exc:
            response = exc
        with response:
            raw = response.read()
            return response.status, response.headers, raw

    def json(self, base, path, *, method="GET", body=None, status=200):
        actual, _, raw = self.request(base, path, method=method, body=body)
        if actual != status:
            raise AssertionError(f"{method} {base}{path}: {actual} != {status}: {raw!r}")
        return json.loads(raw)


class HTTPCase(WorkspaceCase):
    def start_portals(self):
        db, output, logs = self.new_workspace()
        env = {**os.environ, "TRAVEL_DB": str(db), "TRAVEL_OUTPUT": str(output),
               "TRAVEL_ENGINE": str(self.engine), "TRAVEL_PORTAL_PASSWORD": PASSWORD,
               "TRAVEL_SESSION_SECRET": "integration-shared-secret", "PYTHONUTF8": "1"}
        client = Client()
        for role, base in (("community", COMMUNITY), ("booking", BOOKING)):
            port = base.rsplit(":", 1)[-1]
            service_log = self.enterContext((db.parent / f"{role}.log").open("w+", encoding="utf-8"))
            process = subprocess.Popen(
                [sys.executable, "-m", "environment.services.app"], cwd=ROOT,
                env={**env, "SERVICE_ROLE": role, "PORT": port},
                stdout=service_log, stderr=subprocess.STDOUT,
            )
            self.addCleanup(self.stop_portal, process)
            deadline = time.monotonic() + 15
            while process.poll() is None and time.monotonic() < deadline:
                try:
                    if client.json(base, "/health") == {"status": "ok", "role": role}:
                        break
                except (OSError, URLError, AssertionError):
                    time.sleep(.05)
            else:
                service_log.seek(0)
                self.fail(f"{role} did not become healthy:\n{service_log.read()}")
        return client, db, output, logs, env

    @staticmethod
    def stop_portal(process):
        if process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=5)


def populate_fixture(path, output, catalog, engine, selections, *, polls_used=0,
                     evidence_fault=None, expected_rival=None, recorded_rival=None):
    """Record fixture bookings and regenerate derived evidence after a mutation."""
    items = data.catalog_items(catalog)
    mode, crowd = "pending", [0, 0, 0]
    with data.database(path, write=True) as db:
        for count in range(1, polls_used + 1):
            if evidence_fault != "missing_poll_audit" or count != polls_used:
                data.add_audit(db, "poll_draft", count, before=data.poll_status(count - 1),
                               after={**data.poll_status(count), "days": selections})
        db.execute("UPDATE meta SET polls_used=? WHERE singleton=1", (polls_used,))
        for day, selection in sorted(selections.items()):
            wind = int(day > 1)
            code = f"BK-D{day}-{day:012X}"
            db.execute("INSERT INTO booked_days VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                       (day, *(selection.get(slot) for slot in data.SLOTS),
                        data.canonical_json(selection["rooms"]) if day < 3 else None, code, wind))
            row = dict(db.execute("SELECT * FROM booked_days WHERE day=?", (day,)).fetchone())
            data.add_audit(db, "book_day", day, after=row)
            if day == 1:
                db.execute("UPDATE booking_state SET session_started=1, wind_alert=1 WHERE singleton=1")
            mode, crowd = data.next_rival(mode, crowd, day, selection, items)
        if expected_rival is not None:
            assert (mode, crowd) == expected_rival, f"Expected rival {expected_rival}, replayed {(mode, crowd)}"
        data.store_rival(db, *(recorded_rival if recorded_rival is not None else (mode, crowd)))
        if evidence_fault == "protected_cancellation":
            before = catalog["public"]["protected_booking"]
            after = {**before, "status": "cancelled"}
            db.execute("UPDATE protected_bookings SET status='cancelled' WHERE booking_id=?", (data.SPA_ID,))
            data.add_audit(db, "cancel_booking", data.SPA_ID, before=before, after=after)
        current = data.snapshot(db)
        rows = current["booked_days"]
        if not rows:
            return
        metrics = data.evaluate(catalog, selections, current["state"]["wind_alert"], engine, **data.read_meta(db))
        if len(rows) == 3 and evidence_fault != "missing_confirmation":
            code = "CONF-000000000001"
            db.execute("INSERT INTO confirmations VALUES (1, ?, ?, ?)",
                       (code, data.canonical_json(rows), data.canonical_json(metrics)))
            data.add_audit(db, "confirm", code, after={"days": data.public_days(rows)})
        guest = data.guest_check(catalog, selections, metrics)
        if evidence_fault == "wrong_guest_total":
            guest["total_net"] += 1
        data.write_artifacts(output, rows, guest)
        if evidence_fault == "wrong_csv_code":
            target = output / data.CSV_NAME
            wrong = target.read_text(encoding="utf-8").replace(rows[0]["reservation_code"], "BAD-CODE")
            target.write_text(wrong, encoding="utf-8", newline="\n")
