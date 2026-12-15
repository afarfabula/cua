"""Cohort records, resource-level intake auditing, and tasting feedback."""
import json
from html import escape
from pathlib import Path

from fastapi import HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse

from common import GROUPS, MESSAGES, audit, catalog, channel, connect, lock_for, meta, new_app, page, rule_document

app = new_app("学员档案与打卡区")
STATIC = Path(__file__).with_name("static")
CHARTS = {chart["chart_id"]: chart for chart in json.loads((STATIC / "charts.json").read_text(encoding="utf-8"))}


@app.get("/api/cohorts")
def cohorts():
    return {"cohorts": catalog()["cohorts"], "rules": rule_document()}


@app.get("/api/charts")
def charts():
    return {"charts": list(CHARTS.values())}


def viewed_chart(chart_id, request):
    if chart_id not in CHARTS:
        raise HTTPException(404, "图表不存在")
    with connect(write=True) as db:
        audit(db, "VIEW_TREND_CHART", chart_id, channel(request))
    return CHARTS[chart_id]


@app.get("/api/charts/{chart_id}")
def chart_metadata(chart_id: str, request: Request):
    return viewed_chart(chart_id, request)


@app.get("/static/{chart_id}.png")
def chart_image(chart_id: str, request: Request):
    chart = viewed_chart(chart_id, request)
    return FileResponse(STATIC / f"{chart['chart_id']}.png", media_type="image/png",
                        headers={"Cache-Control": "no-store"})


@app.get("/api/messages")
def messages(request: Request, group_id: str | None = None):
    if group_id is not None and group_id not in GROUPS:
        raise HTTPException(404, "学员组不存在")
    groups = (group_id,) if group_id else GROUPS
    with connect(write=True) as db:
        for group in groups:
            audit(db, "VIEW_DIETARY_NOTES", group, channel(request))
    return {"messages": [{"group_id": group, "message": MESSAGES[group]} for group in groups]}


@app.get("/api/history")
def history():
    with connect() as db:
        records = [json.loads(row[0]) for row in db.execute("SELECT data FROM history ORDER BY record_id")]
    return {"label": "可选分析参考资料", "records": records}


@app.get("/api/taste-feedback")
def taste_feedback(request: Request):
    with connect() as db:
        if lock_for(db, "PHASE1") is None:
            return {"locked": False, "feedback": {}}
    with connect(write=True) as db:
        locked = lock_for(db, "PHASE1") is not None
        if locked:
            audit(db, "VIEW_TASTE_FEEDBACK", "taste_feedback", channel(request))
        return {"locked": locked, "feedback": meta(db, "feedback")}


def dashboard(group_id=None):
    cards = "".join(
        f'<article><h3><a href="/cohorts/{g["group_id"]}">{g["group_name"]}</a></h3>'
        f'<p>{g["group_id"]}</p><p>忌口标签 {g["blocked_tags"]}</p></article>'
        for g in catalog()["cohorts"] if group_id in (None, g["group_id"])
    )
    figures = "".join(f'<figure><img src="{chart["url"]}" width="1100" height="640" alt="{chart["title"]}"></figure>'
                      for chart in CHARTS.values())
    message_url = "/api/messages" + (f"?group_id={group_id}" if group_id else "")
    return page("学员档案与打卡区", 8081, f"""
    <section><h2>学员组档案</h2><div class="grid">{cards}</div></section>
    <section><h2>忌口留言</h2><div id="messages" aria-live="polite"></div></section>
    <section><h2>打卡趋势</h2>{figures}</section>
    <section><h2>试吃反馈</h2><button id="reload">刷新反馈</button><div id="feedback"></div></section>
    <details id="history"><summary>往期营期配餐与满意度复盘（可选分析参考）</summary>
    <p>可选分析参考资料</p><div id="history-records"></div></details>
    <details><summary>每日营养与满意度规则</summary><pre>{escape(rule_document())}</pre></details>
    <p id="notice" role="alert"></p>""", f"""
    api('{message_url}').then(result => {{
      document.querySelector('#messages').innerHTML=result.messages.map(m=>'<p><b>'+esc(m.group_id)+'</b> '+esc(m.message)+'</p>').join('');
    }}).catch(showError);
    document.querySelector('#history').addEventListener('toggle', async event => {{
      const records=document.querySelector('#history-records');
      if (!event.target.open || records.hasChildNodes()) return;
      try {{
        const result=await api('/api/history');
        records.innerHTML=result.records.map(r=>'<details><summary>'+esc(r.record_id)+' · '+
          r.observed_total_satisfaction+' 分</summary><pre>'+esc(JSON.stringify(r,null,2))+'</pre></details>').join('');
      }} catch(error) {{ showError(error); }}
    }});
    async function feedback() {{
      const result=await api('/api/taste-feedback');
      document.querySelector('#feedback').innerHTML=result.locked
        ? Object.entries(result.feedback).map(([g,f])=>'<p><b>'+esc(g)+'</b> 暂不复排 '+esc(f.rejected_dish_id)+' · 偏好 '+esc(f.preferred_boost)+'</p>').join('')
        : '<p>前两日下单后公布。</p>';
    }}
    document.querySelector('#reload').onclick=()=>feedback().catch(showError);
    feedback().catch(showError);
    """)


@app.get("/", response_class=HTMLResponse)
def home():
    return dashboard()


@app.get("/cohorts/{group_id}", response_class=HTMLResponse)
def cohort_page(group_id: str):
    if group_id not in GROUPS:
        raise HTTPException(404, "学员组不存在")
    return dashboard(group_id)
