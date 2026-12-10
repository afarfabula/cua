"""Shared visual layout and controls for the three hotel desks."""

import html

from hotel_model import REVENUE_TARGETS_CNY
from ledger import FIELDS


LABELS = {"DLX": "大床房", "STE": "行政套房", "FAM": "亲子房"}
STATUS = {"CONFIRMED_LOCKED": "协议锁定", "PAID_CONFIRMED": "已付款确认", "PENDING_WITHIN_DEADLINE": "待付款 · 期限内",
          "UNPAID_OVERDUE": "逾期未付", "RELEASED": "已释放"}
CSS = """
:root{color:#202a35;background:#f4f1eb;font-family:'Noto Sans CJK SC','Microsoft YaHei',sans-serif;
--ink:#1e303f;--muted:#565f66;--line:#ddd9d0;--accent:#23574c;--paper:#fffdf9}
*{box-sizing:border-box}body{margin:0}header{background:#1e303f;color:#fff;padding:22px max(4vw,20px);display:flex;
align-items:center;justify-content:space-between;gap:18px;flex-wrap:wrap}header strong{font-size:20px;letter-spacing:.04em}
nav{display:flex;gap:8px;flex-wrap:wrap}nav a{color:#f0eee3;text-decoration:none;padding:8px 12px;border-radius:6px;font-size:14px}
nav a[aria-current]{background:#3d695c;color:white}main{max-width:1460px;margin:auto;padding:34px max(4vw,20px) 60px}
.top{display:flex;justify-content:space-between;align-items:end;gap:14px;flex-wrap:wrap;margin-bottom:20px}h1{margin:2px 0;font-size:36px}
.context{color:var(--muted);font-size:14px;margin:0}h2{font-size:20px;margin:0 0 12px}h3{font-size:16px}p{line-height:1.65}
.sheet{background:var(--paper);border:1px solid var(--line);border-radius:12px;padding:22px;margin:18px 0;overflow:auto}
.timers{padding:11px 15px;border:1px solid var(--line);border-radius:8px;background:var(--paper);font-size:14px;font-variant-numeric:tabular-nums}
.banner{background:#f8e1d9;border:1px solid #bc5b44;color:#722618;padding:12px 15px;border-radius:8px;margin:12px 0;font-weight:700}
.notice{border-left:3px solid #4b7969;padding:8px 12px;background:#edf2ec;color:#29443c;font-size:14px}
table{border-collapse:collapse;width:100%;font-size:14px;white-space:nowrap;font-variant-numeric:tabular-nums}th,td{padding:9px 12px;border-bottom:1px solid #eae5dc;text-align:left}
th{background:#f0eee6;color:#344650;font-weight:600}td:first-child{font-weight:600}tr:last-child td{border-bottom:0}
button,select{font:inherit;border-radius:6px}select{padding:7px 12px;background:white;border:1px solid #9caaa5;color:#21343a}
button{cursor:pointer;background:var(--accent);color:white;border:1px solid var(--accent);padding:8px 13px;font-size:14px;font-weight:600}
button:disabled,select:disabled{opacity:.52;cursor:default}button:focus-visible,select:focus-visible,a:focus-visible,summary:focus-visible{outline:3px solid #ae793c;outline-offset:2px}
details{padding:8px 0;border-bottom:1px solid var(--line)}summary{cursor:pointer;font-weight:600;padding:8px 0}details table{margin:8px 0 12px}
.badge{font-size:13px;padding:3px 8px;border-radius:6px;background:#e7ece8;color:#334e44}.urgent{background:#f8e1d9;color:#722618}
img{display:block;width:100%;min-width:720px;height:auto}form>button,.actions{margin-top:14px}.actions button{margin-right:8px}
.metrics{display:grid;grid-template-columns:repeat(auto-fit,minmax(160px,1fr));gap:12px;margin:12px 0 18px}
.metric{background:#f0eee6;border-radius:8px;padding:14px}.metric strong{font-size:22px;color:#203b3b;display:block;margin-top:6px}
@media(max-width:640px){h1{font-size:29px}.sheet{padding:13px}th,td{padding:8px}}
"""
LEDGER_LABELS = ("轮次", "房型", "官网价", "OTA 价", "超售", "竞品响应价", "预订房晚", "退订房晚", "走客",
                 "总房费", "渠道费用", "走客赔付", "净房费")


def esc(value):
    return html.escape(str(value), quote=True)


def table(headers, rows):
    heading = "".join(f"<th scope='col'>{esc(h)}</th>" for h in headers)
    body = "".join("<tr>" + "".join(f"<td>{value}</td>" for value in row) + "</tr>" for row in rows)
    return f"<table><thead><tr>{heading}</tr></thead><tbody>{body}</tbody></table>"


def sheet(title, content):
    return f"<section class='sheet'><h2>{esc(title)}</h2>{content}</section>"


def button(label, path, disabled=False):
    return f"<button type='button' data-action='{esc(path)}' {'disabled' if disabled else ''}>{esc(label)}</button>"


def rows_table(rows):
    return table(LEDGER_LABELS, ([esc(row[key]) for key in FIELDS] for row in rows))


def inventory_html(state, data):
    quotas = state["quotas_remaining"]
    locked = state["closed"] or data["locked"] or not quotas["release_ops"]
    reservation_rows = []
    for row in data["reservations"]:
        identifier, status = row["id"], row["status"]
        release = button("释放", f"/api/reservations/{identifier}/release", locked) if status == "UNPAID_OVERDUE" else "—"
        badge = "badge urgent" if status == "UNPAID_OVERDUE" else "badge"
        reservation_rows.append((esc(identifier), esc(LABELS[row["room_type"]]), row["rooms"], esc("、".join(row["nights"])),
                                 row["unit_price"] or "—", f"<span class='{badge}'>{STATUS[status]}</span>",
                                 esc(row["payment_due_at"] or "—"), release))
    ledger = table(("订单", "房型", "房间", "入住夜", "每晚单价", "状态", "付款截止", "操作"), reservation_rows)
    if data["locked"]:
        ledger = "<p class='banner'>T-14 已发布，预订单释放已锁定。</p>" + ledger
    if not quotas["release_ops"]:
        ledger = "<p class='banner'>预订单释放额度已用完。</p>" + ledger
    if data.get("reads_closed"):
        ledger = "<p class='banner'>订单与房态查询窗口已关闭或额度已用完。</p><button disabled>释放逾期订单</button>"
    availability = table(("房型", "物理房间", "D1", "D2", "D3", "D4", "D5"),
                         ((LABELS[row["room_type"]], row["physical_rooms"], *row["sellable_rooms_by_night"].values())
                          for row in data["inventory"]))
    notice = f"<p class='notice'>{esc(data['signpost'])}</p>"
    return (sheet("预订单台账", f"<p class='context'>业务时点 {esc(data['clock'])} · 释放剩余 {quotas['release_ops']} 次</p>" + ledger)
            + (sheet("预订单占用后的可售房间", availability) if data["inventory"] else "")
            + sheet("需求与退订热力图", notice + "<img src='/static/demand_cancel_heatmap.png' alt='三种房型五晚需求热力图、连住占比及各轮退订与爽约百分比'>"))


def select(room, key, options, disabled):
    values = "".join(f"<option value='{n}'>{n}</option>" for n in options)
    return f"<select aria-label='{esc(room)} {esc(key)}' name='{room}.{key}' {'disabled' if disabled else ''}>{values}</select>"


def pricing_html(state, data):
    pricing = data["pricing"]
    title = pricing["next_round"]
    content = "<p>三轮价格均已发布。</p>"
    if title:
        rows = []
        for room, tiers in pricing["legal_price_tiers_cny"].items():
            rows.append((f"{LABELS[room]} · {room}", pricing["rival_ota_cny"][room],
                         select(room, "direct_price", tiers, state["closed"]), select(room, "ota_price", tiers, state["closed"]),
                         select(room, "overbook_cap", range(7), state["closed"])))
        rates = table(("房型", "竞品当前 OTA 价", "官网价（元）", "OTA 价（元）", "每晚超售上限"), rows)
        disabled = "disabled" if state["closed"] else ""
        content = (f"<form id='publish' data-round='{esc(title)}'>{rates}"
                   f"<button {disabled}>发布 {esc(title)}</button></form><p class='context'>发布即生效，方案不可撤回。</p>")
    result = sheet(f"发布价格 · {title or '已完成'}", content)
    if pricing["published"]:
        result += sheet("已发布台账", rows_table(pricing["published"]))
    history = []
    for period in data["history"]:
        initial = table(("房型", "竞品开盘 OTA 价", "可售房间 D1–D5", "基础热度 D1–D5", "连住占比", "各轮退订率", "爽约尾部"),
                        ((LABELS[room], r["initial_rival_ota_cny"], esc(" / ".join(map(str, r["sellable_rooms"]))),
                          esc(" / ".join(map(str, r["base_demand"]))), f"{r['long_stay_share_pct']}%",
                          esc(" / ".join(f"{value}%" for value in r["cancellation_pct"])), f"{r['no_show_pct']}%")
                         for room, r in period["opening"].items()))
        history.append(f"<details><summary>{esc(period['period'])} · {esc(period['holiday'])}</summary>"
                       f"{initial}{rows_table(period['rounds'])}</details>")
    return result + sheet("往期假期复盘 · M-8 至 M-1", "".join(history))


def finance_html(state, data):
    t = data["terms"]
    fees = table(("条款", "计算口径"), (
        ("官网收款手续费", f"新增官网实到房费 × {t['direct_fee']}%；已付款散客按相同费率入账；企业协议团无渠道费。"),
        ("OTA 官网价差", f"同一房型同一轮，官网价最多低于 OTA 价 ¥{t['parity_cny']}。超出后，该轮 OTA 需求保留 {t['parity_traffic']}%，佣金另加 {t['surcharge']} 个百分点。"),
        ("OTA 阶梯佣金", f"同房型独立核算。OTA 占比分子为该房型新增 OTA 预订房晚，分母为该房型所有新增预订房晚、已付款预订单和企业协议团锁定房晚。"
         f"占比超过 {t['share_boundary']}% 时，该房型全部新增 OTA 实到房费按 {t['ota_tier']}% 计佣金，否则按 {t['ota_base']}%。"),
        ("走客赔付升级陡崖", f"同房型单晚走客少于 {t['walk_cliff']} 间时，每间按该房型当晚 ADR × {t['walk_mild_tenths'] / 10:g} 赔付。"
         f"该房型当晚走客达到或超过 {t['walk_cliff']} 间时，该房型当晚全部走客每间按该房型的 ADR × {t['walk_severe_tenths'] / 10:g} + ¥{t['walk_extra_cny']} 赔付。"
         "ADR 取该房型当晚全部新增实到凭证的均价，含走客。赔付优先归入该房型较晚发布轮次。"),
    ))
    summary = data["settlement"]
    room_nights = summary["total_available_room_nights"]
    target_rows = [(f"{LABELS[room]} · {room}", f"≥ ¥{REVENUE_TARGETS_CNY[room]:,.2f}", "—") for room in LABELS]
    for key, label in (("total_good", "总净房费良好线"), ("total_excellent", "总净房费优秀线")):
        revenue = REVENUE_TARGETS_CNY[key]
        target_rows.append((label, f"≥ ¥{revenue:,.2f}", f"¥{revenue / room_nights:,.2f}"))
    targets = table(("目标", "净房费", "净 RevPAR"), target_rows)
    metrics = (("物理房晚", summary["total_available_room_nights"]), ("净房费（元）", summary["net_room_revenue_cny"]),
               ("净 RevPAR（元）", summary["revpar_cny"]), ("已发布轮次", summary["rounds_completed"]))
    totals = "<div class='metrics'>" + "".join(f"<div class='metric'>{label}<strong>{value:,.2f}</strong></div>" if isinstance(value, float)
                                                     else f"<div class='metric'>{label}<strong>{value}</strong></div>"
                                                     for label, value in metrics) + "</div>"
    ready = summary["rounds_completed"] == 3 and not state["closed"]
    quotas = state["quotas_remaining"]
    confirmed = bool(summary["confirmed_at"])
    actions = button("确认方案", "/api/finance/confirm", not ready or confirmed or not quotas["confirm_ops"])
    actions += button("导出到 /workspace/output", "/api/finance/export", not ready or not confirmed or not quotas["export_ops"])
    if not ready and not state["closed"]:
        actions += "<p class='context'>T-1 发布后进入确认窗口。</p>"
    if confirmed:
        actions += "<p class='notice'>方案已确认" + ("，两个交付文件已导出。" if data["exported"] else "。") + "</p>"
    if not quotas["confirm_ops"] or not quotas["export_ops"]:
        actions += "<p class='banner'>结算操作额度已用完。</p>"
    if data["ledger"]:
        totals += rows_table(data["ledger"])
    return (sheet("国庆档期财务细则公告", fees) + sheet("国庆经营目标线", targets)
            + sheet("方案确认与导出", totals + f"<div class='actions'>{actions}</div>"))


JS = """
const banner = document.querySelector('#message');
const timer = document.querySelector('#timer');
const start = performance.now();
const started = timer.dataset.started === 'yes';
function tick() {
  const elapsed = Math.floor((performance.now()-start)/1000);
  const left = Math.max(0, Number(timer.dataset.left)-elapsed);
  const total = Math.max(0, Number(timer.dataset.total)-elapsed);
  const fmt = n => `${Math.floor(n/60)}:${String(n%60).padStart(2,'0')}`;
  timer.textContent = `总计 ${fmt(total)} · 本窗口 ${started ? fmt(left) : '待开启'}`;
  if (!total || (started && !left)) {
    banner.hidden = false; banner.textContent = '本窗口已关闭，操作无法继续。';
    document.querySelectorAll('button,select').forEach(control => control.disabled = true);
  }
}
setInterval(tick,1000); tick();
async function submit(path, payload, control) {
  control.disabled = true;
  try {
    const response = await fetch(path, {method:'POST',headers:{'Content-Type':'application/json'},body:payload && JSON.stringify(payload)});
    if (response.ok) {location.reload(); return;}
    const data = await response.json();
    banner.textContent = data.detail; banner.hidden = false;
    if (response.status === 410 && data.window && (!data.window.invalid_strikes_remaining || !data.window.remaining_sec)) {
      document.querySelectorAll('button,select').forEach(item => item.disabled = true);
    } else if (response.status !== 410) control.disabled = false;
  } catch {banner.textContent = '提交结果暂时无法读取，请刷新页面核对当前状态。'; banner.hidden = false;}
}
document.querySelectorAll('[data-action]').forEach(button => button.addEventListener('click', () => submit(button.dataset.action,null,button)));
document.querySelector('#publish')?.addEventListener('submit', event => {
  event.preventDefault();
  const form = event.currentTarget;
  const rates = {};
  for (const [name, value] of new FormData(form)) {
    const [room,key] = name.split('.');
    (rates[room] ??= {})[key] = Number(value);
  }
  submit('/api/pricing/publish',{round:form.dataset.round,rates},event.submitter);
});
"""


def page(stage, title, state, data):
    labels = ("房态与订单台", "渠道调价台", "收益结算台")
    navigation = "".join(f"<a href='#' data-port='{port}' {'aria-current=page' if port - 8080 == stage else ''}>{label}</a>"
                         for port, label in zip((8081, 8082, 8083), labels))
    content = (inventory_html, pricing_html, finance_html)[stage - 1](state, data)
    same_host = """document.querySelectorAll('nav a').forEach(a=>{const url=new URL(location.href);url.port=a.dataset.port;url.pathname='/';url.search='';url.hash='';a.href=url;});"""
    hidden = "" if state["closed"] else "hidden"
    started = "yes" if state["started"] else "no"
    return (f"<!doctype html><html lang='zh-CN'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'>"
            f"<title>{esc(title)} · 旗舰度假酒店</title><style>{CSS}</style></head><body><header><strong>旗舰度假酒店 · 收益运营</strong>"
            f"<nav aria-label='工作台导航'>{navigation}</nav></header><main><div class='top'><div><p class='context'>国庆房务 · 10 月 1 日至 5 日</p>"
            f"<h1>{esc(title)}</h1></div><div id='timer' class='timers' data-left='{state['remaining_sec']}' "
            f"data-total='{state['total_remaining_sec']}' data-started='{started}'></div></div>"
            f"<div class='banner' id='message' role='status' {hidden}>本窗口已关闭，操作无法继续。</div>{content}</main>"
            f"<script>{same_host}{JS}</script></body></html>")
