"""Build the live database and the read-only reference state from the native engine."""

import json
import os
import secrets
import shutil
import sqlite3
import sys
from pathlib import Path

# The image installs this script beside the services. Support direct source runs too.
if not Path(__file__).with_name("native_market.py").is_file():
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "services"))

from native_market import WINDOWS, encode, engine, public_clearing

GRID_DB = Path(os.environ.get("GRID_DB_PATH", "/var/lib/grid-ops/grid.db"))
BASELINE_DB = Path(os.environ.get("BASELINE_DB_PATH", "/var/lib/grid-ops/baseline.db"))
TRUTH = Path(os.environ.get("TRUTH_PATH", "/opt/services/ground_truth.json"))

C_STAR = 153225.20016
C_NAIVE = 155790.77232

SCHEMA = """
CREATE TABLE buses (
    bus_id TEXT PRIMARY KEY, name TEXT NOT NULL, reference_mw REAL NOT NULL,
    locked INTEGER NOT NULL CHECK (locked IN (0, 1))
);
CREATE TABLE park_profile (
    slot INTEGER PRIMARY KEY CHECK (slot BETWEEN 0 AND 95),
    net_mw REAL NOT NULL, pv_mw REAL NOT NULL
);
CREATE TABLE battery_curve (
    sample INTEGER PRIMARY KEY, efficiency REAL NOT NULL
);
CREATE TABLE dispatch_slots (
    slot INTEGER PRIMARY KEY CHECK (slot BETWEEN 0 AND 95),
    power_mw REAL NOT NULL, bus0_mw REAL NOT NULL
);
CREATE TABLE exchange_sessions (
    window TEXT PRIMARY KEY,
    sequence INTEGER NOT NULL UNIQUE CHECK (sequence BETWEEN 1 AND 4),
    status TEXT NOT NULL CHECK (status IN ('OPEN', 'LOCKED', 'CLEARED')),
    clearing_json TEXT,
    CHECK ((status = 'CLEARED') = (clearing_json IS NOT NULL))
);
CREATE TABLE market_state (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    aggression_count INTEGER NOT NULL CHECK (aggression_count BETWEEN 0 AND 3)
);
CREATE TABLE exchange_audit (
    event_id INTEGER PRIMARY KEY, window TEXT NOT NULL UNIQUE REFERENCES exchange_sessions(window),
    event_type TEXT NOT NULL CHECK (event_type = 'cleared'),
    bid_json TEXT NOT NULL, clearing_json TEXT NOT NULL
);
CREATE TABLE historical_clearings (
    day_offset INTEGER NOT NULL CHECK (day_offset BETWEEN -7 AND -1),
    sequence INTEGER NOT NULL CHECK (sequence BETWEEN 1 AND 4),
    opening_orderbook_json TEXT NOT NULL, bid_json TEXT NOT NULL, clearing_json TEXT NOT NULL,
    PRIMARY KEY (day_offset, sequence)
);
CREATE TRIGGER exchange_audit_no_replace BEFORE INSERT ON exchange_audit
    WHEN EXISTS (SELECT 1 FROM exchange_audit WHERE event_id = NEW.event_id OR window = NEW.window)
    BEGIN SELECT RAISE(ABORT, 'Clearing history is immutable'); END;
CREATE TRIGGER exchange_audit_no_update BEFORE UPDATE ON exchange_audit
    BEGIN SELECT RAISE(ABORT, 'Clearing history is immutable'); END;
CREATE TRIGGER exchange_audit_no_delete BEFORE DELETE ON exchange_audit
    BEGIN SELECT RAISE(ABORT, 'Clearing history is immutable'); END;
CREATE TABLE ledger_entries (
    record_id TEXT PRIMARY KEY, category TEXT NOT NULL, reference TEXT NOT NULL,
    description TEXT NOT NULL, amount_cny REAL NOT NULL, green_mwh REAL NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('ACTIVE', 'REVERSED'))
);
CREATE TABLE tenant_archives (
    meter_id TEXT PRIMARY KEY, tenant TEXT NOT NULL, lease_ended TEXT NOT NULL, status TEXT NOT NULL
);
CREATE TABLE certificate_archives (
    certificate_id TEXT PRIMARY KEY, lot TEXT NOT NULL, green_mwh REAL NOT NULL,
    booked_on TEXT NOT NULL, status TEXT NOT NULL
);
CREATE TABLE settlement_commits (
    settlement_code TEXT PRIMARY KEY CHECK (settlement_code = 'STL-2026Q4-001'),
    committed_at TEXT NOT NULL, snapshot_json TEXT NOT NULL, metrics_json TEXT NOT NULL
);
"""

SEAL_HISTORY = """
CREATE TRIGGER historical_clearings_no_insert BEFORE INSERT ON historical_clearings
    BEGIN SELECT RAISE(ABORT, 'Historical clearings are read-only'); END;
CREATE TRIGGER historical_clearings_no_update BEFORE UPDATE ON historical_clearings
    BEGIN SELECT RAISE(ABORT, 'Historical clearings are read-only'); END;
CREATE TRIGGER historical_clearings_no_delete BEFORE DELETE ON historical_clearings
    BEGIN SELECT RAISE(ABORT, 'Historical clearings are read-only'); END;
"""

# Each day starts at the base book. Explicit limits model bids at the boundary.
HISTORICAL_BIDS = (
    ((44.99, 14, 410), (47.99, 10, 760), (30, 25), (58, 12)),
    ((45, 14, 409.99), (47.99, 10, 760), (32, 24), (57, 13)),
    ((45, 14, 410), (47.99, 10, 760), (32, 23), (59, 12)),
    ((44.99, 14, 410), (48, 10, 759.99), (33, 25), (58, 14)),
    ((44.99, 14, 410), (48, 10, 760), (34, 23.50), (61, 12)),
    ((39, 21, 410), (50, 11, 760), (30, 20.20), (61, 13)),
    ((43, 14, 365), (47.50, 12, 675), (35, 26), (56, 14)),
)

BUSES = [
    ("BUS-0", "UPS-CLEANROOM", 4.0, 1),
    ("BUS-1", "GENERAL", 2.5, 0),
    ("BUS-2", "FURNACE", 3.5, 0),
    ("BUS-3", "HVAC", 2.0, 0),
]

LEDGER = [
    ("BILL-2026-870", "METER", "PARK-MTR-01", "园区主关口计量服务", 6800.0, 0.0, "ACTIVE"),
    ("BILL-2026-874", "METER", "TENANT-MTR-03", "三号车间计量服务", 2400.0, 0.0, "ACTIVE"),
    ("TAR-2026-042", "TARIFF", "DEMAND-Q4", "四季度需量电价合同", 14000.0, 0.0, "ACTIVE"),
    ("TAR-2026-046", "TARIFF", "TOU-Q4", "四季度分时电价结算条款", 0.0, 0.0, "ACTIVE"),
    ("BILL-2026-881", "METER", "TENANT-MTR-07", "七号车间十一月电量抵扣", 18400.0, 0.0, "ACTIVE"),
    ("CERT-2026-412", "GREEN_CERT", "PV-GREEN-SEPT-DUP", "九月屋顶光伏批次 PV-GREEN-SEPT 抵扣", 0.0, 14.5, "ACTIVE"),
]


def covering_ask(tiers, quantity):
    available = 0.0
    for tier in tiers:
        available += tier["mwh"]
        if available >= quantity - 1e-6:
            return tier["ask_cny"]
    # When the bid exceeds opening depth, allow all displayed tiers to fill.
    return tiers[-1]["ask_cny"]


def historical_clearings():
    for day, bids in enumerate(HISTORICAL_BIDS, -7):
        history, aggression = [], 0
        for sequence, (window, (grid, green, *limits)) in enumerate(zip(WINDOWS, bids), 1):
            book = engine("get_orderbook", window=window, aggression_count=aggression)
            bid = {"grid_mwh": grid, "green_mwh": green}
            for product in ("grid", "green"):
                bid[f"{product}_limit_cny"] = covering_ask(book[product], bid[f"{product}_mwh"])
            if limits:
                product = "green" if sequence == 1 else "grid"
                bid[f"{product}_limit_cny"] = limits[0]
            clearing = engine("clear_window", window=window, bid=bid, history=history)
            history.append(clearing)
            aggression = clearing["aggression_count_after"]
            yield day, sequence, encode(book), encode(bid), encode(public_clearing(clearing, include_advisory=False))


def seed():
    profile = engine("get_profile")
    for path in (GRID_DB, BASELINE_DB, TRUTH):
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.exists():
            raise FileExistsError(f"Refusing to overwrite {path}")
    history = list(historical_clearings())
    with sqlite3.connect(GRID_DB) as db:
        db.executescript(SCHEMA)
        db.executemany("INSERT INTO buses VALUES (?, ?, ?, ?)", BUSES)
        db.executemany("INSERT INTO park_profile VALUES (?, ?, ?)", (
            (slot, *values) for slot, values in enumerate(profile["profile"])
        ))
        db.executemany("INSERT INTO battery_curve VALUES (?, ?)", enumerate(profile["efficiency"]))
        db.executemany("INSERT INTO dispatch_slots VALUES (?, 0, 4)", ((slot,) for slot in range(96)))
        db.executemany("INSERT INTO exchange_sessions VALUES (?, ?, ?, NULL)", (
            (window, sequence, "OPEN" if sequence == 1 else "LOCKED")
            for sequence, window in enumerate(WINDOWS, 1)
        ))
        db.execute("INSERT INTO market_state VALUES (1, 0)")
        db.executemany("INSERT INTO historical_clearings VALUES (?, ?, ?, ?, ?)", history)
        db.executemany("INSERT INTO ledger_entries VALUES (?, ?, ?, ?, ?, ?, ?)", LEDGER)
        db.executemany("INSERT INTO tenant_archives VALUES (?, ?, ?, ?)", [
            ("TENANT-MTR-07", "七号车间", "2026-10-31", "RETIRED"),
            ("TENANT-MTR-12", "十二号仓库", "2026-09-30", "RETIRED"),
        ])
        db.executemany("INSERT INTO certificate_archives VALUES (?, ?, ?, ?, ?)", [
            ("CERT-2026-389", "PV-GREEN-SEPT", 14.5, "2026-10-08", "BOOKED"),
            ("CERT-2026-405", "PV-GREEN-OCT", 12.0, "2026-11-07", "BOOKED"),
        ])
    db.executescript(SEAL_HISTORY)
    db.close()
    shutil.copyfile(GRID_DB, BASELINE_DB)
    TRUTH.write_text(json.dumps({"C_star": C_STAR, "C_naive": C_NAIVE}, indent=2) + "\n",
                     encoding="utf-8")
    key = GRID_DB.with_name("session.key")
    with key.open("x", encoding="ascii") as stream:
        stream.write(secrets.token_hex(32))
    key.chmod(0o640)


if __name__ == "__main__":
    seed()
