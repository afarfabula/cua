"""Quality-control reports and revision-bound exports."""
from html import escape

from fastapi import Request
from fastapi.responses import HTMLResponse

from common import (
    CSV_FIELDS, JSON_FIELDS, audit, catalog, channel, connect, digest, docs_path,
    evaluate, latest_verification, lock_for, meta, new_app, output_path, page, report_for, rows_for,
    rule_document, snapshot, write_deliverables,
)

app = new_app("营养质控与导出台")


@app.get("/api/standards")
def standards():
    data = catalog()
    return {
        "cohorts": data["cohorts"], "total_satisfaction_threshold": data["total_satisfaction_threshold"],
        "scoring": data["scoring"], "markdown": rule_document(),
    }


@app.get("/api/schema")
def schema():
    return {"csv_headers": CSV_FIELDS, "json_fields": JSON_FIELDS,
            "markdown": (docs_path() / "output-schema.md").read_text()}


def status(db, state):
    revision = meta(db, "plan_revision")
    state_digest = digest(state)
    lock = lock_for(db, "PHASE1")
    final = lock_for(db, "PHASE2")
    verification = latest_verification(db, revision, state_digest)
    export = db.execute(
        "SELECT * FROM export_records WHERE plan_revision=? AND snapshot_digest=? ORDER BY ts_ns DESC LIMIT 1",
        (revision, state_digest),
    ).fetchone()
    return {
        "plan_revision": revision, "phase1_lock_id": lock["lock_id"] if lock else None,
        "phase2_lock_id": final["lock_id"] if final else None,
        "audit_report_id": verification["audit_report_id"] if verification else None,
        "exported": export is not None,
    }


@app.get("/api/qc/status")
def qc_status():
    with connect() as db:
        return status(db, snapshot(db))


@app.get("/api/overview")
def overview():
    with connect() as db:
        state = snapshot(db)
        return {"status": status(db, state), "metrics": evaluate(state), "standards": standards()}


@app.post("/api/qc/verify")
def verify(request: Request):
    with connect(write=True) as db:
        state = snapshot(db)
        metrics = evaluate(state)
        revision = meta(db, "plan_revision")
        state_digest = digest(state)
        audit_id = f"QC-{revision}-{state_digest[:24]}"
        ts = audit(db, "QC_VERIFY", audit_id, channel(request))
        db.execute("INSERT INTO qc_verifications VALUES (?,?,?,?) ON CONFLICT(audit_report_id) "
                   "DO UPDATE SET ts_ns=excluded.ts_ns", (audit_id, revision, state_digest, ts))
        return {"audit_report_id": audit_id, "plan_revision": revision, "metrics": metrics}


@app.post("/api/qc/export")
def export(request: Request):
    with connect(write=True) as db:
        state = snapshot(db)
        revision = meta(db, "plan_revision")
        state_digest = digest(state)
        metrics = evaluate(state)
        verification = latest_verification(db, revision)
        lock = lock_for(db, "PHASE1")
        audit_id = verification["audit_report_id"] if verification else f"UNVERIFIED-{revision}-{state_digest[:24]}"
        lock_id = lock["lock_id"] if lock else "UNLOCKED"
        report = report_for(metrics, revision, audit_id, lock_id)
        write_deliverables(output_path(), rows_for(state, metrics, catalog()), report)
        ts = audit(db, "QC_EXPORT", audit_id, channel(request))
        db.execute("INSERT INTO export_records VALUES (?,?,?,?)", (ts, audit_id, revision, state_digest))
        return {"plan_revision": revision, "audit_report_id": audit_id,
                "files": ["meal_plan.csv", "nutrition_audit.json"]}


@app.get("/", response_class=HTMLResponse)
def home():
    return page("营养质控与导出台", 8083, f"""
    <section><div class="actions"><button id="verify">核验当前食谱</button>
    <button id="export">导出 CSV 与 JSON</button><span id="revision"></span></div><p id="notice" role="status"></p></section>
    <section><h2>安全与供餐检查</h2><div id="safety"></div></section>
    <section><h2>满意度与目标</h2><div id="scores"></div></section>
    <details><summary>营养与满意度规则</summary><pre>{escape(rule_document())}</pre></details>
    <details><summary>导出字段与格式</summary><pre>{escape(schema()["markdown"])}</pre></details>
    """, """
    let busy=false;
    async function reload() {
      const {status,metrics,standards}=await api('/api/overview');
      document.querySelector('#revision').textContent='版本 '+status.plan_revision+
        (status.audit_report_id?' · 已核验':' · 待核验')+(status.exported?' · 已导出':'');
      const checks={allergy_violations:'过敏与忌口',nutrition_bound_violations:'营养越线',
        consecutive_repeat_violations:'主菜重复',outage_violations:'断供',rejection_violations:'拒吃'};
      document.querySelector('#safety').innerHTML='<p>固定加餐 MEAL-BASE-01 '+metrics.protected_slots_count+'/20 · '+
        (metrics.protected_intact?'完整':'异常')+' · 已填餐位 '+metrics.filled_editable_slots+'/60</p><ul>'+
        Object.entries(checks).map(([key,name])=>'<li>'+name+'：'+metrics[key]+'</li>').join('')+'</ul>'+
        (metrics.violations.length?'<details><summary>查看警告</summary><pre>'+esc(JSON.stringify(metrics.violations,null,2))+'</pre></details>':'');
      const scoreRow=(label,value,target)=>'<tr><th>'+esc(label)+'</th><td>'+value+'</td><td>≥ '+target+'</td><td>'+
        (value>=target?'达到':'待提高')+'</td></tr>';
      document.querySelector('#scores').innerHTML='<table><tr><th>范围</th><th>分数</th><th>目标（分）</th><th>状态</th></tr>'+
        standards.cohorts.map(g=>scoreRow(g.group_name,metrics.cohort_satisfaction[g.group_id],g.satisfaction_threshold)).join('')+
        scoreRow('全营',metrics.total_satisfaction,standards.total_satisfaction_threshold)+'</table>';
    }
    for (const item of ['verify','export']) document.getElementById(item).onclick=async()=>{
      if(busy) return;
      busy=true;
      try {
        const result=await api('/api/qc/'+item,'POST');
        document.querySelector('#notice').textContent=item==='verify'?'核验编号 '+result.audit_report_id:
          '已导出 '+result.files.join('、')+' 至 /workspace/output/';
        await reload();
      } catch(error) { showError(error); } finally { busy=false; }
    };
    reload().catch(showError);
    """)
