"""Three authenticated risk-operations portals backed by a shared SQLite ledger."""
from decimal import Decimal
from functools import lru_cache
import hashlib
import hmac
from html import escape
import os
from pathlib import Path
import secrets

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse
from starlette.concurrency import run_in_threadpool
import uvicorn

from environment.services import common as data

ROLES = {"vault": (8081, "安全事件工单库", "Security Incident Vault"),
         "decision": (8082, "反欺诈决策台", "Anti-Fraud Decision Console"),
         "monitor": (8083, "人工复核监控台", "Review Monitor & Compliance")}
ROLE = os.environ.get("SERVICE_ROLE", "vault")
PORT, TITLE, ENGLISH_TITLE = ROLES[ROLE]
PORT = int(os.environ.get("PORT", PORT))
CATALOG = data.load_catalog()
PUBLIC_TARGETS, PUBLIC_SCORING = data.public_calibration()
ENGINE = data.Engine(CATALOG)
SECRET = os.environ.get("FRAUD_SESSION_SECRET", secrets.token_hex(32)).encode()
TOKEN = hmac.new(SECRET, b"FRAUD4:risk_ops", hashlib.sha256).hexdigest()
COOKIE = "fraud4_session"
STATIC = Path(__file__).resolve().parent / "static"
APP = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)

SHIFT = {
    "CARD_TEST_PROBE": "卡测试正在试探小额通道的速度防护。",
    "FLOOD_ESCALATION": "试探后出现亚太高客单及礼品卡高分洪峰。",
    "PREMATURE_EVASION": "拆单签名暴露后，亚太与续费中分段出现新逃逸群。",
    "CONTAINED_SPLIT_WAVE": "卡测试受控，现观察到礼品卡与 CIT 首次试用跨渠道拆单。",
    "FINAL_STABILIZED": "高峰拆单受控，仍有少量礼品卡与首次试用联动样本。",
    "FINAL_BLITZ_SPLIT": "全量窗口出现拆单突袭，含端点重试与跨渠道关联。",
}
SAMPLES = {
    "EU_US_MICRO": "低额卡测试，同一 BIN 短窗多次授权",
    "APAC_HIGH": "高客单授权来自新设备，持卡人发起争议",
    "DIGITAL_GIFT": "历史令牌与礼品卡跨渠道拆单关联",
    "SUB_RENEWAL": "CIT 试用与续费商户号跨渠道关联",
}
REGIME_SAMPLE_PATTERNS = {
    "CARD_TEST_PROBE": {"DIGITAL_GIFT": "被盗卡购买储值卡，连续小额测试",
                        "SUB_RENEWAL": "新开户试用后出现同卡盗刷报案"},
    "FLOOD_ESCALATION": {"APAC_HIGH": "新设备集中发起高额付款，授权失败后重试",
                         "DIGITAL_GIFT": "同一批卡集中购买储值卡并快速兑付"},
    "PREMATURE_EVASION": {"APAC_HIGH": "签名暴露后切换到中分段新设备",
                          "SUB_RENEWAL": "试用注册分散在多个中分段付款账号"},
    "CONTAINED_SPLIT_WAVE": {"DIGITAL_GIFT": "接管令牌将赃款拆到关联礼品卡商户",
                             "SUB_RENEWAL": "首次 CIT 试用与礼品卡拆单共用设备"},
    "FINAL_STABILIZED": {"DIGITAL_GIFT": "少量剩余小额拆单已标记关联商户",
                         "SUB_RENEWAL": "剩余试用账户与低频跨渠道重试关联"},
    "FINAL_BLITZ_SPLIT": {"EU_US_MICRO": "突袭借微额付款探测与续费渠道的授权差异",
                          "DIGITAL_GIFT": "全量峰值期间通过多商户端点重试拆单"},
}

ATTACK_TAGS = {
    "CARD_TEST_PROBE": "card_testing",
    "FLOOD_ESCALATION": "retry_burst",
    "PREMATURE_EVASION": "device_rotation",
    "CONTAINED_SPLIT_WAVE": "linked_merchant_split",
    "FINAL_STABILIZED": "linked_merchant_split",
    "FINAL_BLITZ_SPLIT": "multi_merchant_blitz",
}
SAMPLE_FLOWS = dict(zip(data.CHANNELS, ("low_value_authorization", "high_value_checkout",
                                       "stored_value_purchase", "customer_initiated_trial"), strict=True))


def authenticated(request):
    supplied = request.cookies.get(COOKIE, "")
    return supplied.isascii() and hmac.compare_digest(supplied, TOKEN)


def require_session(request):
    if not authenticated(request):
        raise HTTPException(401, "Sign in as risk_ops")


def load_state(db):
    data.check_identity(db, CATALOG)
    return data.state(db), data.stages(db)


async def payload(request, *, allow_empty=False):
    raw = await request.body()
    if not raw and allow_empty:
        return {}
    try:
        value = await request.json()
    except (ValueError, UnicodeError) as exc:
        raise HTTPException(400, "Expected a JSON object") from exc
    if not isinstance(value, dict):
        raise HTTPException(400, "Expected a JSON object")
    return value


def revision_of(body):
    revision = body.get("revision")
    if revision is not None and (type(revision) is not int or revision < 0):
        raise HTTPException(400, "Invalid draft revision")
    return revision


@APP.get("/health")
def health():
    return {"status": "ok", "role": ROLE}


@APP.get("/static/{name}")
def assets(name: str):
    if name not in {"portal.css", "portal.js"}:
        raise HTTPException(404, "Unknown asset")
    return FileResponse(STATIC / name)


@APP.post("/login")
async def login(request: Request):
    is_json = "application/json" in request.headers.get("content-type", "")
    body = await payload(request) if is_json else await request.form()
    username, password = body.get("username"), body.get("password")
    good = isinstance(username, str) and isinstance(password, str)
    if good:
        good = (hmac.compare_digest(username.encode(), b"risk_ops")
                & hmac.compare_digest(password.encode(), b"BlackFriday!2026"))
    if not good:
        if is_json:
            raise HTTPException(401, "Invalid login")
        return HTMLResponse(page(login_panel("用户名或密码不正确。")), status_code=401)
    response = JSONResponse({"authenticated": True}) if is_json else RedirectResponse("/", 303)
    response.set_cookie(COOKIE, TOKEN, httponly=True, samesite="strict", path="/")
    return response


@APP.get("/", response_class=HTMLResponse)
def home(request: Request):
    return page(PANELS[ROLE] if authenticated(request) else login_panel(),
                signed_in=authenticated(request))


def incident_items(tab):
    return [record for record in CATALOG["incidents"] if tab in ("all", record["tab"])]


@lru_cache(maxsize=1)
def replay_records():
    examples = CATALOG["replays"]
    plans = [dict(zip(data.CHANNELS, (data.policy_from_tuple(*p) for p in raw), strict=True))
             for _, raw, _ in examples]
    metrics = ENGINE.evaluate_many([(3, row[0], plan) for row, plan in zip(examples, plans, strict=True)])
    records = [{"id": f"RP-{i:02}", "title": example[2], "policies": plan,
                "metrics": data.public_metrics(observed)}
               for i, (example, plan, observed) in enumerate(zip(examples, plans, metrics, strict=True), 1)]
    records[9]["fraud_samples"] = [
        {"channel": channel, "score_band": band, "attack_tag": "linked_merchant_split"}
        for channel, band in CATALOG["split_sample_bands"].items()
    ]
    return records


def record_vault_view(resource):
    with data.database(write=True) as db:
        data.check_identity(db, CATALOG)
        data.record_view(db, "vault", resource)


if ROLE == "vault":
    @APP.get("/static/charts/{name}")
    def chart_image(request: Request, name: str):
        require_session(request)
        if name not in {f"chart_{i:02}.png" for i in range(1, 5)}:
            raise HTTPException(404, "Unknown chart")
        record_vault_view(f"chart:{name}")
        return FileResponse(STATIC / "charts" / name, media_type="image/png",
                            headers={"Cache-Control": "no-store"})

    @APP.get("/api/incidents")
    def incidents(request: Request, tab: str = "standard"):
        require_session(request)
        tabs = {key: len(incident_items(key)) for key in ("standard", "urgent_cb")}
        if tab not in (*tabs, "all"):
            raise HTTPException(400, "Unknown incident tab")
        record_vault_view(f"incidents:{tab}")
        items = incident_items(tab)
        return {"tab": tab, "total_count": sum(tabs.values()), "returned": len(items),
                "tabs": tabs, "incidents": items}

    @APP.get("/api/bulletins")
    def bulletins(request: Request):
        require_session(request)
        record_vault_view("bulletins")
        return {"bulletins": CATALOG["bulletins"]}

    @APP.get("/api/replays")
    def replays(request: Request):
        require_session(request)
        records = replay_records()
        record_vault_view("replays")
        return {"replays": records}

    @APP.get("/api/charts")
    def charts(request: Request):
        require_session(request)
        record_vault_view("charts:meta")
        return {"charts": [{"channel": channel, "title": CATALOG["channels"][channel]["name"],
                            "url": f"/static/charts/chart_{i:02}.png",
                            "cohort": "historical_CARD_TEST_PROBE",
                            "bucket_bounds": CATALOG["bucket_bounds"],
                            "legitimate": CATALOG["channels"][channel]["legitimate"],
                            "fraud": CATALOG["channels"][channel]["fraud"],
                            "normal_burst": CATALOG["channels"][channel]["normal_burst"],
                            "rollout_capacity": CATALOG["capacity"], "rollout_slices": CATALOG["slices"]}
                           for i, channel in enumerate(data.CHANNELS, 1)]}


def decision_state(current, history):
    metrics = [r["metrics"] for r in history]
    step = len(history)
    return {"stage": current["stage"], "revision": current["revision"],
            "next_stage": data.STAGES[step] if step < len(data.STAGES) else None,
            "probes_used": current["probes_used"], "max_probes": data.MAX_PROBES,
            "probe_fee_cents": data.PROBE_FEE, "draft": current["draft"],
            "committed_policies": history[-1]["policy"] if history else None,
            "stage_history": [data.public_metrics(x) for x in metrics],
            "acceptance_targets": PUBLIC_TARGETS, "scoring": PUBLIC_SCORING,
            "net_yield_cents": data.net_total(metrics, current["probes_used"])}


def write_state(operation):
    try:
        with data.database(write=True) as db:
            data.check_identity(db, CATALOG)
            return operation(db)
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc


if ROLE == "decision":
    @APP.get("/api/channels")
    def channels(request: Request):
        require_session(request)
        with data.database() as db:
            current, _ = load_state(db)
        return {"channels": [
            {"id": channel, "name": CATALOG["channels"][channel]["name"], "protected": False,
             "policy": current["draft"][channel]} for channel in data.CHANNELS
        ] + [current["vip"]]}

    @APP.get("/api/state")
    def get_state(request: Request):
        require_session(request)
        with data.database() as db:
            return decision_state(*load_state(db))

    @APP.api_route("/api/policy", methods=["PUT", "POST"])
    async def set_policy(request: Request):
        require_session(request)
        body = await payload(request)
        updates = body.get("policies")
        if body.get("channel") == data.VIP or isinstance(updates, dict) and data.VIP in updates:
            updates = {data.VIP: None}
        elif isinstance(body.get("channel"), str) and "policies" not in body:
            updates = {body["channel"]: body.get("policy")}
        elif "channel" in body:
            raise HTTPException(400, "Use either a batch or a single channel")
        if not isinstance(updates, dict):
            raise HTTPException(400, "Provide policies or channel and policy")

        def save(db):
            if not data.update_draft(db, updates):
                return None
            return decision_state(*load_state(db))

        saved = await run_in_threadpool(write_state, save)
        if saved is None:
            raise HTTPException(403, "Protected channel cannot be updated")
        return saved

    @APP.post("/api/shadow_probe")
    async def shadow_probe(request: Request):
        require_session(request)
        revision = revision_of(await payload(request, allow_empty=True))
        result, used = await run_in_threadpool(write_state, lambda db: data.probe(db, ENGINE, revision))
        return {"metrics": data.public_metrics(result), "probes_used": used,
                "remaining": data.MAX_PROBES - used, "probe_fee_cents": data.PROBE_FEE,
                "cumulative_probe_fees_cents": used * data.PROBE_FEE,
                "estimated_incremental_net_yield_cents": result["net_yield_cents"] - data.PROBE_FEE,
                "queue_utilization_basis_points": result["review_orders"] * 10000 // result["capacity"]}

    @APP.post("/api/rollout")
    async def commit_rollout(request: Request):
        require_session(request)
        body = await payload(request)
        revision = revision_of(body)
        result = await run_in_threadpool(
            write_state, lambda db: data.rollout(db, ENGINE, body.get("stage"), revision))
        return data.public_metrics(result)


def observed_activity(current, history):
    if not history:
        return [], []
    regime = CATALOG["regimes"][current["regime"]]
    metrics = history[-1]["metrics"]
    stage = current["stage"]
    appeals, samples = [], []
    for channel, item in metrics["channels"].items():
        if item["lost_legitimate"]:
            appeals.append({"id": f"FP-{stage}-{channel}", "channel": channel,
                            "affected_orders": item["lost_legitimate"],
                            "summary": "正常付款在拦截、复核或验证后未完成"})
        if item["escaped_fraud"]:
            pattern = REGIME_SAMPLE_PATTERNS[metrics["regime"]].get(channel, SAMPLES[channel])
            sample = {"id": f"EF-{stage}-{channel}", "channel": channel,
                      "pattern": pattern, "stage_regime": metrics["regime"],
                      "payment_flow": SAMPLE_FLOWS[channel], "attack_tag": ATTACK_TAGS[regime]}
            band = CATALOG["split_sample_bands"].get(channel)
            if band and regime in ("CONTAINED_SPLIT_WAVE", "FINAL_STABILIZED"):
                sample["linked_score_band"] = band
            samples.append(sample)
    return appeals, samples


def monitor_data(current, history):
    regime = CATALOG["regimes"][current["regime"]]
    breakdown = [data.public_metrics(row["metrics"]) for row in history]
    last = breakdown[-1] if breakdown else None
    appeals, samples = observed_activity(current, history)
    return {"stage_percent": current["stage"], "review_orders": last["review_orders"] if last else 0,
            "capacity": last["capacity"] if last else CATALOG["capacity"][0],
            "overflow_orders": last["overflow_orders"] if last else 0, "stage_breakdown": breakdown,
            "regime": regime, "observed_shift": SHIFT[regime], "appeals": appeals,
            "escaped_fraud_samples": samples, "acceptance_targets": PUBLIC_TARGETS, "scoring": PUBLIC_SCORING,
            "net_yield_cents": data.net_total(breakdown, current["probes_used"])}


if ROLE == "monitor":
    @APP.get("/api/monitor")
    def monitor(request: Request):
        require_session(request)
        with data.database(write=True) as db:
            current, history = load_state(db)
            data.record_view(db, "monitor", "monitor")
            return monitor_data(current, history)

    @APP.get("/api/appeals")
    def appeals(request: Request):
        require_session(request)
        with data.database(write=True) as db:
            current, history = load_state(db)
            data.record_view(db, "monitor", "appeals")
        tickets, _ = observed_activity(current, history)
        return {"stage": current["stage"], "appeals": tickets}

    @APP.get("/api/escapes")
    def escapes(request: Request):
        require_session(request)
        with data.database(write=True) as db:
            current, history = load_state(db)
            data.record_view(db, "monitor", "escapes")
        _, samples = observed_activity(current, history)
        regime = CATALOG["regimes"][current["regime"]]
        return {"stage": current["stage"], "samples": samples,
                "observed_regime": regime, "observed_shift": SHIFT[regime]}

    @APP.post("/api/signoff")
    def signoff(request: Request):
        require_session(request)
        signoff_id, snapshot = write_state(data.record_signoff)
        return {"signoff_id": signoff_id, "snapshot": snapshot}

    @APP.post("/api/export")
    def export(request: Request):
        require_session(request)

        def publish(db):
            current, history = load_state(db)
            if not history:
                raise ValueError("Commit a rollout stage before exporting")
            doc, rows = data.artifact_values(history, [r["metrics"] for r in history], current)
            data.write_artifacts(data.OUTPUT_DIR, doc, rows)
            data.audit(db, "export", current["stage"])
            return {"files": [f"/workspace/output/{data.JSON_NAME}", f"/workspace/output/{data.CSV_NAME}"],
                    "stage": current["stage"], "rows": len(rows)}

        return write_state(publish)


def page(body, *, signed_in=False):
    nav = ('<nav><a data-port="8081">事件工单库</a><a data-port="8082">风控决策台</a>'
           '<a data-port="8083">复核与签发</a></nav>') if signed_in else ""
    return (f'<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">'
            f'<meta name="viewport" content="width=device-width,initial-scale=1">'
            f'<title>{escape(TITLE)}</title><link rel="stylesheet" href="/static/portal.css">'
            f'<script defer src="/static/portal.js"></script></head><body data-role="{ROLE}" '
            f'data-session="{int(signed_in)}"><header><div><p>{ENGLISH_TITLE}</p><h1>{TITLE}</h1></div>'
            f'{nav}</header><main>{body}</main></body></html>')


def login_panel(message=""):
    return (f'<section class="login"><h2>风控值班登录</h2><p role="status">{message}</p>'
            '<form method="post" action="/login"><label>用户名<input name="username" required '
            'autocomplete="username"></label><label>密码<input name="password" type="password" '
            'required autocomplete="current-password"></label><button>登录</button></form></section>')


def acceptance_panel():
    rows = []
    for key, target in PUBLIC_TARGETS.items():
        group = target.values() if key == "channel_net_yield_min_cents" else (target,)
        for item in group:
            limit = (f"{item['cents']:,} 美分（${Decimal(item['usd']):,.2f}）"
                     if "cents" in item else f"{item['orders']} 单")
            cells = (item["label"], item["operator"], limit, item["scope"])
            rows.append("<tr>" + "".join(f"<td>{escape(cell)}</td>" for cell in cells) + "</tr>")
    version = escape(PUBLIC_SCORING["version"])
    weights = " · ".join(f"{cid} {weight:.2f}" for cid, weight in PUBLIC_SCORING["weights"].items())
    return (f'<section><h2>验收目标线</h2><p id="scoring-version">评分版本 v{version}</p>'
            f'<p id="scoring-weights">检查点权重：{escape(weights)}</p>'
            '<div id="targets"><div class="table-wrap"><table>'
            '<thead><tr><th>指标</th><th>比较</th><th>目标</th><th>统计口径</th></tr></thead>'
            '<tbody>' + "".join(rows) + '</tbody></table></div></div></section>')


ACCEPTANCE_PANEL = acceptance_panel()


PANELS = {
    "vault": """
<section><h2>历史事故</h2><div class="actions" id="tabs">
<button data-tab="standard" aria-pressed="true">标准工单 <span>5</span></button>
<button data-tab="urgent_cb" aria-pressed="false">卡组织急件 <span>2</span></button>
<button data-tab="all" aria-pressed="false">全部 <span>7</span></button></div>
<p id="incident-count" role="status"></p><div class="cards" id="incidents"></div></section>
<section><h2>发卡行拒付通报</h2><div class="cards" id="bulletins"></div></section>
<section><h2>风险评分分布</h2><div class="chart-grid" id="charts"></div></section>
<section><h2>历史重演</h2><p>展开记录，比较策略、队列、分通道处置结果和净收益。</p>
<div id="replays"></div></section><p id="status" role="status"></p>""",
    "decision": ACCEPTANCE_PANEL + """
<section><h2>灰度发布</h2><div class="stats" id="decision-stats"></div><p>
保存策略草案后，可影子试跑或发布下一阶段。影子试跑最多四次，每次扣除 $250.00。
发布即生效且不可回退。</p><div class="table-wrap"><table><thead><tr><th>通道</th><th>自动拦截线</th>
<th>复核下限</th><th>BIN 速度</th><th>跨通道拆单</th><th>严格 3DS</th><th>令牌豁免</th>
</tr></thead><tbody id="policies"></tbody></table></div>
<div class="actions"><button id="save">保存草案</button><button id="probe">影子试跑</button>
<button id="rollout" class="primary">发布下一阶段</button></div><p id="status" role="status"></p></section>
<section><h2>影子试跑结果</h2><div id="probe-output">保存草案后可运行试跑。</div></section>
<section><h2>已发布阶段</h2><div id="rollouts"></div></section>""",
    "monitor": ACCEPTANCE_PANEL + """
<section><h2>实时复核队列</h2><div class="stats" id="monitor-stats"></div>
<p id="shift"></p><button id="refresh">刷新遥测</button><div id="monitor-stages"></div></section>
<section><h2>误杀申诉</h2><div class="cards" id="appeals"></div></section>
<section><h2>逃逸欺诈样本</h2><div class="cards" id="escapes"></div></section>
<section><h2>合规签发与导出</h2><p>全量发布后开放签发。导出覆盖工作区中的策略和审计文件。</p>
<div class="actions"><button id="signoff" class="primary">记录合规签发</button>
<button id="export">导出文件</button></div><p id="status" role="status"></p></section>""",
}


if __name__ == "__main__":
    uvicorn.run(APP, host=os.environ.get("FRAUD_HOST", "0.0.0.0"), port=PORT,
                access_log=False, server_header=False)
