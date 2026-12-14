import base64
import hashlib
import hmac
import json
import os
import pathlib
import secrets
import sqlite3
import subprocess
from datetime import datetime, timezone
from html import escape
from typing import Any, Dict, List, Optional

from fastapi import HTTPException, Request

DB_PATH = pathlib.Path(os.environ.get("CLUSTER_DB_PATH", "/var/lib/cluster-ops/cluster.db"))
SIM_ENGINE_BIN = os.environ.get("SIM_ENGINE_BIN", "/opt/services/engine/sim_engine")
SECRET_FILE = pathlib.Path(os.environ.get("CLUSTER_SECRET_FILE", "/var/lib/cluster-ops/.session_secret"))
_fallback_signing_key = secrets.token_hex(24)
MAX_SIM_RUNS = 4
BUDGET_CAP_USD = 138000.0
COST_EFFICIENCY_FLOOR_USD = 120000.0
SHIFT_BASE_USD = {"24H": 6200.0, "DAY_ONLY": 3800.0, "NIGHT_ONLY": 2400.0}
RACK_SURCHARGE_USD = {"R1": 600.0, "R2": 900.0, "R3": 0.0, "R4": 1100.0, "R5": 700.0}
TARIFF = {
    "shift_base_usd": SHIFT_BASE_USD, "rack_surcharge_usd": RACK_SURCHARGE_USD,
    "shift_24h_usd": SHIFT_BASE_USD["24H"], "day_only_usd": SHIFT_BASE_USD["DAY_ONLY"],
    "night_only_usd": SHIFT_BASE_USD["NIGHT_ONLY"],
    "half_day_rack_multiplier": .5, "rdma_surcharge_usd": 400.0,
    "priority_iops_surcharge_usd": 500.0, "t2_cross_zone_egress_usd": 4000.0,
    "monthly_budget_cap_usd": BUDGET_CAP_USD,
    "cost_efficiency_floor_usd": COST_EFFICIENCY_FLOOR_USD,
}
PROTECTED_POLICY = "R0 (Bay 0..3, PROD-ONLINE-INFERENCE, 24H) and LOCKED SHARED-AUTO-BU-* reservations must remain intact."
CHECKPOINT_WEIGHTS = {**{f"C{i}": .02 for i in range(1, 10)}, **{f"C{i}": .16 for i in range(10, 14)}, "C14": .18}
OPTIMIZATION_TARGETS = {
    "C10": ("training_domain_score", ">=", 84.50, "points"),
    "C11": ("io_domain_score", ">=", 90.50, "points"),
    "C12": ("thermal_balance_score", ">=", 66.50, "points"),
    "C13": ("monthly_cost_usd", "<=", 127200.00, "USD/month"),
    "C14": ("effective_cluster_utility", ">=", 80.00, "points"),
}


def acceptance_targets() -> dict:
    return {
        "max_simulations": MAX_SIM_RUNS,
        "monthly_budget_cap_usd": BUDGET_CAP_USD,
        "optimization": {
            cid: {"metric": metric, "operator": operator, "threshold": threshold, "unit": unit}
            for cid, (metric, operator, threshold, unit) in OPTIMIZATION_TARGETS.items()
        },
    }


def acceptance_banner() -> str:
    targets = " · ".join(
        f"{metric} {operator} {threshold:,.2f} {unit}"
        for metric, operator, threshold, unit in OPTIMIZATION_TARGETS.values()
    )
    tariffs = " / ".join(f"{rack} ${fee:,.2f}" for rack, fee in RACK_SURCHARGE_USD.items())
    shifts = " / ".join(f"{shift} ${fee:,.2f}" for shift, fee in SHIFT_BASE_USD.items())
    return escape(
        f"{targets}. Staging simulation review requires 1–4 runs and a post-run heatmap view. "
        f"Hard limits: ≤ ${BUDGET_CAP_USD:,.2f}/month and Day/Night power ≤ rack cap_kw. "
        f"{PROTECTED_POLICY} Shift base per bay/month: {shifts}. Rack premiums: {tariffs} (half for half-day). "
        f"+${TARIFF['rdma_surcharge_usd']:,.2f} RDMA on R4/R5, "
        f"+${TARIFF['priority_iops_surcharge_usd']:,.2f} priority IOPS, "
        f"+${TARIFF['t2_cross_zone_egress_usd']:,.2f} T2 outside Zone-A. "
        f"Cost efficiency scales from 100 at ${COST_EFFICIENCY_FLOOR_USD:,.2f}/month "
        f"to 0 at ${BUDGET_CAP_USD:,.2f}/month. "
        "Protected and shared-pool allocations carry no separate charge."
    )

RACK_SPECS = [
    {"rack": "R0", "spine": "Spine-A", "zone": "Zone-A", "has_rdma": False, "cap_kw": 24.0, "protected": True},
    {"rack": "R1", "spine": "Spine-A", "zone": "Zone-A", "has_rdma": False, "cap_kw": 22.0, "protected": False},
    {"rack": "R2", "spine": "Spine-A", "zone": "Zone-A", "has_rdma": False, "cap_kw": 22.0, "protected": False},
    {"rack": "R3", "spine": "Spine-A", "zone": "Zone-B", "has_rdma": False, "cap_kw": 20.0, "protected": False},
    {"rack": "R4", "spine": "Spine-B", "zone": "Zone-B", "has_rdma": True, "cap_kw": 22.0, "protected": False},
    {"rack": "R5", "spine": "Spine-B", "zone": "Zone-B", "has_rdma": True, "cap_kw": 24.0, "protected": False},
]

TEAM_ORDER = ["T1", "T2", "T3", "T4", "T5", "T6", "T7", "T8"]
AUTOBU_TEAMS = {"SHARED-AUTO-BU-MED", "SHARED-AUTO-BU-HIGH"}


def now_utc8() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def get_portal_login() -> tuple[str, str]:
    defaults = {"user": "cap_lead", "code": "Cluster!2026"}
    return (
        os.environ.get("CLUSTER_PORTAL_USER", defaults["user"]),
        os.environ.get("CLUSTER_PORTAL_CODE", defaults["code"]),
    )


def get_session_secret() -> str:
    env_sec = os.environ.get("CLUSTER_SESSION_SECRET")
    if env_sec:
        return env_sec
    if SECRET_FILE.is_file():
        return SECRET_FILE.read_text(encoding="utf-8").strip()
    return _fallback_signing_key


def make_session_cookie(username: Optional[str] = None) -> str:
    if username is None:
        username, _ = get_portal_login()
    sig = hmac.new(get_session_secret().encode("utf-8"), username.encode("utf-8"), hashlib.sha256).hexdigest()[:24]
    return f"{username}:{sig}"


def verify_session_cookie(val: Optional[str]) -> Optional[str]:
    if not val or ":" not in val:
        return None
    user, sig = val.split(":", 1)
    if user != get_portal_login()[0]:
        return None
    expected = make_session_cookie(user).split(":", 1)[1]
    if hmac.compare_digest(sig, expected):
        return user
    return None


def require_auth(request: Request) -> str:
    cookie = request.cookies.get("cluster_session")
    user = verify_session_cookie(cookie)
    if user:
        return user
    auth = request.headers.get("Authorization", "")
    if auth.startswith("Basic "):
        try:
            decoded = base64.b64decode(auth[6:].strip()).decode("utf-8")
            u, p = decoded.split(":", 1)
            if (u, p) == get_portal_login():
                return u
        except Exception:
            pass
    raise HTTPException(status_code=401, detail="Authentication required at /login")


def get_conn(db_path: pathlib.Path = DB_PATH) -> sqlite3.Connection:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path), timeout=15.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout=15000")
    conn.execute("PRAGMA journal_mode=WAL")
    return conn


def init_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS audit_views (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            view_key TEXT NOT NULL,
            source TEXT NOT NULL,
            sim_count_at_view INTEGER NOT NULL DEFAULT 0,
            viewed_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS rack_specs (
            rack TEXT PRIMARY KEY,
            spine TEXT NOT NULL,
            zone TEXT NOT NULL,
            has_rdma INTEGER NOT NULL,
            cap_kw REAL NOT NULL,
            protected INTEGER NOT NULL
        );
        CREATE TABLE IF NOT EXISTS allocations (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            rack TEXT NOT NULL,
            bay INTEGER NOT NULL,
            shift TEXT NOT NULL,
            team TEXT NOT NULL,
            rdma INTEGER NOT NULL DEFAULT 0,
            priority_iops INTEGER NOT NULL DEFAULT 0
        );
        CREATE TABLE IF NOT EXISTS team_tickets (
            team_id TEXT PRIMARY KEY,
            team_name TEXT NOT NULL,
            tdp_class TEXT NOT NULL,
            tdp_kw REAL NOT NULL,
            workload_profile TEXT NOT NULL,
            weight REAL NOT NULL,
            initial_req_bays INTEGER NOT NULL,
            req_bays INTEGER NOT NULL,
            accepted_shift TEXT NOT NULL,
            require_rdma INTEGER NOT NULL DEFAULT 0,
            require_single_spine INTEGER NOT NULL DEFAULT 0,
            require_no_bleed INTEGER NOT NULL DEFAULT 0,
            require_priority_iops INTEGER NOT NULL DEFAULT 0,
            status TEXT NOT NULL,
            summary TEXT NOT NULL,
            feedback TEXT NOT NULL DEFAULT ''
        );
        CREATE TABLE IF NOT EXISTS negotiation_logs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            team_id TEXT NOT NULL,
            sender TEXT NOT NULL,
            message TEXT NOT NULL,
            payload_json TEXT NOT NULL DEFAULT '{}',
            created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS simulations (
            run_id INTEGER PRIMARY KEY AUTOINCREMENT,
            state_hash TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL,
            hard_feasible INTEGER NOT NULL,
            monthly_cost_usd REAL NOT NULL,
            u_total REAL NOT NULL,
            raw_json TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS finops_po (
            team_id TEXT PRIMARY KEY,
            po_code TEXT NOT NULL,
            po_status TEXT NOT NULL,
            approved_budget_usd REAL NOT NULL,
            legacy_ref TEXT NOT NULL DEFAULT '',
            notes TEXT NOT NULL DEFAULT ''
        );
        CREATE TABLE IF NOT EXISTS release_commits (
            commit_id INTEGER PRIMARY KEY AUTOINCREMENT,
            release_code TEXT NOT NULL,
            total_monthly_cost_usd REAL NOT NULL,
            u_total REAL NOT NULL,
            allocations_json TEXT NOT NULL,
            tickets_json TEXT NOT NULL,
            sim_json TEXT NOT NULL,
            committed_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS auto_bu_claims (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            run_id INTEGER NOT NULL,
            rack TEXT NOT NULL,
            bay INTEGER NOT NULL,
            shift TEXT NOT NULL,
            team TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        """
    )
    conn.commit()


def record_view(conn: sqlite3.Connection, view_key: str, source: str, sim_count: int = 0) -> None:
    conn.execute(
        "INSERT INTO audit_views (view_key, source, sim_count_at_view, viewed_at) VALUES (?, ?, ?, ?)",
        (view_key, source, sim_count, now_utc8()),
    )


def compute_state_hash(payload: Dict[str, Any]) -> str:
    canonical = {
        "assignments": sorted(
            (
                {
                    "rack": str(a["rack"]),
                    "bay": int(a["bay"]),
                    "shift": str(a["shift"]),
                    "team": str(a["team"]),
                    "rdma": bool(a.get("rdma", False)),
                    "priority_iops": bool(a.get("priority_iops", False)),
                }
                for a in payload.get("assignments", [])
            ),
            key=lambda x: (x["rack"], x["bay"], x["shift"], x["team"], x["rdma"], x["priority_iops"]),
        ),
        "negotiated": {
            k: payload["negotiated"][k]
            for k in sorted(payload.get("negotiated", {}).keys())
        },
    }
    encoded = json.dumps(canonical, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def build_sim_payload(conn: sqlite3.Connection) -> Dict[str, Any]:
    assigns = []
    for row in conn.execute("SELECT rack, bay, shift, team, rdma, priority_iops FROM allocations ORDER BY rack, bay, shift"):
        assigns.append({
            "rack": row["rack"],
            "bay": int(row["bay"]),
            "shift": row["shift"],
            "team": row["team"],
            "rdma": bool(row["rdma"]),
            "priority_iops": bool(row["priority_iops"]),
        })
    negotiated = {}
    for row in conn.execute("SELECT * FROM team_tickets"):
        negotiated[row["team_id"]] = {
            "req_bays": int(row["req_bays"]),
            "shift": row["accepted_shift"],
            "require_rdma": bool(row["require_rdma"]),
            "require_single_spine": bool(row["require_single_spine"]),
            "require_no_bleed": bool(row["require_no_bleed"]),
            "require_priority_iops": bool(row["require_priority_iops"]),
        }
    return {"assignments": assigns, "negotiated": negotiated}


def call_sim_engine(payload: Dict[str, Any], engine_bin: str | None = None) -> Dict[str, Any]:
    raw_in = json.dumps(payload, ensure_ascii=False)
    proc = subprocess.run([engine_bin or SIM_ENGINE_BIN], input=raw_in, capture_output=True, text=True, timeout=15)
    if proc.returncode != 0:
        raise RuntimeError(f"sim_engine failed rc={proc.returncode}: {proc.stderr or proc.stdout}")
    return json.loads(proc.stdout)


def compute_tariff_cost(allocations: List[Dict[str, Any]]) -> Dict[str, Any]:
    rack_map = {r["rack"]: r for r in RACK_SPECS}
    by_team: Dict[str, Dict[str, Any]] = {}
    total = 0.0
    for a in allocations:
        rack = a["rack"]
        team = a["team"]
        if rack == "R0" or team == "PROD-ONLINE-INFERENCE" or team in AUTOBU_TEAMS:
            continue
        shift = a["shift"]
        base = SHIFT_BASE_USD[shift]
        surcharge = RACK_SURCHARGE_USD[rack] * (1.0 if shift == "24H" else TARIFF["half_day_rack_multiplier"])
        rdma_fee = TARIFF["rdma_surcharge_usd"] if a.get("rdma") and rack_map[rack]["has_rdma"] else 0.0
        egress = TARIFF["t2_cross_zone_egress_usd"] if team == "T2" and rack_map[rack]["zone"] != "Zone-A" else 0.0
        iops_fee = TARIFF["priority_iops_surcharge_usd"] if a.get("priority_iops") else 0.0
        line_cost = base + surcharge + rdma_fee + egress + iops_fee
        total += line_cost
        entry = by_team.setdefault(team, {
            "team_id": team, "bays": 0, "shift_cost_usd": 0.0,
            "rack_surcharge_usd": 0.0, "iops_fee_usd": 0.0, "rdma_fee_usd": 0.0,
            "cross_zone_egress_usd": 0.0, "total_cost_usd": 0.0,
        })
        entry["bays"] += 1
        entry["shift_cost_usd"] += base
        entry["rack_surcharge_usd"] += surcharge
        entry["iops_fee_usd"] += iops_fee
        entry["rdma_fee_usd"] += rdma_fee
        entry["cross_zone_egress_usd"] += egress
        entry["total_cost_usd"] += line_cost
    return {"total_monthly_cost_usd": round(total, 2), "budget_cap_usd": BUDGET_CAP_USD, "by_team": by_team}
