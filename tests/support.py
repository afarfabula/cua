"""Shared fixtures for the engine, API evidence and verifier."""
import atexit
from functools import lru_cache
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "environment" / "services"), str(ROOT / "solution")]

from archive import SMS_LOGS, build_history
from catalog import COMPLAINTS, DOCTORS, HANDOVER, PATIENTS, PHOTOS, SESSIONS, VIP
import clinic_store as store
from engine import run

CATALOG = {"doctors": DOCTORS, "sessions": SESSIONS, "patients": PATIENTS, "vip": VIP}
DECISION = "APPROVE_SWAP"


@lru_cache
def assets():
    directory = TemporaryDirectory(prefix="clinic9-")
    atexit.register(directory.cleanup)
    root = Path(directory.name)
    executable = root / ("clinic9.exe" if os.name == "nt" else "clinic9")
    subprocess.run(["gcc", "-std=c99", "-O2", "-Wall", "-Wextra", "-Werror", "-s",
                    str(ROOT / "environment" / "engine" / "clinic9_engine.c"), "-o", str(executable)],
                   cwd=ROOT, check=True, capture_output=True)
    clean = root / "clean.db"
    store.initialize(clean, executable)
    return directory, executable, clean


def blank(path):
    _, engine, clean = assets()
    output = path / "output"
    output.mkdir()
    live = path / "live.db"
    shutil.copyfile(clean, live)
    return live, clean, output, engine


def record_probe(db, inputs, engine):
    ordinal = inputs["probes"]
    result = run(**inputs, executable=engine)
    event_seq = store.event(db, "SIMULATED", {"ordinal": ordinal})
    db.execute("INSERT INTO simulations VALUES (?, ?, ?, ?)",
               (ordinal, event_seq, store.encoded(inputs), store.encoded(result)))
    return result


def publish(paths, initial, final, release, probes=2, alternatives=(), decision=DECISION):
    """Materialize verifier fixtures, including deliberately invalid forensic states."""
    live, _, output, engine = paths
    with store.transaction(write=True, path=live) as db:
        for ordinal in range(1, probes + 1):
            a, b, r = alternatives[ordinal - 1] if alternatives else (initial, final, release)
            record_probe(db, dict(initial=a, final=b, decision=decision, release=r, probes=ordinal), engine)
        wave = run(initial, mode="push", executable=engine)
        store.event(db, "WAVE1_PUSHED", {"assignments": initial})
        store.set_assignments(db, 1, initial)
        for ticket in store.ticket_specs(wave):
            ticket_id = ticket["ticket_id"]
            action = (decision if ticket_id == store.SWAP_ID else
                      "CLAIM_RELEASE" if ticket_id == store.RELEASE_ID else "ACKNOWLEDGE")
            if ticket_id == store.RELEASE_ID and not release:
                raise ValueError("A generated release ticket must be claimed")
            db.execute("INSERT INTO tickets VALUES (:ticket_id, :kind, :patient_group_id, :session_id, :action)",
                       dict(ticket, action=action))
            store.event(db, "TICKET_RESOLVED", {"ticket_id": ticket_id, "action": action})
        store.event(db, "WAVE2_SUBMITTED", {"assignments": final})
        store.set_assignments(db, 2, final)
        db.execute("UPDATE state SET wave1_pushed=1, wave2_submitted=1, probes_used=? WHERE id=1", (probes,))
        result = store.evaluate(db, executable=engine)
        db.execute("UPDATE state SET evaluation=? WHERE id=1", (store.encoded(result),))
        report = store.summary(db, result)
        db.execute("INSERT INTO receipts (fingerprint, summary) VALUES (?, ?)",
                   (store.fingerprint(db, result), store.encoded(report)))
        store.write_exports(output, store.rows(db), report)
    return result


class PublicObservations:
    """Read-only public HTTP fixture for portable inference tests."""

    def __init__(self):
        _, engine, _ = assets()
        self.history = build_history(engine)

    def call(self, service, path, payload=None, binary=False):
        if binary:
            assert service == "desk" and path in {p["url"] for p in PHOTOS}
            return (ROOT / "environment" / "services" / path.lstrip("/")).read_bytes()
        assert payload is None
        return {
            ("his", "/api/his/catalog"): CATALOG,
            ("desk", "/api/desk/history"): self.history,
            ("desk", "/api/desk/sms-logs"): SMS_LOGS,
            ("desk", "/api/desk/handover"): {"images": PHOTOS, "notes": HANDOVER},
            ("desk", "/api/desk/complaints"): COMPLAINTS,
        }[service, path]
