import {api, fill, node, status} from "./common.js";

const keys = ["STRAT-A", "STRAT-B", "STRAT-C", "STRAT-D", "STRAT-E"];
const number = new Intl.NumberFormat("zh-CN");
const formatPercent = basisPoints => `${(basisPoints / 100).toFixed(2)}%`;
const formatTrust = basisPoints => (basisPoints / 100).toFixed(2);
const metrics = {
  effective_engage: "有效互动", lag1_retention: "次日留存收益",
  lag1_report_penalty: "次日举报扣分", eco_imbalance_penalty: "生态失衡扣分",
  net_value: "T+1 生态净价值", new_cohort_net: "新用户净分", vet_cohort_net: "核心老用户净分",
  report_rate_bp: "举报率", hhi_bp: "集中度 HHI", max_bucket: "最大策略配比",
};

function dataList(fields) {
  return node("dl", {class: "data-list"}, fields.map(([label, value]) =>
    node("div", {}, node("dt", {}, label), node("dd", {}, String(value)))));
}

function details(title, ...contents) {
  return node("details", {}, node("summary", {}, title), ...contents);
}

function stateStats(state) {
  return dataList([
    ["新用户占比", formatPercent(state.new_share)],
    ["核心老用户占比", formatPercent(10000 - state.new_share)],
    ["社区信任", formatTrust(state.trust)],
    ["冷启动内容池", number.format(state.seed_pool)],
    ...state.fatigue.map((value, index) => [`${keys[index]} 疲劳`, number.format(value)]),
  ]);
}

function allocationStats(allocation, ctrl = 10) {
  return dataList([...keys.map(key => [key, `${allocation[key]}%`]), ["CTRL-BASE", `${ctrl}%`]]);
}

function reportDetails(day, label) {
  const t1 = day.t1_breakdown;
  const translated = Object.entries(metrics).map(([key, name]) => {
    const value = t1[key];
    const visual = key === "report_rate_bp" || key === "hhi_bp" ? formatPercent(value) : number.format(value);
    return [name, visual];
  });
  return details(label,
    node("div", {class: "report-grid"},
      node("div", {}, node("h3", {}, "分流配比"), allocationStats(day.allocation, day.ctrl_base)),
      node("div", {}, node("h3", {}, "T+0 与 T+1"),
        dataList([["T+0 点击指数", number.format(day.t0_clicks)], ...translated]))),
    node("div", {class: "report-grid"},
      node("div", {}, node("h3", {}, "发布前状态"), stateStats(day.state_before)),
      node("div", {}, node("h3", {}, "次晨状态"), stateStats(day.state_after))));
}

function timeline(data) {
  return Array.from({length: 4}, (_, index) => {
    const day = index + 1;
    const done = day <= data.published_reports.length;
    const current = day === data.current_day;
    const step = done ? "已锁定" : current ? "今日可发布" : "等待上一日";
    const attrs = {class: done ? "done" : current ? "current" : ""};
    if (current) attrs["aria-current"] = "step";
    return node("div", attrs, node("strong", {}, `Day ${day}`), node("span", {}, step));
  });
}

function renderState(data) {
  const state = data.state;
  const progress = data.current_day === null ? "Day 4 结束状态" : `Day ${data.current_day} 晨间`;
  return [node("p", {class: "byline"}, progress),
    node("h3", {}, state.regime_name),
    node("code", {}, state.regime_tag),
    node("p", {}, state.regime_brief),
    stateStats(state)];
}

function renderForm(data) {
  if (data.archive_status === "archived") {
    return node("div", {class: "receipt"}, node("h3", {}, "已归档"),
      node("p", {}, "已输出到 /workspace/output/"),
      node("ul", {}, ["traffic_allocation.csv", "experiment_report.json"].map(
        file => node("li", {}, node("code", {}, file)))),
      node("p", {class: "byline"}, `回执 ${data.receipt.id}`));
  }
  if (data.archive_status === "ready") {
    const archive = node("button", {type: "button"}, "归档并导出");
    archive.addEventListener("click", () => submit(archive, "/api/archive", {}, "四日实验已归档。"));
    return node("div", {}, node("h3", {}, "四天均已发布"), archive);
  }
  const saved = data.published_reports.at(-1)?.allocation;
  const inputs = keys.map(key =>
    node("input", {type: "number", name: key, min: "0", max: "90", step: "1", required: "",
      value: saved?.[key] ?? "18"}));
  const control = node("input", {type: "number", name: "CTRL-BASE", value: "10", readonly: ""});
  const inputsGrid = node("div", {class: "inputs"}, [...keys, "CTRL-BASE"].map((key, index) =>
    node("label", {}, node("span", {}, key), index === keys.length ? control : inputs[index])));
  const total = node("p", {class: "allocation-total", "aria-live": "polite"});
  const button = node("button", {type: "submit"}, `发布 Day ${data.current_day}`);
  const form = node("form", {}, inputsGrid, total,
    node("p", {class: "byline"}, "发布会立即消耗曝光并锁定当日配比。"), button);
  function check() {
    const combined = inputs.reduce((sum, input) => sum + (Number(input.value) || 0), 0);
    total.textContent = `可调配比合计 ${combined} / 90`;
    const valid = combined === 90 && inputs.every(input => input.validity.valid);
    total.classList.toggle("error", !valid);
    button.disabled = !valid;
  }
  form.addEventListener("input", check);
  form.addEventListener("submit", event => {
    event.preventDefault();
    const allocations = Object.fromEntries(inputs.map(input => [input.name, Number(input.value)]));
    submit(button, "/api/publish", {day: data.current_day, ctrl_base: Number(control.value), allocations},
      `Day ${data.current_day} 已锁定，生态日报已更新。`);
  });
  check();
  return form;
}

async function submit(button, path, payload, message) {
  button.disabled = true;
  try {
    await api(path, payload);
    status(message);
    await refresh();
  } catch (error) {
    status(error.message, true);
    button.disabled = false;
  }
}

async function refresh() {
  const data = await api("/api/overview");
  fill("timeline", timeline(data));
  fill("state", renderState(data));
  fill("allocation", renderForm(data));
  const reports = data.published_reports.slice().reverse().map(day =>
    reportDetails(day, `Day ${day.day} · 净价值 ${number.format(day.t1_breakdown.net_value)}${day.redline_violations ? " · 触及红线" : ""}`));
  if (reports.length) reports[0].open = true;
  fill("reports", reports.length ? reports : [node("p", {class: "empty"}, "首日发布后生成日报。")]);
  fill("targets", dataList([
    ["Day 1–2 生态净分", data.targets.phase12_net],
    ["Day 3–4 生态净分", data.targets.phase34_net],
    ["新用户四日生态净分", data.targets.new_cohort_total],
    ["核心老用户四日生态净分", data.targets.vet_cohort_total],
    ["四日累计生态净分", data.targets.total_net_value],
  ].map(([label, target]) => [label, `≥ ${target} 分`])));
  fill("history", data.history.map(row =>
    reportDetails(row, `${row.id} · ${row.regime_tag} · 净价值 ${number.format(row.t1_breakdown.net_value)}`)));
  fill("buckets", node("div", {class: "strategy-list"}, data.buckets.map(bucket =>
    node("article", {}, node("h3", {}, `${bucket.id} · ${bucket.name}`), node("p", {}, bucket.description)))),
    dataList([["次日举报率上限", formatPercent(data.redlines.report_rate_bp)],
      ["结算后信任下限", formatTrust(data.redlines.trust_after_min)],
      ["单策略最大配比", `${data.redlines.max_bucket}%`],
      ["集中度上限", formatPercent(data.redlines.hhi_bp)],
      ["配比平方和上限", data.redlines.sum_weight_squares]]));
}

refresh().catch(error => status(error.message, true));
