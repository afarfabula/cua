import json
import os
from pathlib import Path

from fastapi import HTTPException
from fastapi.responses import FileResponse

import clinic_store as store
from web import app_for

app = app_for("医务核验与备案台", "audit", """
<section class="panel">
<h2>当前排班</h2><div id="audit-state"></div>
<div class="controls"><button id="verify" class="primary">核验并备案</button>
<button id="export">导出排班与汇总</button></div>
<div id="downloads"></div>
</section>
<section class="panel"><h2>最新核验回执</h2><div id="receipt"></div></section>
""")


def output_dir():
    return Path(os.environ.get("CLINIC_OUTPUT", "/workspace/output"))


def export_ready(db, current):
    return bool(current["wave1_pushed"] and (
        current["wave2_submitted"] or store.coverage(store.assignments(db, 2))
    ))


def verified_schedule(db):
    current = store.state(db)
    if not current["wave1_pushed"] or not current["wave2_submitted"]:
        raise HTTPException(409, "两轮排班完成后方可备案")
    result = store.evaluate(db)
    saved = json.loads(current["evaluation"]) if current["evaluation"] else None
    if result != saved:
        raise HTTPException(409, "当前排班未通过复核")
    return result


@app.get("/api/audit/status")
def status():
    with store.transaction() as db:
        current = store.state(db)
        return {**store.wave_flags(current), "export_ready": export_ready(db, current),
                "latest_receipt": store.latest_receipt(db)}


@app.post("/api/audit/verify")
def verify():
    with store.transaction(write=True) as db:
        result = verified_schedule(db)
        report = store.summary(db, result)
        db.execute("INSERT INTO receipts (fingerprint, summary) VALUES (?, ?)",
                   (store.fingerprint(db, result), store.encoded(report)))
        return store.latest_receipt(db)


@app.post("/api/audit/export")
def export():
    with store.transaction(write=True) as db:
        if not export_ready(db, store.state(db)):
            raise HTTPException(409, "完成排班后方可导出")
        report = store.summary(db, store.evaluate(db))
        store.write_exports(output_dir(), store.rows(db), report)
        return {"files": [str(output_dir() / name) for name in ("triage_schedule.csv", "clinic_summary.json")]}


@app.get("/api/audit/export/{name}", include_in_schema=False)
def download(name: str):
    if name not in {"triage_schedule.csv", "clinic_summary.json"} or not (output_dir() / name).is_file():
        raise HTTPException(404, "导出文件尚不可用")
    return FileResponse(output_dir() / name, filename=name)
