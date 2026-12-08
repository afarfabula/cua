"use strict";

const role = document.body.dataset.role;
const content = document.querySelector("#content");
const message = document.querySelector("#message");
const login = document.querySelector("#login");
const people = ["S1", "S2", "S3"];
const names = { S1: "陈驰", S2: "林书瑶", S3: "周明远" };
const labels = {
  OPEN_R1: "一轮可选", OPEN_R2: "二轮可选", WAITLIST_R2: "待二轮释放", CLOSED_QUOTA: "限额关闭",
  CANCELLED: "已停开", LOCKED_REQUIRED: "教务锁定", LOCKED_R1: "一轮锁定", ENROLLED_R2: "二轮补选",
};
const links = [[8081, "forum", "评课社区"], [8082, "portal", "选课大厅"], [8083, "audit", "学分自审"]];
const href = (port) => `${location.protocol}//${location.hostname}:${port}/`;
document.querySelector("nav").innerHTML = links.map(([port, key, label]) =>
  `<a href="${href(port)}"${key === role ? ' aria-current="page"' : ""}>${label}</a>`).join("");
document.querySelector("#subtitle").textContent = {
  forum: "查阅学生留言、先修经验、通行附图和历届记录。",
  portal: "为三位同学预选，查看抽签停开结果，再补齐空位。",
  audit: "核对学分、个性约束与到课情况，保存最终归档文件。",
}[role];

function escapeHTML(value) {
  return String(value).replace(/[&<>"']/g, (char) => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
  })[char]);
}
const h = escapeHTML;
const sid = (value) => `<code>${h(value)}</code>`;
function show(text, error = false) {
  message.textContent = text;
  message.classList.toggle("error", error);
}

async function request(path, data) {
  const options = data === undefined ? {} : {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(data),
  };
  const response = await fetch(path, options);
  const result = await response.json();
  if (!response.ok) {
    const error = new Error(typeof result.detail === "string" ? result.detail : "请检查提交内容");
    error.status = response.status;
    throw error;
  }
  return result;
}

function table(columns, rows, caption = "") {
  return `<div class="table-wrap"><table>${caption ? `<caption>${h(caption)}</caption>` : ""}
    <thead><tr>${columns.map((c) => `<th scope="col">${h(c)}</th>`).join("")}</tr></thead>
    <tbody>${rows.map((r) => `<tr>${r.map((cell) => `<td>${cell}</td>`).join("")}</tr>`).join("")}</tbody>
    </table></div>`;
}

function run(button, work) {
  button.disabled = true;
  work().catch((error) => show(error.message, true)).finally(() => { button.disabled = false; });
}

function evidenceForum(data) {
  const profileCards = people.map((u) => `<article><h3>${u} · ${h(data.profiles[u].name)}</h3>
    <p>${h(data.profiles[u].track)} · 已修 ${h(data.profiles[u].prior.join("、"))}</p>
    ${[...data.inbox[u]].reverse().map((post) => `<p><strong>${h(post.date)} · ${h(post.author)}</strong><br>${h(post.message)}</p>`).join("")}</article>`);
  const history = data.history.map((row) => `<details><summary>${h(row.id)} · 总净分 ${h(row.total_net)}</summary>
    ${table(["学生", "历史志愿", "赶课折损", "净分"], people.map((u) =>
      [h(u), row.choices[u].map(sid).join("、"), h(row.transit[u]), h(row.net[u])]))}</details>`);
  const logs = data.lottery_logs.map((row) => `<details><summary>${h(row.id)} · ${h(row.branch)} · 热度 ${h(row.total_heat)} · 重叠 ${h(row.hot_overlap)}</summary>
    <p>落选 ${row.dropped.map(([u, id]) => `${h(u)} ${sid(id)}`).join("、") || "无"}<br>
    停开 ${row.cancelled.map(sid).join("、") || "无"}<br>
    二轮候补 ${row.release_sections.map(sid).join("、")} · ${h(labels[row.release_status])}</p>
    ${table(["学生", "一轮志愿"], people.map((u) => [h(u), row.choices[u].map(sid).join("、")]))}
    </details>`);
  const captions = ["校园教学楼分布与步行图", "中轴天桥现场照片", "东区连廊现场照片"];
  content.innerHTML = `<section><h2>学生留言箱</h2><div class="columns">${profileCards.join("")}</div></section>
    <section><h2>课堂与考试实况</h2>${table(["班次", "课程", "语言", "考试"],
      data.reviews.map((row) => [sid(row.section_id), h(row.title), h(row.language), h(row.exam)]))}
    <h3 class="actions">学长先修帖</h3>${table(["班次", "课程", "适用学生", "先修经验"],
      data.prerequisite_posts.map((row) => [sid(row.section_id), h(row.title), h(row.student), h(row.message)]))}</section>
    <section><h2>校园通行附件</h2><div class="gallery">${data.maps.map((path, i) =>
      `<figure><a href="${h(path)}" target="_blank" rel="noopener"><img src="${h(path)}" alt="${captions[i]}"></a>
        <figcaption>${captions[i]}</figcaption></figure>`).join("")}</div></section>
    <section><h2>往届课表 · 选课经验</h2>${data.method_notes.map((note) => `<p>${h(note)}</p>`).join("")}
      ${history.join("")}</section>
    <section><h2>往届抽签与停开</h2>${logs.join("")}</section>`;
}

let stage;
let catalog;
let draft;
let active = "S1";
let filter = "";
let category = "";
let report = "";

function tablePortal() {
  const query = filter.trim().toLowerCase();
  const rows = catalog.filter((c) => c.eligible_students.includes(active) &&
    (!category || c.category === category) &&
    (!query || [c.section_id, c.title, c.building, c.time_slot, c.pool_tag].some((s) => s.toLowerCase().includes(query))));
  const locked = new Set(stage.rows.filter((r) => r.student_id === active && r.status === "LOCKED_R1").map((r) => r.section_id));
  const added = new Set(stage.rows.filter((r) => r.student_id === active && r.status === "ENROLLED_R2").map((r) => r.section_id));
  const losses = new Set((stage.outcome?.dropped || []).filter(([u]) => u === active).map(([, id]) => id));
  document.querySelector("#course-table").innerHTML = table(
    ["选课", "班次 / 课程", "类别", "节次 / 地点", "学分", "口碑 / 深度 / 项目", "负担 / 人数", "教学 / 考试", "热度 / 余量", "状态"],
    rows.map((c) => {
      const required = c.section_id === "COURSE-REQ-01";
      const retained = locked.has(c.section_id);
      const checked = required || draft[active].has(c.section_id);
      const disabled = stage.stage === 2 || retained || required || losses.has(c.section_id) ||
        !["OPEN_R1", "OPEN_R2"].includes(c.open_status) || c.enrolled_count >= c.capacity;
      const status = losses.has(c.section_id) ? "抽签落选" :
        retained ? labels.LOCKED_R1 : added.has(c.section_id) ? labels.ENROLLED_R2 : labels[c.open_status];
      return [
        `<input type="checkbox" aria-label="选择 ${h(c.title)}" data-section="${h(c.section_id)}" ${checked ? "checked" : ""} ${disabled ? "disabled" : ""}>`,
        `${sid(c.section_id)}<br>${h(c.title)}`, h(c.category), `${h(c.time_slot)}<br>${h(c.building)}`, h(c.credits),
        `${h(c.reputation)} / ${h(c.depth)} / ${h(c.project_weight)}`, `${h(c.workload)} / ${h(c.class_size)}`,
        `${h(c.style)} · ${h(c.language_listed)}<br>${h(c.exam_listed)}`,
        `${h(c.heat)} · ${h(c.pool_tag)}<br>${h(c.capacity - c.enrolled_count)}`,
        `<span class="status">${h(status)}</span>`,
      ];
    }));
  document.querySelectorAll("[data-section]").forEach((box) => box.addEventListener("change", () => {
    const id = box.dataset.section;
    if (box.checked && draft[active].size === 5) {
      box.checked = false;
      show("此同学已填满五个自选位，请先取消一个未锁定志愿。", true);
      return;
    }
    if (box.checked) draft[active].add(id);
    else draft[active].delete(id);
    updateCounts();
  }));
}

function updateCounts() {
  document.querySelector("#counts").textContent = people.map((u) => `${names[u]} ${draft[u].size}/5`).join(" · ");
  const commit = document.querySelector("#commit");
  commit.disabled = stage.stage === 2 || people.some((u) => draft[u].size !== 5);
}

async function portal() {
  [stage, catalog] = await Promise.all([request("/api/state"), request("/api/catalog")]);
  draft = Object.fromEntries(people.map((u) => [u, new Set(stage.rows.filter(
    (row) => row.student_id === u && row.status !== "LOCKED_REQUIRED").map((row) => row.section_id))]));
  const outcome = stage.outcome;
  const choices = () => Object.fromEntries(people.map((u) => [u, [...draft[u]]]));
  content.innerHTML = `<section><h2>${["一轮预选", "二轮补退选", "两轮已提交"][stage.stage]}</h2>
    <p>每人五个自选位，教务统一锁定班另计。已锁定的班次会保留在课表内。</p>
    ${outcome ? `<p><strong>${h(outcome.branch)}</strong> · 热度 ${h(outcome.total_heat)} · 重叠 ${h(outcome.hot_overlap)}<br>
      落选 ${outcome.dropped.map(([u, id]) => `${h(names[u])} ${sid(id)}`).join("、") || "无"} ·
      停开 ${outcome.cancelled.map(sid).join("、") || "无"} · 二轮候补 ${h(labels[outcome.release_status])}</p>` : ""}
    <div class="tools"><button id="commit" type="button">提交${stage.stage === 0 ? "一轮并抽签" : "二轮"}</button>
      <button id="probe" class="secondary" type="button" ${stage.probes === 4 ? "disabled" : ""}>模拟净分 · 余 ${4 - stage.probes} 次</button>
      ${stage.stage === 2 ? `<a href="${href(8083)}">进入学分自审</a>` : ""}</div>
    <p id="counts" class="numbers"></p><p id="simulation" class="numbers">${h(report)}</p></section>
    <section><h2>选课目录</h2><div class="tools"><label>学生<select id="student">${people.map((u) =>
      `<option value="${u}" ${u === active ? "selected" : ""}>${u} · ${names[u]}</option>`).join("")}</select></label>
      <label>类别<select id="category">${["", "REQ", "GEN", "LAB"].map((cat) =>
        `<option value="${cat}" ${cat === category ? "selected" : ""}>${cat || "全部"}</option>`).join("")}</select></label>
      <label>搜索<input id="filter" type="search" value="${h(filter)}" placeholder="课程、班号、地点或节次"></label>
    </div><div class="actions" id="course-table"></div></section>`;
  document.querySelector("#student").addEventListener("change", (event) => { active = event.target.value; tablePortal(); });
  document.querySelector("#category").addEventListener("change", (event) => { category = event.target.value; tablePortal(); });
  document.querySelector("#filter").addEventListener("input", (event) => { filter = event.target.value; tablePortal(); });
  const commit = document.querySelector("#commit");
  commit.addEventListener("click", () => {
    if (!window.confirm(stage.stage === 0 ? "现在提交一轮并执行抽签？" : "现在锁定二轮课表？")) return;
    run(commit, async () => {
      await request(`/api/round/${stage.stage + 1}`, { choices: choices() });
      report = "";
      await portal();
      show("课表已提交。");
    });
  });
  const probe = document.querySelector("#probe");
  probe.addEventListener("click", () => {
    probe.disabled = true;
    request("/api/simulate", { choices: choices() }).then((r) => {
      stage.probes = r.probes_used;
      report = `S1 ${r.s1_net} · S2 ${r.s2_net} · S3 ${r.s3_net} · 总净分 ${r.total_net} · 赶课及抽签折损 ${r.transit_penalty}`;
      document.querySelector("#simulation").textContent = report;
      probe.textContent = `模拟净分 · 余 ${r.probes_remaining} 次`;
    }).catch((error) => show(error.message, true)).finally(() => { probe.disabled = stage.probes >= 4; });
  });
  updateCounts();
  tablePortal();
}

async function audit() {
  const { document: doc, rows, verification_count: count } = await request("/api/audit");
  const m = doc.metrics;
  const creditRows = people.map((u) => {
    const p = m.students[u];
    return [h(names[u]), ...["REQ", "GEN", "LAB", "total"].map((key) => h(p.credits[key])),
      ...["time_conflicts", "training_conflicts", "english_closed_book", "missing_prerequisites",
        "transit_penalty", "net"].map((key) => h(p[key]))];
  });
  content.innerHTML = `<section><h2>学分与课表核验</h2><p>已提交轮次 ${h(doc.round_committed)} · 历次核验 ${h(count)}
    · 总净分 ${h(m.total_net)} · 赶课及抽签折损 ${h(m.transit_with_disruption)} · 南北赶课超时 ${h(m.cross_campus_rush_violations)}
    · 室友实验同班 ${m.roommate_lab_match ? "是" : "否"}</p>
    ${table(["学生", "必修", "通识", "实验", "总学分", "撞课", "训练", "英文闭卷", "先修", "赶课折损", "净分"], creditRows)}
    <div class="tools actions"><button id="verify" ${doc.round_committed !== 2 ? "disabled" : ""}>核验当前课表</button>
    ${["csv", "json"].map((type) => `<button class="secondary" data-export="${type}" ${!doc.round_committed ? "disabled" : ""}>导出 ${type.toUpperCase()}</button>`).join("")}</div>
    <p id="downloads"></p></section>
    <section><h2>当前课表</h2>${table(["学生", "班次", "课程", "类别", "学分", "节次", "地点", "状态"],
      rows.map((r) => [h(names[r.student_id]), sid(r.section_id), h(r.title), h(r.category),
        h(r.credits), h(r.time_slot), h(r.building), h(labels[r.status])]))}</section>`;
  const verify = document.querySelector("#verify");
  verify.addEventListener("click", () => run(verify, async () => {
    await request("/api/verify", {});
    await audit();
    show("已记录当前课表的学分核验。");
  }));
  document.querySelectorAll("[data-export]").forEach((button) => button.addEventListener("click", () =>
    run(button, async () => {
      const kind = button.dataset.export;
      const result = await request(`/api/export/${kind}`, {});
      show(`已保存到 /workspace/output/${result.filename}`);
      const downloads = document.querySelector("#downloads");
      if (!downloads.querySelector(`[data-download="${kind}"]`)) {
        downloads.insertAdjacentHTML("beforeend", `<a data-download="${kind}" href="/api/export/${kind}">下载 ${h(result.filename)}</a> &nbsp;`);
      }
    })));
}

async function open() {
  try {
    if (role === "forum") evidenceForum(await request("/api/forum"));
    else if (role === "portal") await portal();
    else await audit();
    login.hidden = true;
  } catch (error) {
    if (error.status === 401) login.hidden = false;
    else show(error.message, true);
  }
}
login.querySelector("form").addEventListener("submit", (event) => {
  event.preventDefault();
  run(login.querySelector("button"), async () => {
    await request("/api/login", Object.fromEntries(new FormData(event.target)));
    event.target.reset();
    show("");
    await open();
  });
});
open();
