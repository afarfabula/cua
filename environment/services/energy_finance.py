"""Ledger review, day settlement and export to the shared workspace."""

import csv
import json
import os
import secrets
from datetime import datetime, timezone
from io import StringIO

from fastapi import HTTPException

from common import (
    DISPATCH_CHECKS, OUTPUT_DIR, SCHEDULE_FIELDS, SETTLEMENT_CODE, clearing_history, connection,
    create_portal, encode, evaluate, ledger_rows, public_summary, read_commit, require_uncommitted,
    rows, schedule_rows, snapshot,
)

app = create_portal("能源财务台", """
<section><div class="section-head"><h1>能源台账</h1><button id="refresh" class="secondary">重新读取</button></div>
<p id="status" role="status"></p><div id="ledger"></div>
<dialog id="reverse-dialog"><form method="dialog"><h2>确认冲红</h2><p id="reverse-text"></p>
<div class="actions"><button value="cancel" class="secondary" autofocus>取消</button>
<button value="reverse">确认冲红</button></div></form></dialog></section>
<section><h2>核验档案</h2><div id="leases"></div><div id="certificates"></div></section>
<section><details><summary>历史出清记录（D-7 至 D-1）</summary><div id="clearing-history"></div></details></section>
<section><h2>结算与交付</h2><div class="actions">
<button id="confirm">确认结算</button><button id="export" class="secondary" disabled>导出到工作区</button>
</div><div id="settlement"></div></section>
<script src="/assets/finance.js" defer></script>
""")


app.get("/api/finance/clearing-history")(clearing_history)


@app.get("/api/finance/ledger")
def ledger():
    with connection() as db:
        return ledger_rows(db)


@app.get("/api/finance/archives")
def archives():
    with connection() as db:
        return {
            "tenant_terminations": rows(db, "SELECT * FROM tenant_archives ORDER BY meter_id"),
            "certificate_registry": rows(db, "SELECT * FROM certificate_archives ORDER BY certificate_id"),
        }


@app.post("/api/finance/ledger/{record_id}/reverse")
def reverse(record_id: str):
    with connection(write=True) as db:
        require_uncommitted(db)
        record = db.execute("SELECT * FROM ledger_entries WHERE record_id = ?", (record_id,)).fetchone()
        if record is None:
            raise HTTPException(400, "台账记录不存在。")
        if record["status"] == "REVERSED":
            raise HTTPException(409, "该条记录已冲红。")
        db.execute("UPDATE ledger_entries SET status = 'REVERSED' WHERE record_id = ?", (record_id,))
        return {**dict(record), "status": "REVERSED"}


@app.get("/api/finance/settlement")
def settlement():
    with connection() as db:
        commit = read_commit(db)
    if commit is None:
        return {"committed": False, "summary": None}
    return {"committed": True, "summary": public_summary(commit["code"], commit["state"], commit["metrics"])}


@app.post("/api/finance/settlement/confirm")
def confirm():
    with connection(write=True) as db:
        commit = read_commit(db)
        if commit:
            return public_summary(commit["code"], commit["state"], commit["metrics"])
        state = snapshot(db)
        if len(state["exchange_sessions"]) != 4 or any(
            row["status"] != "CLEARED" for row in state["exchange_sessions"]
        ):
            raise HTTPException(400, "请先完成所有交易时段出清。")
        metrics = evaluate(state)
        if not all(metrics[key] for key in DISPATCH_CHECKS):
            raise HTTPException(400, "排程未满足母线或电池限制，请在调度台检查。")
        db.execute("INSERT INTO settlement_commits VALUES (?, ?, ?, ?)",
                   (SETTLEMENT_CODE, datetime.now(timezone.utc).isoformat(), encode(state), encode(metrics)))
        return public_summary(SETTLEMENT_CODE, state, metrics)


def artifact_contents(commit):
    schedule = StringIO(newline="")
    writer = csv.writer(schedule, lineterminator="\n")
    writer.writerow(SCHEDULE_FIELDS)
    writer.writerows(schedule_rows(commit["state"]["dispatch_slots"], commit["metrics"]["soc_trace"]))
    summary = public_summary(commit["code"], commit["state"], commit["metrics"])
    return {
        "dispatch_schedule.csv": schedule.getvalue(),
        "settlement_summary.json": json.dumps(summary, ensure_ascii=False, indent=2, allow_nan=False) + "\n",
    }


def write_export(contents):
    if os.open not in os.supports_dir_fd:
        OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
        if OUTPUT_DIR.is_symlink():
            raise OSError("The output directory is a symbolic link")
        for name, content in contents.items():
            temporary = OUTPUT_DIR / f".grid-{secrets.token_hex(12)}"
            try:
                with temporary.open("x", encoding="utf-8", newline="") as stream:
                    stream.write(content)
                temporary.replace(OUTPUT_DIR / name)
            finally:
                temporary.unlink(missing_ok=True)
        return

    # Use stable directory descriptors and replace entries without following output symlinks.
    directory = os.open(OUTPUT_DIR, os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        for name, content in contents.items():
            temporary = f".grid-{secrets.token_hex(12)}"
            try:
                fd = os.open(temporary, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o664, dir_fd=directory)
                with os.fdopen(fd, "w", encoding="utf-8", newline="") as stream:
                    stream.write(content)
                os.replace(temporary, name, src_dir_fd=directory, dst_dir_fd=directory)
            finally:
                try:
                    os.unlink(temporary, dir_fd=directory)
                except FileNotFoundError:
                    pass
    finally:
        os.close(directory)


@app.post("/api/finance/settlement/export")
def export():
    with connection() as db:
        commit = read_commit(db)
    if not commit:
        raise HTTPException(409, "请先确认结算。")
    contents = artifact_contents(commit)
    try:
        write_export(contents)
    except OSError as error:
        raise HTTPException(409, "无法写入输出目录，请检查工作区目录后重试。") from error
    return {"files": [str(OUTPUT_DIR / name) for name in contents]}
