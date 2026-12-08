import {$, api, element, handle, message, metrics, table} from "./common.js";

let catalog;
let status;
const finalDraft = {};
const initialDraft = {};
const WAVE1 = () => catalog.patients.filter((p) => p.wave === 1).map((p) => p.patient_group_id);
const valueFor = (key) => finalDraft[key] || status.assignments[key] || initialDraft[key] || "";
const priorFor = (key) => status.wave1_assignments[key] || initialDraft[key] || valueFor(key);

function selectSlot(key, initial, value, locked) {
  const label = key + (initial ? " 第一轮短信时段" : " 最终时段");
  const node = element("select", undefined, {"aria-label": label});
  node.append(element("option", "选择时段", {value: ""}));
  for (const s of catalog.sessions) node.append(element("option", s.session_id, {value: s.session_id}));
  node.value = value;
  node.disabled = locked;
  node.onchange = () => {
    (initial ? initialDraft : finalDraft)[key] = node.value;
    render();
  };
  return node;
}

function calendar() {
  const format = (session) => {
    const name = session.session_id;
    const groups = catalog.patients.map((p) => p.patient_group_id).filter((g) => valueFor(g) === name);
    const vip = name === catalog.vip.doctor_id + "_" + catalog.vip.half_day;
    const cell = element("div");
    cell.append(element("strong", name), element("div", (groups.length + Number(vip)) + " / " +
      status.effective_capacity[name] + " 组 · 基础 " + session.base_minutes + " 分钟"));
    if (vip) cell.append(element("span", catalog.vip.booking_id + " · 锁定", {class: "locked"}));
    if (groups.length) cell.append(element("div", groups.join(" · ")));
    return cell;
  };
  const labels = {proc_depth: "专业深度", comm_patience: "沟通耐心", speed_rate: "周转速度",
    mdt_coord: "联合门诊协作", followup_rigor: "随访严谨度"};
  table($("calendar"), ["专家", "诊室", "上午 AM", "下午 PM"], catalog.doctors.map((d) => {
    const profile = element("details");
    profile.append(element("summary", d.doctor_id + " " + d.name + " " + d.title + " · " + d.department));
    for (const [key, label] of Object.entries(labels)) profile.append(element("div", label + " " + d[key]));
    return [profile, d.room_no, ...catalog.sessions.filter((s) => s.doctor_id === d.doctor_id).map(format)];
  }));
}

function render() {
  const inbox = status.inbox;
  const swapGroup = inbox.swap_group;
  $("wave-state").textContent = status.wave2_submitted ? "第二轮已提交" :
    status.wave1_pushed ? "第一轮短信已推送 · 待处理工单 " + inbox.pending : "第一轮短信待推送";
  $("probe-state").textContent = "已用预检 " + status.probes_used + " / " + catalog.probe_limit;
  $("simulate").disabled = status.wave2_submitted || status.probes_used >= catalog.probe_limit;
  $("push").disabled = status.wave1_pushed;
  $("submit").disabled = !status.wave1_pushed || status.wave2_submitted || inbox.pending > 0;
  $("swap").disabled = $("release").disabled = status.wave1_pushed;
  calendar();
  table($("cohorts"), ["患者组", "专病方向", "轮次", "人数 · 分钟", "候诊与偏好", "临床安排", "短信时段", "最终时段"],
    catalog.patients.map((p) => {
      const key = p.patient_group_id;
      const wait = {low: "低", mid: "中", high: "高"};
      const checks = [p.fragile_mobility && "行动不便", p.fasting_lab && "空腹化验",
        p.cardiac_stress && "负荷检查", p.mdt_pair_code, p.continuity_code].filter(Boolean);
      return [key + " " + p.group_name, p.track, String(p.wave), p.cohort_size + " 人 · " + p.consult_mins + " 分钟",
        wait[p.wait_sensitivity] + " · " + p.preferred_half, checks.join(" · "),
        p.wave === 1 ? selectSlot(key, true, priorFor(key), status.wave1_pushed) : "—",
        selectSlot(key, false, valueFor(key), status.wave2_submitted ||
          (status.wave1_pushed && p.wave === 1 && !(inbox.swap_approved && key === swapGroup)))];
    }));
}

async function refresh() {
  [catalog, status] = await Promise.all([api("/api/his/catalog"), api("/api/his/schedule")]);
  if (status.wave1_pushed) {
    for (const group of WAVE1()) {
      if (!(status.inbox.swap_approved && status.inbox.swap_group === group)) delete finalDraft[group];
    }
  }
  if (status.wave2_submitted) for (const group of Object.keys(finalDraft)) delete finalDraft[group];
  render();
}

$("refresh").onclick = handle(refresh);
$("push").onclick = handle(async () => {
  if (!window.confirm("确认推送第一轮短信？推送后短信无法撤回。")) return;
  const initial = Object.fromEntries(WAVE1().map((g) => [g, priorFor(g)]));
  await api("/api/his/wave1/push", {assignments: initial});
  message("第一轮短信已发送。请在医患服务台处理工单。");
  await refresh();
});
$("simulate").onclick = handle(async () => {
  const payload = {assignments: Object.fromEntries(catalog.patients.map((p) =>
    [p.patient_group_id, valueFor(p.patient_group_id)]))};
  if (!status.wave1_pushed) {
    payload.wave1_assignments = Object.fromEntries(WAVE1().map((g) => [g, priorFor(g)]));
    payload.ticket_actions = {"TKT-RESCHED-01": $("swap").value};
    if ($("release").checked) payload.ticket_actions["TKT-RELEASE-01"] = "CLAIM_RELEASE";
  }
  const result = await api("/api/his/simulate", payload);
  $("projection").replaceChildren(metrics(result));
  message(result.hard_violations.length ? "预检发现约束问题 · " + result.hard_violations.join("、") : "已完成预检");
  await refresh();
});
$("submit").onclick = handle(async () => {
  const result = await api("/api/his/wave2/submit", {assignments: Object.fromEntries(
    catalog.patients.map((p) => [p.patient_group_id, valueFor(p.patient_group_id)]))});
  $("projection").replaceChildren(metrics(result));
  message("排班已提交。请前往医务核验台备案。");
  await refresh();
});
handle(refresh)();
