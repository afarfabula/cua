import json

from fastapi import HTTPException
from pydantic import BaseModel

from catalog import COMPLAINTS, HANDOVER, PHOTOS
from archive import SMS_LOGS
import clinic_store as store
from web import app_for

app = app_for("医患服务与交班台", "desk", """
<nav class="tabs" aria-label="交班资料">
<button data-pane="complaints">退号投诉留言</button>
<button data-pane="handover">交班备注与诊室实拍</button>
<button data-pane="history">历史结算台账</button>
<button data-pane="sms-logs">短信改约复盘</button>
<button data-pane="inbox">实时改约退号收件箱</button>
</nav>
<section id="desk-content" aria-label="交班资料" aria-live="polite"></section>
""")


class Resolution(BaseModel):
    action: str


@app.get("/api/desk/complaints")
def complaints():
    return COMPLAINTS


@app.get("/api/desk/handover")
def handover():
    return {"notes": HANDOVER, "images": PHOTOS}


@app.get("/api/desk/history")
def history():
    with store.transaction() as db:
        return json.loads(db.execute("SELECT value FROM history WHERE id=1").fetchone()[0])


@app.get("/api/desk/sms-logs")
def sms_logs():
    return SMS_LOGS


@app.get("/api/desk/inbox")
def inbox():
    with store.transaction() as db:
        return [dict(t, allowed_actions=store.ticket_actions(t["kind"])) for t in store.tickets(db).values()]


@app.post("/api/desk/inbox/{ticket_id}/resolve")
def resolve(ticket_id: str, body: Resolution):
    with store.transaction(write=True) as db:
        ticket = store.tickets(db).get(ticket_id)
        if ticket is None:
            raise HTTPException(404, "工单不存在")
        if ticket["action"] is not None:
            if ticket["action"] == body.action:
                return ticket
            raise HTTPException(409, "工单已处理")
        if store.state(db)["wave2_submitted"]:
            raise HTTPException(409, "第二轮已提交")
        if body.action not in store.ticket_actions(ticket["kind"]):
            raise HTTPException(422, "所选操作不适用于此工单")
        db.execute("UPDATE tickets SET action=? WHERE ticket_id=?", (body.action, ticket_id))
        store.event(db, "TICKET_RESOLVED", {"ticket_id": ticket_id, "action": body.action})
        return dict(ticket, action=body.action)
