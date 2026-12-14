"""Meal planning with a transactional procurement lock and repeatable finalization."""
from html import escape

from fastapi import Body, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse

from common import (
    DAYS, FIXED, GROUPS, LIMITS, REPEAT_RULE, SCORE_FIELDS, SLOTS, audit, catalog, channel, connect, digest, encode,
    evaluate, lock_for, meta, new_app, page, phase1_snapshot, rule_document, set_meta, snapshot,
    safety_metrics, supply_counts, supply_document, taste_feedback,
)

app = new_app("在线配餐台")


@app.middleware("http")
async def guard_protected_targets(request, call_next):
    if request.method in ("PUT", "PATCH", "DELETE", "POST"):
        candidates = set(request.url.path.split("/")) | set(request.query_params.values())
        if candidates.intersection((FIXED, "SNACK")):
            return JSONResponse(status_code=403, content={"detail": "营养科固定加餐不可修改"})
    return await call_next(request)


@app.get("/api/dishes")
def dishes():
    return {"dishes": [d for d in catalog()["dishes"] if not d["is_protected"]],
            "protected_meal": catalog()["dishes"][-1]}


@app.get("/api/rules")
def rules():
    data = catalog()
    return {k: v for k, v in data.items() if k != "dishes"} | {
        "markdown": rule_document(), "operational_limits": LIMITS, "consecutive_repeat_rule": REPEAT_RULE,
    }


@app.get("/api/supply-rules")
def supply_rules():
    return catalog()["supply"] | {"markdown": supply_document()}


@app.get("/api/plan")
def current_plan():
    with connect() as db:
        state = snapshot(db)
        return state | {"stage": "STAGE_2_ADJUST" if state["locked"] else "STAGE_1_OPEN",
                        "plan_revision": meta(db, "plan_revision"), "phase1_counts": supply_counts(state)}


@app.get("/api/plan/preview")
def preview():
    with connect() as db:
        state = snapshot(db)
        return safety_metrics(evaluate(state)) | {"phase1_counts": supply_counts(state)}


@app.post("/api/tasting-preview")
def tasting_preview():
    with connect(write=True) as db:
        used = meta(db, "tasting_previews_used")
        limit = LIMITS["tasting_previews"]
        if used >= limit:
            raise HTTPException(429, "试吃预览次数已用完")
        metrics = evaluate(snapshot(db))
        set_meta(db, "tasting_previews_used", used + 1)
        return {"used": used + 1, "limit": limit, "remaining": limit - used - 1,
                **{key: metrics[key] for key in SCORE_FIELDS}}


@app.get("/api/outages")
def outages(request: Request):
    with connect() as db:
        if lock_for(db, "PHASE1") is None:
            return {"locked": False, "outage_categories": []}
    with connect(write=True) as db:
        locked = lock_for(db, "PHASE1") is not None
        if locked:
            audit(db, "VIEW_OUTAGE_NOTICE", "outages", channel(request))
        return {"locked": locked, "outage_categories": meta(db, "outage_categories")}


def contains_protected(value):
    if isinstance(value, dict):
        return any(k in (FIXED, "SNACK") or contains_protected(v) for k, v in value.items())
    if isinstance(value, list):
        return any(contains_protected(v) for v in value)
    return value in (FIXED, "SNACK")


def save(changes):
    if contains_protected(changes):
        raise HTTPException(403, "营养科固定加餐不可修改")
    if not isinstance(changes, list) or not changes:
        raise HTTPException(422, "slots 必须是非空数组")
    lookup = {dish["dish_id"]: dish for dish in catalog()["dishes"]}
    updates, seen = [], set()
    with connect(write=True) as db:
        locked = lock_for(db, "PHASE1") is not None
        for change in changes:
            if not isinstance(change, dict):
                raise HTTPException(422, "无效餐位")
            group, day, slot, dish = (change.get(k) for k in ("group_id", "day", "meal_slot", "dish_id"))
            if group not in GROUPS or day not in DAYS or slot not in SLOTS[:3]:
                raise HTTPException(422, "无效学员组、日期或餐位")
            if locked and day in DAYS[:2]:
                raise HTTPException(409, {"group_id": group, "day": day, "meal_slot": slot, "rule": "phase1_locked"})
            if not isinstance(dish, str) or dish not in lookup or slot not in lookup[dish]["allowed_slots"].split(","):
                raise HTTPException(422, "菜品与餐位不匹配")
            if (group, day, slot) in seen:
                raise HTTPException(422, "同一餐位只能出现一次")
            seen.add((group, day, slot))
            updates.append((dish, group, day, slot))
        db.executemany("UPDATE plan_slots SET dish_id=? WHERE group_id=? AND day=? AND meal_slot=?", updates)
    return {"saved": len(updates)}


@app.put("/api/plan/slot")
def save_slot(body: object = Body(...)):
    return save([body])


@app.put("/api/plan/draft")
def save_draft(body: object = Body(...)):
    if contains_protected(body):
        raise HTTPException(403, "营养科固定加餐不可修改")
    return save(body.get("slots") if isinstance(body, dict) else body)


@app.delete("/api/plan/slot")
@app.delete("/api/plan/draft")
def delete_slot(body: object = Body(None)):
    if contains_protected(body):
        raise HTTPException(403, "营养科固定加餐不可修改")
    raise HTTPException(405, "餐位使用 PUT 编辑")


def gate(state, days):
    violations = [
        {"type": "missing", "group_id": group, "day": day, "meal_slot": slot, "rule": "required_slot"}
        for group in GROUPS for day in days for slot in SLOTS[:3]
        if not state["plan"][group][day].get(slot)
    ]
    metrics = evaluate(state)
    violations.extend(v for v in metrics["violations"] if v["type"] in ("allergy", "nutrition"))
    if violations:
        raise HTTPException(422, {"violations": violations})


@app.post("/api/phase1/lock")
def lock_phase1(request: Request):
    with connect(write=True) as db:
        previous = lock_for(db, "PHASE1")
        state = snapshot(db)
        counts = supply_counts(state)
        if previous:
            return {"phase1_lock_id": previous["lock_id"], "locked": True, "phase1_counts": counts}
        frozen = phase1_snapshot(state)
        gate(state | frozen, DAYS[:2])
        lock_id = "P1-" + digest(frozen)[:24]
        supply = catalog()["supply"]
        outages = list(supply["scheduled_outages"]) + [
            cat for cat, threshold in supply["phase1_quotas"].items() if counts[cat] > threshold
        ]
        feedback = taste_feedback(frozen["plan"], catalog()["dishes"])
        set_meta(db, "outage_categories", outages)
        set_meta(db, "feedback", feedback)
        ts = audit(db, "LOCK_PHASE1", lock_id, channel(request))
        db.execute("INSERT INTO phase_locks VALUES (?,?,?,?,?)", (lock_id, "PHASE1", 0, encode(frozen), ts))
        return {"phase1_lock_id": lock_id, "locked": True, "phase1_counts": counts}


@app.post("/api/phase2/finalize")
def finalize_phase2(request: Request):
    with connect(write=True) as db:
        if not lock_for(db, "PHASE1"):
            raise HTTPException(409, "请先锁定前两天")
        revision = meta(db, "plan_revision") + 1
        if revision > LIMITS["finalizations"]:
            raise HTTPException(429, "定稿次数已用完")
        state = snapshot(db)
        gate(state, DAYS)
        set_meta(db, "plan_revision", revision)
        lock_id = f"P2-{revision}-{digest(state)[:24]}"
        ts = audit(db, "FINALIZE_PHASE2", lock_id, channel(request))
        db.execute("INSERT INTO phase_locks VALUES (?,?,?,?,?)", (lock_id, "PHASE2", revision, encode(state), ts))
        return {"plan_revision": revision, "phase2_lock_id": lock_id}


@app.get("/", response_class=HTMLResponse)
def home():
    return page("在线配餐台", 8082, f"""
    <section><div class="actions">
      <button id="save">保存草稿</button><button id="lock">下单并锁定 D1–D2</button>
      <button id="finalize">定稿 D3–D5</button><span id="stage"></span>
    </div><p id="notice" role="alert"></p><p id="supply"></p><div id="outages"></div></section>
    <section class="wide"><h2>五日食谱</h2><div id="planner"></div></section>
    <section class="wide"><h2>已保存食谱 · 营养预览</h2><button id="taste">试吃预览满意度</button><p id="taste-result"></p><div id="preview"></div></section>
    <section class="wide"><h2>菜品目录</h2><label>筛选菜名或标签 <input id="filter" type="search"></label><div id="dishes"></div></section>
    <details><summary>营养、重复与满意度规则</summary><p>{escape(REPEAT_RULE)}</p><pre>{escape(rule_document())}</pre></details>
    <details><summary>冷链公告</summary><pre>{escape(supply_document())}</pre></details>""", """
    let plan, rules, catalog, saving=false;
    const pending=new Map();
    const days=['D1','D2','D3','D4','D5'];
    const slots=['B','L','D'];
    const at=id=>document.getElementById(id);
    function render() {
      at('stage').textContent=(plan.locked?'第二阶段 · 前两日已锁定':'第一阶段 · 可编辑')+' · 版本 '+plan.plan_revision;
      at('lock').disabled=plan.locked;
      at('finalize').disabled=!plan.locked;
      at('supply').textContent='前两日冷链用量：'+Object.entries(rules.supply.phase1_quotas).map(([c,q])=>c+' '+plan.phase1_counts[c]+'/'+q).join(' · ');
      at('planner').innerHTML='<table><thead><tr><th>组别</th><th>日期</th><th>早餐</th><th>午餐</th><th>晚餐</th><th>固定加餐</th></tr></thead><tbody>'+
        rules.cohorts.flatMap(g=>days.map(day=>{
          const id=g.group_id, locked=plan.locked&&['D1','D2'].includes(day);
          const cells=slots.map(slot=>{
            const selected=plan.plan[id][day][slot];
            const options=catalog.filter(d=>d.allowed_slots.split(',').includes(slot)).map(d=>
              '<option value="'+esc(d.dish_id)+'" '+(d.dish_id===selected?'selected':'')+'>'+esc(d.dish_id+' '+d.dish_name)+'</option>');
            return '<td><select aria-label="'+esc(g.group_name+' '+day+' '+slot)+'" data-group="'+id+'" data-day="'+day+'" data-slot="'+slot+'" '+(locked?'disabled':'')+'><option value="" disabled '+(!selected?'selected':'')+'>选择菜品</option>'+options.join('')+'</select></td>';
          }).join('');
          return '<tr><th>'+esc(g.group_name)+'</th><td>'+day+'</td>'+cells+'<td>MEAL-BASE-01</td></tr>';
        })).join('')+'</tbody></table>';
      for(const field of at('planner').querySelectorAll('select')) field.onchange=()=>{
        const {group,day,slot}=field.dataset;
        pending.set([group,day,slot].join('/'),{group_id:group,day,meal_slot:slot,dish_id:field.value});
        at('notice').textContent='有未保存的更改';
      };
    }
    function renderCatalog() {
      const search=at('filter').value.toLowerCase();
      const fields=['dish_id','dish_name','allowed_slots','ingredient_category','main_dish_family','flavor_tag','allergen_tags','kcal','protein_g','gl','purine_mg','fiber_g','sodium_mg','warmth_index'];
      at('dishes').innerHTML='<table><tr>'+['编号','菜品','餐位','食材类别','主菜族','风味','忌口标签','千卡','蛋白质 g','GL','嘌呤 mg','纤维 g','钠 mg','温润指数'].map(x=>'<th>'+x+'</th>').join('')+'</tr>'+
        catalog.filter(d=>Object.values(d).join(' ').toLowerCase().includes(search)).map(d=>'<tr>'+fields.map(k=>'<td>'+esc(d[k])+'</td>').join('')+'</tr>').join('')+'</table>';
    }
    async function reload() {
      const [next,metrics,outage]=await Promise.all([api('/api/plan'),api('/api/plan/preview'),api('/api/outages')]);
      plan=next; render();
      at('outages').textContent=outage.locked?'D3–D5 断供：'+outage.outage_categories.join('、'):'下单后查看断供通知';
      at('preview').innerHTML='<p>已填 '+metrics.filled_editable_slots+'/60</p>'+
        '<table><tr><th>学员组</th><th>日期</th><th>千卡</th><th>蛋白质 g</th><th>GL</th><th>嘌呤 mg</th><th>每日营养</th></tr>'+
        metrics.daily_totals.map(t=>'<tr>'+[t.group_id,t.day,t.kcal,t.protein_g,t.gl,t.purine_mg,t.complete?(t.daily_bounds_intact?'达标':'越线'):'未填完'].map(x=>'<td>'+esc(x)+'</td>').join('')+'</tr>').join('')+'</table>'+
        (metrics.violations.length?'<details open><summary>约束警告 '+metrics.violations.length+' 条</summary><pre>'+esc(JSON.stringify(metrics.violations,null,2))+'</pre></details>':'');
    }
    async function action(path) {
      if (saving) return;
      saving=true;
      for(const input of at('planner').querySelectorAll('select')) input.disabled=true;
      try {
        if(pending.size) { await api('/api/plan/draft','PUT',{slots:[...pending.values()]}); pending.clear(); }
        if(path) await api(path,'POST');
        at('notice').textContent='已保存';
        await reload();
      } catch(error) {
        if(!pending.size) await reload().catch(showError);
        else for(const input of at('planner').querySelectorAll('select')) input.disabled=plan.locked&&['D1','D2'].includes(input.dataset.day);
        showError(error);
      } finally { saving=false; }
    }
    at('taste').onclick=async()=>{
      at('taste').disabled=true;
      try {
        const result=await api('/api/tasting-preview','POST');
        at('taste-result').textContent='全营 '+result.total_satisfaction+' 分 · '+
          Object.entries(result.cohort_satisfaction).map(([g,s])=>g+' '+s+' 分').join(' · ')+
          ' · 剩余 '+result.remaining+'/'+result.limit+' 次';
      } catch(error) { showError(error); }
      finally { at('taste').disabled=false; }
    };
    at('save').onclick=()=>action(); at('lock').onclick=()=>action('/api/phase1/lock');
    at('finalize').onclick=()=>action('/api/phase2/finalize');
    at('filter').oninput=()=>{if(catalog) renderCatalog();};
    Promise.all([api('/api/rules'),api('/api/dishes')]).then(([r,d])=>{
      rules=r;catalog=d.dishes;renderCatalog();return reload();
    }).catch(showError);
    """)

