"""Isolated databases and HTTP clients for the hotel task tests."""

import json
import os
import socket
import subprocess
import sys
import tempfile
import time
from contextlib import ExitStack, contextmanager
from functools import cache
from pathlib import Path
from unittest.mock import patch
from urllib.request import urlopen


ROOT = Path(__file__).resolve().parents[1]
SERVICE_PATH = ROOT / "environment" / "services"
LOCAL = ROOT / ".local"
ENGINE = LOCAL / ("hotel_revpar_engine.exe" if os.name == "nt" else "hotel_revpar_engine")
DEP_DIRS = [path for path in (LOCAL / "deps", ROOT.parent / "task-03-delivery-grid-duel" / ".local" / "deps") if path.is_dir()]
sys.path[:0] = [str(SERVICE_PATH), str(ROOT / "solution"), str(ROOT / "environment" / "seed"), *map(str, DEP_DIRS)]

from fastapi.testclient import TestClient  # noqa: E402
from hotel_model import ROOMS, PRICES, ROUNDS  # noqa: E402
from ledger import init, transaction, session  # noqa: E402
from portals import inventory, pricing, finance  # noqa: E402


RESERVATIONS = "/api/reservations"
INVENTORY = "/api/inventory/summary"
MAP = "/static/demand_cancel_heatmap.png"
STATUS = "/api/session/status"
STATE = "/api/pricing/state"
PUBLISH = "/api/pricing/publish"
HISTORY = "/api/pricing/history"
TERMS = "/api/finance/channel-terms"
CONFIRM = "/api/finance/confirm"
EXPORT = "/api/finance/export"


@cache
def compile_engine():
    LOCAL.mkdir(exist_ok=True)
    subprocess.run(["gcc", "-std=c99", "-O2", "-Wall", "-Wextra", "-Werror", "-s",
                    str(ROOT / "environment" / "engine" / "hotel_revpar_engine.c"), "-o", str(ENGINE), "-lm"], check=True)
    return ENGINE


def setup_directory(path):
    db = path / "hotel.db"
    output = path / "output"
    init(db)
    output.mkdir()
    return db, output


@contextmanager
def in_process(**overrides):
    compile_engine()
    with tempfile.TemporaryDirectory(dir=LOCAL) as temp, ExitStack() as stack:
        db, output = setup_directory(Path(temp))
        stack.enter_context(patch.dict(os.environ, {"HOTEL_DB": str(db), "HOTEL_OUTPUT": str(output), "HOTEL_ENGINE": str(ENGINE),
                                                  **overrides}))
        for key in ("TOTAL_TTL_SEC", "STAGE1_TTL_SEC", "STAGE2_TTL_SEC", "STAGE3_TTL_SEC"):
            if key not in overrides:
                os.environ.pop(key, None)
        clients = tuple(stack.enter_context(TestClient(app)) for app in (inventory, pricing, finance))
        yield (db, output, *clients)


def clock(db, **adjustments):
    with transaction(db, write=bool(adjustments)) as conn:
        if adjustments:
            conn.execute(f"UPDATE session_state SET {', '.join(f'{key} = ?' for key in adjustments)}", tuple(adjustments.values()))
        return dict(session(conn))


def payload(plans, step):
    actions = (items[step] for items in plans)
    return {"round": ROUNDS[step], "rates": {room: {"direct_price": tiers[d], "ota_price": tiers[o], "overbook_cap": cap}
                                            for room, tiers, (d, o, cap) in zip(ROOMS, PRICES, actions)}}


def release_all(inventory_client):
    for row in inventory_client.get(RESERVATIONS).json()["reservations"]:
        if row["status"] == "UNPAID_OVERDUE":
            response = inventory_client.post(f"{RESERVATIONS}/{row['id']}/release")
            assert response.status_code == 200, response.text


def view_references(inventory_client, pricing_client):
    for client, route in ((inventory_client, MAP), (pricing_client, HISTORY)):
        response = client.get(route)
        assert response.status_code == 200, response.text


def finish(pricing_client, finance_client, plans):
    for step in range(3):
        response = pricing_client.post(PUBLISH, json=payload(plans, step))
        assert response.status_code == 200, response.text
    for route in (CONFIRM, EXPORT):
        response = finance_client.post(route)
        assert response.status_code == 200, response.text


def reserve_ports():
    with ExitStack() as stack:
        sockets = [stack.enter_context(socket.socket()) for _ in range(3)]
        for sock in sockets:
            sock.bind(("127.0.0.1", 0))
        return [sock.getsockname()[1] for sock in sockets]


class Stack:
    """Start three real listener processes for the reference solution."""

    def __enter__(self):
        compile_engine()
        self.context = ExitStack()
        self.path = Path(self.context.enter_context(tempfile.TemporaryDirectory(dir=LOCAL)))
        self.db, self.output = setup_directory(self.path)
        ports = reserve_ports()
        self.bases = [f"http://127.0.0.1:{port}" for port in ports]
        self.env = os.environ.copy()
        dependencies = [*map(str, DEP_DIRS), *filter(None, [self.env.get("PYTHONPATH")])]
        self.env.update(HOTEL_DB=str(self.db), HOTEL_OUTPUT=str(self.output), HOTEL_ENGINE=str(ENGINE),
                        HOTEL_BASES=",".join(self.bases), VERIFIER_DIR=str(self.path / "verifier"),
                        PYTHONPATH=os.pathsep.join(dependencies), PYTHONDONTWRITEBYTECODE="1")
        processes = []
        log_path = self.path / "uvicorn.log"
        self.log = self.context.enter_context(log_path.open("w", encoding="utf-8"))
        try:
            for service, port in zip(("inventory", "pricing", "finance"), ports):
                command = [sys.executable, "-m", "uvicorn", f"portals:{service}", "--host", "127.0.0.1", "--port", str(port)]
                process = subprocess.Popen(command, cwd=SERVICE_PATH, env=self.env, stdout=self.log, stderr=self.log)
                processes.append(process)
                self.context.callback(self.stop, process)
            for base, process in zip(self.bases, processes):
                deadline = time.monotonic() + 10
                while process.poll() is None and time.monotonic() < deadline:
                    try:
                        with urlopen(base + "/health", timeout=0.5):
                            break
                    except OSError:
                        time.sleep(.025)
                else:
                    raise RuntimeError(log_path.read_text(encoding="utf-8", errors="replace"))
        except BaseException:
            self.context.close()
            raise
        return self

    def grade(self):
        subprocess.run([sys.executable, str(ROOT / "tests" / "grade.py")], env=self.env, check=True, capture_output=True, timeout=15)
        return json.loads((self.path / "verifier" / "grading.json").read_text(encoding="utf-8"))

    def __exit__(self, *exc):
        self.context.close()

    @staticmethod
    def stop(process):
        if process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
