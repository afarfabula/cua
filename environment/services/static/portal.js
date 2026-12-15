"use strict";
const element = (id) => document.getElementById(id);
const guards = ["bin_velocity_guard", "cross_channel_split_guard", "strict_3ds_device_lock",
    "token_whitelist_exempt"];
const formatMoney = new Intl.NumberFormat("en-US", { style: "currency", currency: "USD" });
const money = (cents) => formatMoney.format(cents / 100);
const node = (tag, text, className) => {
    const result = document.createElement(tag);
    if (text !== undefined) result.textContent = text;
    if (className) result.className = className;
    return result;
};
async function api(path, body, method = "POST") {
    const options = body === undefined ? {} : {
        method, headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
    };
    const response = await fetch(path, options);
    const result = await response.json();
    if (!response.ok) throw new Error(result.detail || response.statusText);
    return result;
}
function status(message, error = false) {
    const target = element("status");
    target.textContent = message;
    target.className = error ? "error" : "";
}
function action(id, callback) {
    const button = element(id);
    button.addEventListener("click", async () => {
        button.disabled = true;
        try {
            await callback();
        } catch (error) {
            status(error.message, true);
        } finally {
            button.disabled = button.dataset.locked === "true";
        }
    });
}
function lock(id, disabled) {
    const button = element(id);
    button.dataset.locked = String(disabled);
    button.disabled = disabled;
}
function card(id, title, summary) {
    const item = node("article");
    item.append(node("small", id), node("h3", title), node("p", summary));
    return item;
}
function statistics(target, pairs) {
    target.replaceChildren(...pairs.map(([label, result]) => {
        const item = node("div", undefined, "stat");
        item.append(node("small", label), node("strong", result));
        return item;
    }));
}
function table(headers, rows) {
    const div = node("div", undefined, "table-wrap");
    const sheet = node("table");
    const header = sheet.createTHead().insertRow();
    for (const title of headers) header.append(node("th", title));
    const body = sheet.createTBody();
    for (const values of rows) {
        const line = body.insertRow();
        for (const value of values) line.append(node("td", value));
    }
    div.append(sheet);
    return div;
}
function renderCalibration({acceptance_targets: targets, scoring}) {
    element("scoring-version").textContent = "评分版本 v" + scoring.version;
    const weights = Object.entries(scoring.weights).map(([id, weight]) => id + " " + weight.toFixed(2));
    element("scoring-weights").textContent = "检查点权重：" + weights.join(" · ");
    const rows = Object.entries(targets).flatMap(([key, target]) =>
        key === "channel_net_yield_min_cents" ? Object.values(target) : [target]);
    element("targets").replaceChildren(table(["指标", "比较", "目标", "统计口径"],
        rows.map(({label, operator, cents, orders, scope}) =>
            [label, operator, cents === undefined ? orders + " 单" :
                cents.toLocaleString("en-US") + " 美分（" + money(cents) + "）", scope])));
}
function metricsTable(metrics) {
    return table(["通道", "正常订单", "欺诈订单", "正常成交", "正常流失", "逃逸欺诈", "灰单", "溢出", "复核费用", "净收益"],
        Object.entries(metrics.channels).map(([id, x]) => [id, x.legitimate_orders, x.fraud_orders, x.completed_legitimate,
            x.lost_legitimate, x.escaped_fraud, x.review_orders, x.overflow_orders, money(x.review_cost_cents), money(x.net_yield_cents)]));
}
function details(title, content) {
    const panel = node("details");
    panel.append(node("summary", title), content);
    return panel;
}
function metricLabel(x) {
    return x.stage_percent + "% · " + x.regime + " · 灰单 " + x.review_orders
        + "/" + x.capacity + " · 溢出 " + x.overflow_orders + " · " + money(x.net_yield_cents);
}
async function vault() {
    async function incidents(tab) {
        const response = await api("/api/incidents?tab=" + tab);
        element("incident-count").textContent = "共 " + response.total_count + " 起 · 当前 " + response.returned + " 起";
        element("incidents").replaceChildren(...response.incidents.map((x) => {
            const item = card(x.id, x.title, x.summary);
            item.append(details(x.drill_case.id + " · 历史演练", node("pre", JSON.stringify(x.drill_case, null, 2))));
            return item;
        }));
        for (const button of element("tabs").querySelectorAll("button")) {
            button.setAttribute("aria-pressed", String(button.dataset.tab === tab));
        }
    }
    element("tabs").addEventListener("click", (event) => {
        const button = event.target.closest("button");
        if (button) incidents(button.dataset.tab).catch((error) => status(error.message, true));
    });
    const [, bulletins, charts, replay] = await Promise.all([
        incidents("standard"), api("/api/bulletins"), api("/api/charts"), api("/api/replays"),
    ]);
    element("bulletins").replaceChildren(...bulletins.bulletins.map(
        (x) => card(x.id + " · " + x.channel, x.title, x.notice)));
    element("charts").replaceChildren(...charts.charts.map((x) => {
        const figure = node("figure");
        const img = node("img");
        img.src = x.url;
        img.alt = x.title + " 风险评分和正常突发对照";
        img.width = 1000;
        img.height = 640;
        figure.append(img, node("figcaption", x.title + " · " + x.channel));
        return figure;
    }));
    element("replays").replaceChildren(...replay.replays.map((x) => {
        const body = node("div");
        body.append(node("p", metricLabel(x.metrics)), metricsTable(x.metrics),
            table(["通道", "拦截线", "复核下限", "开启的联合防护"],
                Object.entries(x.policies).map(([id, p]) => [id, p.auto_block_score, p.manual_review_floor,
                    guards.filter((g) => p.joint_guards[g]).join(", ") || "—"])),
            details("完整结果", node("pre", JSON.stringify(x.metrics, null, 2))));
        if (x.fraud_samples) {
            body.append(table(["关联样本", "评分分段", "攻击标签"],
                x.fraud_samples.map((sample) => [sample.channel, sample.score_band.join("–"), sample.attack_tag])));
        }
        return details(x.id + " · " + x.title + " · " + money(x.metrics.net_yield_cents), body);
    }));
}
function selectScore(min, max, value, label) {
    const select = node("select");
    select.setAttribute("aria-label", label);
    for (let score = min; score <= max; score += 5) {
        const option = node("option", score);
        option.value = String(score);
        select.append(option);
    }
    select.value = String(value);
    return select;
}
async function decision() {
    let state;
    const editors = new Map();
    async function refresh() {
        let channels;
        [state, channels] = await Promise.all([api("/api/state"), api("/api/channels")]);
        renderCalibration(state);
        statistics(element("decision-stats"), [["已上线", state.stage + "%"],
            ["下一阶段", state.next_stage === null ? "已全量" : state.next_stage + "%"],
            ["试跑已用", state.probes_used + "/" + state.max_probes],
            ["累计净收益", money(state.net_yield_cents)]]);
        editors.clear();
        const body = element("policies");
        body.replaceChildren();
        for (const channel of channels.channels) {
            const row = body.insertRow();
            row.append(node("th", channel.name + " · " + channel.id));
            if (channel.protected) {
                const policy = node("td", "受保护 · 大商户免审直通", "protected");
                policy.colSpan = 6;
                row.append(policy);
                continue;
            }
            const p = channel.policy;
            const block = selectScore(55, 95, p.auto_block_score, channel.id + " 自动拦截线");
            const floor = selectScore(40, 95, p.manual_review_floor, channel.id + " 复核下限");
            const toggle = () => {
                for (const option of floor.options) option.disabled = Number(option.value) > Number(block.value);
                if (Number(floor.value) > Number(block.value)) floor.value = block.value;
            };
            toggle();
            block.addEventListener("change", toggle);
            row.insertCell().append(block);
            row.insertCell().append(floor);
            const switches = guards.map((guard) => {
                const input = node("input");
                input.type = "checkbox";
                input.checked = p.joint_guards[guard];
                input.setAttribute("aria-label", channel.id + " " + guard);
                row.insertCell().append(input);
                return input;
            });
            for (const input of [block, floor, ...switches]) input.disabled = state.next_stage === null;
            editors.set(channel.id, { block, floor, switches });
        }
        element("rollout").textContent = state.next_stage === null ? "已全量" : "发布 " + state.next_stage + "%";
        lock("save", state.next_stage === null);
        lock("probe", state.next_stage === null || state.probes_used >= state.max_probes);
        lock("rollout", state.next_stage === null);
        element("rollouts").replaceChildren(...state.stage_history.map(
            (item) => details(metricLabel(item), metricsTable(item))));
    }
    function policies() {
        return Object.fromEntries(Array.from(editors, ([id, x]) => [id, {
            auto_block_score: Number(x.block.value), manual_review_floor: Number(x.floor.value),
            joint_guards: Object.fromEntries(guards.map((g, i) => [g, x.switches[i].checked])),
        }]));
    }
    async function save() {
        const draft = await api("/api/policy", { policies: policies() }, "PUT");
        return draft.revision;
    }
    action("save", async () => {
        await save();
        await refresh();
        status("已保存草案。");
    });
    action("probe", async () => {
        const revision = await save();
        const x = await api("/api/shadow_probe", { revision });
        element("probe-output").replaceChildren(node("p", metricLabel(x.metrics) + " · 扣本次试跑费后 "
            + money(x.estimated_incremental_net_yield_cents)), metricsTable(x.metrics));
        await refresh();
        status("影子试跑已记录。");
    });
    action("rollout", async () => {
        const nextStage = state.next_stage;
        if (!window.confirm("确认发布至 " + nextStage + "%？此操作会立即生效且不可回退。")) return;
        const revision = await save();
        await api("/api/rollout", { stage: nextStage, revision });
        await refresh();
        status("已发布 " + nextStage + "%。请查看复核监控台。");
    });
    await refresh();
}
async function monitor() {
    async function refresh() {
        const x = await api("/api/monitor");
        renderCalibration(x);
        statistics(element("monitor-stats"), [["已上线", x.stage_percent + "%"],
            ["灰单", x.review_orders + " / " + x.capacity], ["溢出", x.overflow_orders],
            ["累计净收益", money(x.net_yield_cents)]]);
        element("shift").textContent = x.regime + " · " + x.observed_shift;
        element("monitor-stages").replaceChildren(...x.stage_breakdown.map(
            (item) => details(metricLabel(item), metricsTable(item))));
        element("appeals").replaceChildren(...x.appeals.map((item) =>
            card(item.id, "涉及 " + item.affected_orders + " 笔正常订单", item.summary)));
        element("escapes").replaceChildren(...x.escaped_fraud_samples.map((item) =>
            card(item.id, item.channel, [item.pattern, item.payment_flow, item.attack_tag,
                item.linked_score_band?.join("–")].filter(Boolean).join(" · "))));
        if (!x.appeals.length) element("appeals").append(node("p", "暂无申诉。"));
        if (!x.escaped_fraud_samples.length) element("escapes").append(node("p", "暂无逃逸样本。"));
        lock("signoff", x.stage_percent !== 100);
        lock("export", x.stage_percent === 0);
    }
    action("refresh", refresh);
    action("signoff", async () => {
        const record = await api("/api/signoff", {});
        status("合规签发已记录，编号 " + record.signoff_id + "。");
    });
    action("export", async () => {
        const result = await api("/api/export", {});
        status("已导出 " + result.files.join(" 和 ") + "，审计共 " + result.rows + " 行。");
    });
    await refresh();
}
if (document.body.dataset.session === "1") {
    for (const link of document.querySelectorAll("[data-port]")) {
        const destination = new URL(location.href);
        destination.port = link.dataset.port;
        destination.pathname = "/";
        destination.search = "";
        link.href = destination.href;
    }
    ({ vault, decision, monitor })[document.body.dataset.role]()
        .catch((error) => status(error.message, true));
}
