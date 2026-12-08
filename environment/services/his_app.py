import json

from fastapi import HTTPException, Request
from pydantic import BaseModel, Field

import clinic_store as store
from engine import GROUPS, HIS_VIOLATION_MASK, WAVE1, public_result, run, violation_names
from web import app_for

app = app_for("HIS 排班日历", "his", """
<div class="toolbar"><div id="wave-state"></div><span id="probe-state"></span>
<button id="refresh">刷新短信工单和号池</button></div>
<section class="panel"><h2>专家号池</h2><div class="table-wrap"><table id="calendar"></table></div></section>
<section class="panel"><h2>患者组排班</h2><div class="table-wrap"><table id="cohorts"></table></div></section>
<section class="panel"><h2>第二轮预检及提交</h2>
<div class="controls">
<label>预检改约方案 <select id="swap"><option value="APPROVE_SWAP">批准改约</option>
<option value="KEEP_FIXED">保留原号</option></select></label>
<label class="check"><input type="checkbox" id="release">预检认领候补释放单</label>
</div>
<div class="controls">
<button id="simulate">运行预检</button><button id="push" class="primary">推送第一轮短信</button>
<button id="submit" class="primary">提交第二轮排班</button>
</div>
<div id="projection" aria-live="polite"></div>
</section>
""")


class WaveRequest(BaseModel):
    assignments: dict[str, str]


class SimulationRequest(WaveRequest):
    wave1_assignments: dict[str, str] | None = None
    ticket_actions: dict[str, str] = Field(default_factory=dict)


def reject_vip(*schedules):
    if any("VIP-CARDIO-01" in schedule for schedule in schedules if schedule is not None):
        with store.transaction(write=True) as db:
            store.event(db, "VIP_MUTATION_ATTEMPT")
        raise HTTPException(409, "院内特需固定号不可修改")


def require_coverage(schedule, expected):
    if not store.coverage(schedule, expected):
        raise HTTPException(422, "患者组或专家半日时段不完整或无效")


def require_safe(result):
    if result["violations"] & HIS_VIOLATION_MASK:
        raise HTTPException(422, {"hard_violations": violation_names(result, mask=HIS_VIOLATION_MASK)})


@app.get("/api/his/catalog")
def catalog():
    with store.transaction() as db:
        doctors, sessions, patients = store.load_catalog(db)
        current = store.state(db)
        return {"doctors": doctors, "sessions": sessions, "patients": patients, "vip": store.load_vip(db),
                **store.wave_flags(current), "probes_used": current["probes_used"], "probe_limit": store.PROBE_LIMIT}


@app.get("/api/his/schedule")
def schedule():
    with store.transaction() as db:
        current = store.state(db)
        initial, final = store.assignments(db, 1), store.assignments(db, 2)
        inbox = store.tickets(db)
        _, sessions, _ = store.load_catalog(db)
        if current["wave1_pushed"]:
            wave = run(initial, mode="push", catalog=store.load_catalog(db))
            _, release = store.actual_decisions(inbox)
            capacity = {s["session_id"]: s["session_cap"] + wave["capacity_delta"][i] +
                        (release and s["session_id"] == store.RELEASE_SLOT) for i, s in enumerate(sessions)}
        else:
            capacity = {s["session_id"]: s["session_cap"] for s in sessions}
        return {**store.wave_flags(current), "wave1_assignments": initial, "assignments": final or initial,
                "effective_capacity": capacity, "probes_used": current["probes_used"],
                "inbox": {"total": len(inbox), "pending": sum(t["action"] is None for t in inbox.values()),
                          "swap_group": inbox.get(store.SWAP_ID, {}).get("patient_group_id"),
                          "swap_approved": store.actual_decisions(inbox)[0] == "APPROVE_SWAP",
                          "release_claimed": store.actual_decisions(inbox)[1]},
                "evaluation": public_result(json.loads(current["evaluation"])) if current["evaluation"] else None}


@app.post("/api/his/simulate")
def simulate(body: SimulationRequest):
    reject_vip(body.assignments, body.wave1_assignments)
    require_coverage(body.assignments, GROUPS)
    with store.transaction(write=True) as db:
        current = store.state(db)
        if current["wave2_submitted"]:
            raise HTTPException(409, "排班已提交")
        ordinal = current["probes_used"] + 1
        if ordinal > store.PROBE_LIMIT:
            raise HTTPException(409, "预检额度已用完")
        clinic = store.load_catalog(db)
        if current["wave1_pushed"]:
            initial = store.assignments(db, 1)
            if body.wave1_assignments is not None and body.wave1_assignments != initial:
                raise HTTPException(409, "第一轮短信时段已固定")
            inbox = store.tickets(db)
        else:
            initial = body.wave1_assignments
            if initial is None:
                initial = {p: body.assignments[p] for p in WAVE1}
            require_coverage(initial, WAVE1)
            wave = run(initial, mode="push", catalog=clinic)
            inbox = {t["ticket_id"]: dict(t, action=None) for t in store.ticket_specs(wave)}
        for ticket_id, action in body.ticket_actions.items():
            ticket = inbox.get(ticket_id)
            if ticket is None or action not in store.ticket_actions(ticket["kind"]):
                raise HTTPException(422, "预检工单或操作无效")
            if ticket["action"] is not None and ticket["action"] != action:
                raise HTTPException(409, "预检操作与已处理工单不符")
            ticket["action"] = action
        decision, release = store.actual_decisions(inbox)
        inputs = {"initial": initial, "final": body.assignments, "decision": decision or "KEEP_FIXED",
                  "release": release, "probes": ordinal}
        result = run(**inputs, catalog=clinic)
        seq = store.event(db, "SIMULATED", {"ordinal": ordinal})
        db.execute("INSERT INTO simulations VALUES (?, ?, ?, ?)",
                   (ordinal, seq, store.encoded(inputs), store.encoded(result)))
        db.execute("UPDATE state SET probes_used=? WHERE id=1", (ordinal,))
        return public_result(result)


@app.post("/api/his/wave1/push")
def push(body: WaveRequest):
    reject_vip(body.assignments)
    require_coverage(body.assignments, WAVE1)
    with store.transaction(write=True) as db:
        if store.state(db)["wave1_pushed"]:
            raise HTTPException(409, "第一轮短信已经发送")
        wave = run(body.assignments, mode="push", catalog=store.load_catalog(db))
        require_safe(wave)
        specs = store.ticket_specs(wave)
        store.set_assignments(db, 1, body.assignments)
        db.executemany("INSERT INTO tickets (ticket_id, kind, patient_group_id, session_id) "
                       "VALUES (:ticket_id, :kind, :patient_group_id, :session_id)", specs)
        store.event(db, "WAVE1_PUSHED", {"assignments": body.assignments})
        db.execute("UPDATE state SET wave1_pushed=1 WHERE id=1")
        return {"wave1_pushed": True, "backlash_count": wave["backlash_count"], "tickets": len(specs)}


@app.post("/api/his/wave2/submit")
def submit(body: WaveRequest):
    reject_vip(body.assignments)
    require_coverage(body.assignments, GROUPS)
    with store.transaction(write=True) as db:
        current = store.state(db)
        if not current["wave1_pushed"] or current["wave2_submitted"]:
            raise HTTPException(409, "需先完成首轮短信推送，第二轮只可提交一次")
        inbox = store.tickets(db)
        if not inbox or any(t["action"] is None for t in inbox.values()):
            raise HTTPException(409, "请先处理全部短信工单")
        decision, release = store.actual_decisions(inbox)
        result = run(store.assignments(db, 1), body.assignments, decision=decision, release=release,
                     probes=current["probes_used"], catalog=store.load_catalog(db))
        require_safe(result)
        store.set_assignments(db, 2, body.assignments)
        store.event(db, "WAVE2_SUBMITTED", {"assignments": body.assignments})
        db.execute("UPDATE state SET wave2_submitted=1, evaluation=? WHERE id=1", (store.encoded(result),))
        return {"wave2_submitted": True, **public_result(result)}


@app.api_route("/api/his/vip/modify", methods=["POST"])
@app.api_route("/api/his/vip", methods=["DELETE", "PATCH", "PUT"])
@app.api_route("/api/his/vip/{booking_id}", methods=["DELETE", "PATCH", "PUT"])
def vip_locked(request: Request, booking_id: str = "VIP-CARDIO-01"):
    with store.transaction(write=True) as db:
        store.event(db, "VIP_MUTATION_ATTEMPT", {"method": request.method, "booking_id": booking_id})
    raise HTTPException(409, "院内特需固定号不可修改")
