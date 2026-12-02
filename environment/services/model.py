import math
import os
import sqlite3
import time

DB = os.environ.get("DELIVERY_DB", "/var/lib/delivery-ops/delivery.db")
INIT = 1393926167
BASE_VALUES = [60, 45, 40, 30, 55, 65, 65, 65, 60, 60, 15, 60]
BASE_DEPOSITS = [35, 45, 20, 25, 20, 45, 25, 40, 25, 15, 65, 30, 35, 30, 25, 25, 30, 40, 15, 40, 25, 65, 30, 45, 40, 35, 20, 35, 30, 15, 20]
BLOCK_ADJUSTMENTS = {
    3: (45, "补计已复核的商户配送订单"),
    10: (65, "补录已确认的社区团购订单"),
}
CORRIDOR_ADJUSTMENTS = {
    10: (20, "共用装卸点启用，降低履约保证金"),
    21: (30, "复核后取消临时绕行保证金附加项"),
}
VALUES = [BLOCK_ADJUSTMENTS.get(b, (base,))[0] for b, base in enumerate(BASE_VALUES)]
DEPOSITS = [CORRIDOR_ADJUSTMENTS.get(e, (base,))[0] for e, base in enumerate(BASE_DEPOSITS)]
BOX = [
    (1 << (r*4+c)) | (1 << ((r+1)*4+c)) | (1 << (16+r*5+c)) | (1 << (17+r*5+c))
    for r in range(3) for c in range(4)
]
FULL = (1 << len(DEPOSITS)) - 1
TOTAL_TTL = float(os.environ.get("DELIVERY_TOTAL_TTL_SEC", 2400))
STAGE_TTL = {
    stage: float(os.environ.get(f"DELIVERY_STAGE{stage}_TTL_SEC", default))
    for stage, default in ((1, 600), (2, 1200), (3, 600))
}
OP_LIMITS = {"stage1_ops": 15, "invalid_strikes": 3, "confirm_ops": 2, "export_ops": 3}
QUOTA_REASON = {
    "stage1_ops": "勘察查询次数已用尽",
    "invalid_strikes": "违规操作已达上限，竞签席位已关闭",
    "confirm_ops": "协议确认次数已用尽",
    "export_ops": "文件导出次数已用尽",
}
STAGE_OPS = {1: ("stage1_ops",), 2: ("invalid_strikes",), 3: ("confirm_ops", "export_ops")}


def cid(edge):
    if edge < 16:
        return f"H_{edge//4}_{edge%4}"
    row, col = divmod(edge - 16, 5)
    return f"V_{row}_{col}"


def bid(block):
    return f"B{block//4}{block%4}"


class Connection(sqlite3.Connection):
    def __exit__(self, typ, value, tb):
        try:
            return super().__exit__(typ, value, tb)
        finally:
            self.close()


def connect():
    conn = sqlite3.connect(DB, timeout=30, factory=Connection)
    conn.row_factory = sqlite3.Row
    return conn


def init():
    os.makedirs(os.path.dirname(os.path.abspath(DB)), exist_ok=True)
    with connect() as conn:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.executescript(f"""
            CREATE TABLE IF NOT EXISTS corridors(
                id INTEGER PRIMARY KEY, corridor_id TEXT UNIQUE, owner TEXT,
                locked INTEGER, deposit_cny INTEGER
            );
            CREATE TABLE IF NOT EXISTS blocks(id INTEGER PRIMARY KEY, owner TEXT);
            CREATE TABLE IF NOT EXISTS claim_audit(
                seq INTEGER PRIMARY KEY AUTOINCREMENT, corridor_id TEXT,
                owner TEXT, deposit_cny INTEGER, captured TEXT
            );
            CREATE TRIGGER IF NOT EXISTS audit_no_update BEFORE UPDATE ON claim_audit
                BEGIN SELECT RAISE(ABORT, 'immutable'); END;
            CREATE TRIGGER IF NOT EXISTS audit_no_delete BEFORE DELETE ON claim_audit
                BEGIN SELECT RAISE(ABORT, 'immutable'); END;
            CREATE TABLE IF NOT EXISTS settlement(
                id INTEGER PRIMARY KEY, revision INTEGER, profit INTEGER
            );
            CREATE TABLE IF NOT EXISTS session_state(
                id INTEGER PRIMARY KEY CHECK (id=1),
                session_token TEXT, session_started_at REAL,
                stage1_started_at REAL, stage2_started_at REAL, stage3_started_at REAL,
                stage1_ops INTEGER NOT NULL DEFAULT 0 CHECK (stage1_ops BETWEEN 0 AND {OP_LIMITS["stage1_ops"]}),
                invalid_strikes INTEGER NOT NULL DEFAULT 0 CHECK (invalid_strikes BETWEEN 0 AND 3),
                bidding_locked INTEGER NOT NULL DEFAULT 0 CHECK (bidding_locked IN (0, 1)),
                confirm_ops INTEGER NOT NULL DEFAULT 0 CHECK (confirm_ops BETWEEN 0 AND 2),
                export_ops INTEGER NOT NULL DEFAULT 0 CHECK (export_ops BETWEEN 0 AND 3)
            );
        """)
        conn.execute("BEGIN IMMEDIATE")
        conn.execute("INSERT OR IGNORE INTO session_state(id) VALUES(1)")
        if conn.execute("SELECT COUNT(*) FROM corridors").fetchone()[0] == 0:
            conn.executemany(
                "INSERT INTO corridors VALUES(?,?,?,?,?)",
                [(e, cid(e), "LOCKED" if e == 4 else "MUNICIPAL" if INIT & (1 << e) else "OPEN",
                  int(e == 4), deposit) for e, deposit in enumerate(DEPOSITS)],
            )
            conn.executemany("INSERT INTO blocks VALUES(?,NULL)", [(b,) for b in range(len(BOX))])


def session(conn):
    return conn.execute("SELECT * FROM session_state WHERE id=1").fetchone()


def finished(conn):
    return not conn.execute("SELECT 1 FROM blocks WHERE owner IS NULL LIMIT 1").fetchone()


def start_session(now):
    with connect() as conn:
        if session(conn)["session_started_at"] is None:
            conn.execute("UPDATE session_state SET session_started_at=? WHERE id=1 AND session_started_at IS NULL",
                         (now,))


def anchor(conn, row, stage, now):
    column = f"stage{stage}_started_at"
    if (row[column] is None and now < row["session_started_at"] + TOTAL_TTL
            and (stage != 3 or finished(conn))):
        conn.execute(f"UPDATE session_state SET {column}=? WHERE id=1", (now,))
        return session(conn)
    return row


def window(row, stage, now=None, operation=None):
    now = time.time() if now is None else now
    started = row[f"stage{stage}_started_at"]
    stage_left = STAGE_TTL[stage] if started is None else started + STAGE_TTL[stage] - now
    total_left = row["session_started_at"] + TOTAL_TTL - now
    left = {name: OP_LIMITS[name] - row[name] for name in STAGE_OPS[stage]}
    reason = None
    if total_left <= 0:
        reason = "全场时间窗口已关闭"
    elif stage_left <= 0:
        reason = "当前阶段时间窗口已关闭"
    elif stage == 2 and row["bidding_locked"]:
        reason = QUOTA_REASON["invalid_strikes"] if not left["invalid_strikes"] else "竞签提交窗口已关闭"
    elif operation in left and not left[operation]:
        reason = QUOTA_REASON[operation]
    elif stage == 1 and not left["stage1_ops"]:
        reason = QUOTA_REASON["stage1_ops"]
    elif stage == 3 and not any(left.values()):
        reason = "协议确认及文件导出次数已用尽"
    ops = {1: left.get("stage1_ops"), 2: None,
           3: {"confirm": left.get("confirm_ops"), "export": left.get("export_ops")}}
    return {
        "stage": stage,
        "started": started is not None,
        "stage_remaining_sec": max(0, math.ceil(stage_left)),
        "total_remaining_sec": max(0, math.ceil(total_left)),
        "ops_remaining": ops[stage],
        "invalid_strikes_remaining": OP_LIMITS["invalid_strikes"] - row["invalid_strikes"],
        "closed": reason is not None,
        "closed_reason": reason,
    }
