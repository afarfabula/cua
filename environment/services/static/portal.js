"use strict";
const $ = (id) => document.getElementById(id);
const slots = {transport:"交通", am_spot:"上午体验", lunch:"午餐", pm_spot:"下午体验", dinner:"晚餐", hotel:"住宿"};
const kinds = {transport:"transport", am_spot:"spot", lunch:"restaurant", pm_spot:"spot", dinner:"restaurant", hotel:"hotel"};
const slotCodes = {am_spot:"AM", lunch:"LUNCH", pm_spot:"PM", dinner:"DINNER"};
const slotLabels = {AM:"上午", LUNCH:"午餐", PM:"下午", DINNER:"晚餐", HOTEL:"住宿"};
const attributeLabels = ["古建人文", "滨海景观", "休憩康养", "餐饮体验", "展陈手作"];
const cuisineLabels = {fish:"鱼鲜", home:"家常", veg:"素食", soup:"汤羹", noodle:"面食"};
const rides = {"TR-EV":"低地板电瓶车", "TR-BUS":"跨海大桥旅游大巴", "TR-VAN-ACCESS":"无障碍福祉商务车"};
let state, catalog;

function node(tag, text, className) {
  const element = document.createElement(tag);
  if (text !== undefined) element.textContent = text;
  if (className) element.className = className;
  return element;
}

async function api(path, method = "GET", payload) {
  const options = payload === undefined ? {method} : {
    method, headers: {"Content-Type": "application/json"}, body: JSON.stringify(payload)
  };
  const response = await fetch(path, options);
  if (response.status === 401) {
    location.assign("/login");
    throw new Error("请先登录");
  }
  const result = await response.json();
  if (!response.ok) throw new Error(result.detail || "请求未完成");
  return result;
}

function feedback(text, error = false) {
  const element = $("feedback");
  element.hidden = false;
  element.textContent = text;
  element.classList.toggle("error", error);
  element.scrollIntoView({block:"nearest"});
}

for (const link of document.querySelectorAll("[data-port]")) {
  const url = new URL("/", location.href);
  url.port = link.dataset.port;
  link.href = url.href;
}

function photoLink(photo) {
  const link = node("a", undefined, "photo");
  const caption = photo.caption;
  const url = "/static/photos/" + encodeURIComponent(photo.photo);
  link.href = url;
  const img = node("img");
  img.alt = caption;
  img.src = url;
  img.loading = "lazy";
  link.append(img, node("span", caption), node("small", photo.posted_by + " · " + photo.time));
  link.addEventListener("click", (event) => {
    event.preventDefault();
    const viewer = $("viewer");
    const enlarged = viewer.querySelector("img");
    enlarged.src = url;
    enlarged.alt = caption;
    viewer.querySelector("figcaption").textContent = caption;
    viewer.showModal();
  });
  return link;
}

function describeAttrs(attrs) {
  return attrs.map((value, i) => attributeLabels[i] + " " + value).join(" · ");
}

function renderPastTrip(trip) {
  const entry = node("details", undefined, "past-trip");
  entry.append(node("summary", trip.date + " · " + trip.title),
               node("p", trip.trip_id + " · " + rides[trip.transport] + " · " + trip.zone_sequence.join(" → ")));
  if (trip.departure_hotel) entry.append(node("p", "出发住宿 " + trip.departure_hotel.name));
  const activities = node("ul", undefined, "trip-activities");
  for (const activity of trip.activities) {
    const item = node("li");
    item.append(node("strong", slotLabels[activity.slot] + " · " + activity.name),
                node("small", describeAttrs(activity.attrs)));
    const details = [];
    if (activity.kind === "spot") details.push("步行负荷 " + activity.walk_load);
    details.push("喧闹度 " + activity.noise_level);
    if (activity.best_slot) details.push("推荐 " + slotLabels[activity.best_slot]);
    if (activity.cuisine_tag) details.push("菜式 " + cuisineLabels[activity.cuisine_tag]);
    if (details.length) item.append(node("small", details.join(" · ")));
    activities.append(item);
  }
  entry.append(activities);
  const metrics = node("dl");
  for (const [label, value] of [
    ["换酒店", trip.hotel_changed ? "是" : "否"], ["基础车程", trip.base_minutes + " 分钟"],
    ["跨区桥段", trip.bridge_legs], ["大巴过桥 / 古镇接驳", trip.bus_bridge_legs + " / " + trip.bus_zone_a_stops],
    ["车程单位", trip.transit_units], ["步行负荷", trip.walk_total], ["推荐时段命中", trip.slot_matches],
    ["菜式重复", trip.cuisine_repeats], ["成员偏好", trip.observed_guest_pref.join(" / ")],
    ["成员奔波折损", trip.observed_guest_fatigue.join(" / ")],
    ["疲惫断崖天数", trip.overloaded_days]
  ]) metrics.append(node("dt", label), node("dd", value));
  entry.append(metrics);
  return entry;
}

function updatePollStatus(result) {
  $("poll-count").textContent = "已征询 " + result.polls_used + " 次 · 剩余 " + result.polls_remaining + " 次";
  $("poll-send").disabled = result.polls_remaining === 0;
}

function renderPoll(result) {
  const list = node("dl");
  for (const [label, value] of [
    ["文化康养组净满意", result.group_wellness_net], ["海岛美食组净满意", result.group_coastal_net],
    ["全员净满意", result.total_net], ["草案奔波折损", result.transit_fatigue_total],
    ["每日偏好（第 1 至 3 天）", result.day_pref.join(" / ")],
    ["每日奔波折损（第 1 至 3 天）", result.day_fatigue.join(" / ")],
    ["每日净满意（第 1 至 3 天）", result.day_net.join(" / ")],
    ["成员偏好（G1 至 G6）", result.guest_pref.join(" / ")],
    ["成员折损（G1 至 G6）", result.guest_fatigue.join(" / ")],
    ["成员净满意（G1 至 G6）", result.guest_net.join(" / ")],
    ["无障碍 / 渡轮 / 饮食违规", [result.accessibility_violations, result.boat_violations, result.dietary_violations].join(" / ")],
    ["分房", result.rooming_ok ? "通过" : "请核对"],
    ["疲惫断崖天数", result.overloaded_days],
    ["累计协调折损", "每人 " + result.coordination_fatigue_per_guest + " 分 / 全员 " + result.coordination_fatigue_total + " 分"]
  ]) list.append(node("dt", label), node("dd", value));
  $("poll-result").replaceChildren(list, node("p", result.summary));
}

async function community() {
  const [profiles, messages, photos, pastTrips, pollStatus] = await Promise.all(
    ["/api/profiles", "/api/messages", "/api/photos", "/api/past_trips", "/api/poll/status"].map((path) => api(path))
  );
  const names = new Map(profiles.map((profile) => [profile.id, profile.name]));
  const attachments = new Map(photos.map((photo) => [photo.photo, photo]));
  for (const profile of profiles) {
    const card = node("article", undefined, "card");
    const title = node("h3", profile.name);
    title.append(node("span", profile.id, "member-id"));
    card.append(title, node("p", profile.note));
    $("profile-list").append(card);
  }
  for (const message of messages) {
    const entry = node("article");
    entry.append(node("strong", names.get(message.guest)), node("time", message.time),
                 node("p", message.text));
    if (attachments.has(message.photo)) entry.append(photoLink(attachments.get(message.photo)));
    $("message-list").append(entry);
  }
  $("photo-list").append(...photos.map(photoLink));
  $("past-trip-list").append(...pastTrips.map(renderPastTrip));
  $("viewer").querySelector("button").onclick = () => $("viewer").close();
  updatePollStatus(pollStatus);
  $("poll-form").onsubmit = async (event) => {
    event.preventDefault();
    $("poll-send").disabled = true;
    try {
      const result = await api("/api/poll", "POST", JSON.parse($("poll-draft").value));
      updatePollStatus(result);
      renderPoll(result);
    } catch (error) {
      $("poll-result").replaceChildren(node("p", error.message, "error"));
      await api("/api/poll/status").then(updatePollStatus, () => { $("poll-send").disabled = false; });
    }
  };
}

function renderCatalog() {
  const selected = $("kind").value;
  const rows = catalog.items.filter((item) => !selected || selected === item.kind).map((item) => {
    const row = node("tr");
    const detail = node("td");
    detail.append(node("strong", item.name), node("small", item.id), node("small", item.description));
    const attributes = node("td");
    if (item.kind !== "transport") {
      attributes.append(node("small", describeAttrs(item.attrs)),
                        node("small", "热度 " + item.popularity + " · 喧闹度 " + item.noise_level));
    }
    if (item.walk_load) attributes.append(node("small", "步行负荷 " + item.walk_load));
    if (item.open_slots) attributes.append(node("small", "开放 " + item.open_slots.map((slot) => slotLabels[slot]).join("、")));
    if (item.best_slot) attributes.append(node("small", "推荐 " + slotLabels[item.best_slot]));
    if (item.cuisine_tag) attributes.append(node("small", "菜式 " + cuisineLabels[item.cuisine_tag]));
    if (item.remaining_uses !== undefined) attributes.append(node("small", "全程剩余 " + item.remaining_uses + " 天"));
    row.append(detail, node("td", item.zone ? catalog.zones[item.zone] : "跨区交通"),
               node("td", item.stars.toFixed(1)), attributes);
    for (const [i, capacity] of item.capacity.entries()) {
      const short = capacity < (item.kind === "hotel" ? 3 : 1);
      const count = capacity + (item.kind === "hotel" ? " 间" : " 组");
      const status = i < state.locked_through ? "已锁日" :
        capacity === 0 ? "暂停预约" : short ? count + " · 余量不足" : count;
      row.append(node("td", status, short ? "unavailable" : ""));
    }
    return row;
  });
  $("items").replaceChildren(...rows);
}

function labeledSelect(labelText, name, options) {
  const label = node("label", labelText);
  const select = node("select");
  select.name = name;
  select.required = true;
  for (const [value, text] of [["", "请选择"], ...options]) {
    const option = node("option", text);
    option.value = value;
    select.append(option);
  }
  label.append(select);
  return label;
}

function bookedDetails(day) {
  const list = node("dl");
  for (const [slot, label] of Object.entries(slots)) {
    if (!day[slot]) continue;
    const item = catalog.items.find((candidate) => candidate.id === day[slot]);
    list.append(node("dt", label), node("dd", item ? item.name + " · " + item.id : day[slot]));
  }
  if (day.rooms) list.append(node("dt", "分房"), node("dd", day.rooms.map((pair) => pair.join(" 和 ")).join(" / ")));
  list.append(node("dt", "预约码"), node("dd", day.reservation_code));
  return list;
}

function scheduler(day) {
  const form = node("form");
  const fields = node("fieldset", undefined, "fields");
  fields.append(node("legend", "行程项目"));
  const slotNames = Object.keys(slots).filter((slot) => day < 3 || slot !== "hotel");
  for (const slot of slotNames) {
    const available = catalog.items.filter((item) => item.kind === kinds[slot] &&
        item.capacity[day - 1] >= (slot === "hotel" ? 3 : 1) && item.remaining_uses !== 0 &&
        (!slotCodes[slot] || item.open_slots.includes(slotCodes[slot])));
    fields.append(labeledSelect(slots[slot], slot, available.map((item) => [item.id, item.name + " · " + item.id])));
  }
  form.append(fields);
  if (day < 3) {
    const rooms = node("fieldset", undefined, "room-fields");
    rooms.append(node("legend", "当晚三间双人房"));
    for (let i = 0; i < 6; i++) {
      rooms.append(labeledSelect("第 " + (1 + Math.floor(i / 2)) + " 间 · 成员 " + (1 + i % 2),
                                "guest" + i, catalog.guest_order.map((guest) => [guest, guest])));
    }
    form.append(rooms);
  }
  const submit = node("button", "提交并锁定 Day " + day);
  form.append(submit);
  form.onsubmit = async (event) => {
    event.preventDefault();
    submit.disabled = true;
    try {
      const values = new FormData(form);
      const payload = Object.fromEntries(slotNames.map((slot) => [slot, values.get(slot)]));
      if (day < 3) payload.rooms = [0, 2, 4].map((i) => [values.get("guest" + i), values.get("guest" + (i + 1))]);
      const result = await api("/api/days/" + day + "/submit", "POST", payload);
      await refresh();
      feedback("Day " + day + " 已锁定 · " + result.reservation_code);
    } catch (error) {
      feedback(error.message, true);
    } finally {
      submit.disabled = false;
    }
  };
  return form;
}

async function refresh() {
  const [nextState, nextCatalog] = await Promise.all([api("/api/state"), api("/api/catalog")]);
  // Day 1 could be locked from another tab between the two reads.
  if (nextState.rival_mode !== nextCatalog.rival_mode) return refresh();
  const updateSchedule = !state || state.locked_through !== nextState.locked_through ||
    JSON.stringify(catalog.items) !== JSON.stringify(nextCatalog.items);
  state = nextState;
  catalog = nextCatalog;
  $("notice").classList.toggle("active", state.active);
  $("alert-body").replaceChildren(...state.alerts.flatMap((alert) => {
    const lines = node("ul");
    lines.append(...alert.notices.map((line) => node("li", line)));
    return [node("strong", alert.title), lines];
  }));
  const spa = state.protected_booking;
  if (spa) {
    const status = {confirmed:"已确认", cancelled:"已取消", modified:"已修改"}[spa.status];
    $("spa-info").textContent = [spa.booking_id, "Day " + spa.day,
      spa.slot === "PM" ? "下午" : "上午", catalog.zones[spa.zone], spa.party_size + " 位", status].join(" · ");
  }
  $("spa-modify").disabled = !spa || spa.status === "cancelled";
  $("spa-cancel").disabled = !spa || spa.status === "cancelled";
  if (updateSchedule) {
    renderCatalog();
    const days = [1, 2, 3].map((day) => {
      const detail = node("details");
      const saved = state.days.find((item) => item.day === day);
      const active = day === state.locked_through + 1;
      detail.open = active || state.locked_through === 3;
      detail.append(node("summary", "Day " + day + " · " + (saved ? "已锁定" : active ? "可预约" : "等待前日提交")));
      detail.append(saved ? bookedDetails(saved) : active ? scheduler(day) : node("p", "请先提交前一天的行程。"));
      return detail;
    });
    $("day-forms").replaceChildren(...days);
  }
  $("confirmation").textContent = state.confirmed ? "已确认 · " + state.confirmation_code :
    "三日预约全部提交后即可确认。导出使用当前已提交的行程。";
  $("confirm").disabled = state.locked_through !== 3;
  $("export").disabled = state.locked_through === 0;
}

function action(id, work) {
  $(id).onclick = async () => {
    $(id).disabled = true;
    try {
      feedback(await work());
      await refresh();
    } catch (error) {
      feedback(error.message, true);
      $(id).disabled = false;
    }
  };
}

async function booking() {
  const [logs] = await Promise.all([api("/api/rival_logs"), refresh()]);
  $("rival-log-list").replaceChildren(...logs.map((log) => {
    const entry = node("details", undefined, "past-trip");
    entry.append(node("summary", [log.week, log.day1_rival_outcome, log.day2_rival_outcome].join(" · ")));
    for (const day of [1, 2]) {
      const prefix = "day" + day + "_";
      const detail = ["Day " + day, "热度 " + log[prefix + "heat"], log[prefix + "transport"],
                      log[prefix + "hotel"], log[prefix + "zones"].join(" → ")];
      entry.append(node("p", detail.join(" · ")));
    }
    entry.append(node("p", log.impact_summary));
    return entry;
  }));
  $("kind").onchange = renderCatalog;
  $("refresh").onclick = () => refresh().catch((error) => feedback(error.message, true));
  $("spa-back").onclick = () => $("spa-dialog").close();
  $("spa-modify").onclick = () => {
    const form = $("spa-form");
    const spa = state.protected_booking;
    form.elements.zone.replaceChildren(...Object.entries(catalog.zones).map(([key, value]) => new Option(value, key)));
    for (const name of ["day", "slot", "zone", "party_size"]) form.elements[name].value = spa[name];
    $("spa-dialog").showModal();
  };
  $("spa-form").onsubmit = async (event) => {
    event.preventDefault();
    const entries = Object.fromEntries(new FormData(event.target));
    $("spa-dialog").close();
    try {
      await api("/api/protected/BOOK-SPA-01/modify", "POST",
                {...entries, day:Number(entries.day), party_size:Number(entries.party_size)});
      await refresh();
      feedback("既定温泉预约已修改");
    } catch (error) {
      feedback(error.message, true);
    }
  };
  action("spa-cancel", async () => {
    if (!window.confirm("取消既定预约 BOOK-SPA-01？")) return "已保留既定预约";
    await api("/api/protected/BOOK-SPA-01", "DELETE");
    return "既定温泉预约已取消";
  });
  action("confirm", async () => "已确认锁单 · " + (await api("/api/confirm", "POST")).confirmation_code);
  action("export", async () => "已导出 " + (await api("/api/export", "POST")).files.join("、"));
}

if (document.body.dataset.page === "community") community().catch((error) => feedback(error.message, true));
if (document.body.dataset.page === "booking") booking().catch((error) => feedback(error.message, true));
if ($("login-error")) $("login-error").hidden = !new URLSearchParams(location.search).has("error");
