"""Typed wire adapter for the authoritative integer engine."""
import json
import os
import subprocess

from catalog import CONTINUITY, DOCTORS, FEATURES, MDT, PATIENTS, SESSIONS, TRACKS

SLOTS = tuple(s["session_id"] for s in SESSIONS)
GROUPS = tuple(p["patient_group_id"] for p in PATIENTS)
WAVE1 = frozenset(p["patient_group_id"] for p in PATIENTS if p["wave"] == 1)
DECISIONS = (None, "APPROVE_SWAP", "KEEP_FIXED")
VIOLATIONS = {
    1: "COVERAGE", 2: "SESSION_CAPACITY", 4: "VISUAL_ACCESS",
    8: "HANDOVER_RESTRICTION", 16: "WAVE1_LOCK", 32: "TICKET_ACTION",
}
HIS_VIOLATION_MASK = 1 | 2 | 16 | 32


def run(initial=None, final=None, *, decision=None, release=False, probes=0,
        mode="evaluate", catalog=None, executable=None):
    doctors, sessions, patients = catalog or (DOCTORS, SESSIONS, PATIENTS)
    lines = [[("evaluate", "push", "archive").index(mode)]]
    lines.extend([d[f] for f in FEATURES] for d in doctors)
    lines.extend([s["session_cap"], s["base_minutes"]] for s in sessions)
    for p in patients:
        lines.append([
            TRACKS.index(p["track"]), p["wave"], p["cohort_size"], p["consult_mins"],
            ("low", "mid", "high").index(p["wait_sensitivity"]), int(p["fragile_mobility"]),
            int(p["fasting_lab"]), int(p["cardiac_stress"]),
            MDT.index(p["mdt_pair_code"]) if p["mdt_pair_code"] else -1,
            CONTINUITY.index(p["continuity_code"]) if p["continuity_code"] else -1,
            ("NONE", "INIT", "FOLLOWUP").index(p["continuity_role"]),
        ])
    for schedule in (initial or {}, final or {}):
        lines.append([SLOTS.index(schedule[p]) if p in schedule else -1 for p in GROUPS])
    lines.append([DECISIONS.index(decision), int(release), probes])
    wire = "\n".join(" ".join(map(str, row)) for row in lines) + "\n"
    binary = executable or os.environ.get("CLINIC_ENGINE", "/opt/clinic9/bin/clinic9_engine")
    response = subprocess.run([str(binary)], input=wire, text=True, check=True,
                              capture_output=True, timeout=5)
    result = json.loads(response.stdout)
    if result.get("engine") != "CLINIC9":
        raise ValueError("Unexpected engine response")
    return result


def violation_names(result, *, mask=-1):
    return [name for bit, name in VIOLATIONS.items() if result["violations"] & mask & bit]


def public_result(result):
    return {
        **{f"net_{t.lower()}": x["net"] for t, x in zip(TRACKS, result["tracks"])},
        **{k: result[k] for k in ("overtime_loss", "cancel_loss", "probe_cost", "total_net_revenue")},
        "hard_violations": violation_names(result, mask=HIS_VIOLATION_MASK),
    }
