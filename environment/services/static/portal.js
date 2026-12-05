"use strict";
const $ = (id) => document.getElementById(id);
const slots = {transport:"交通", am_spot:"上午体验", lunch:"午餐", pm_spot:"下午体验", dinner:"晚餐", hotel:"住宿"};
const kinds = {transport:"transport", am_spot:"spot", lunch:"restaurant", pm_spot:"spot", dinner:"restaurant", hotel:"hotel"};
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
  const caption = photo.item_id + " · " + photo.name;
  link.href = photo.url;
  const img = node("img");
  img.alt = caption;
  img.src = photo.url;
  img.loading = "lazy";
  link.append(img, node("span", caption));
  link.addEventListener("click", (event) => {
    event.preventDefault();
    const viewer = $("viewer");
    const enlarged = viewer.querySelector("img");
    enlarged.src = photo.url;
    enlarged.alt = caption;
    viewer.querySelector("figcaption").textContent = caption;
    viewer.showModal();
  });
  return link;
}

async function community() {
  const [profiles, messages, photos] = await Promise.all(
    ["/api/profiles", "/api/messages", "/api/photos"].map((path) => api(path))
  );
  const names = new Map(profiles.map((profile) => [profile.id, profile.name]));
  const attachments = new Map(photos.map((photo) => [photo.message_id, photo]));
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
    if (attachments.has(message.id)) entry.append(photoLink(attachments.get(message.id)));
    $("message-list").append(entry);
  }
  $("photo-list").append(...photos.map(photoLink));
  $("viewer").querySelector("button").onclick = () => $("viewer").close();
}

function renderCatalog() {
  const selected = $("kind").value;
  const rows = catalog.items.filter((item) => !selected || selected === item.kind).map((item) => {
    const row = node("tr");
    const detail = node("td");
    detail.append(node("strong", item.name), node("small", item.id), node("small", item.description));
    row.append(detail, node("td", item.zone ? catalog.zones[item.zone] : "跨区交通"),
               node("td", item.stars.toFixed(1)), node("td", item.preferences.join(" / ")));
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
        item.capacity[day - 1] >= (slot === "hotel" ? 3 : 1));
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
  if (nextState.active !== Boolean(nextCatalog.alerts.length)) return refresh();
  const updateSchedule = !state || state.locked_through !== nextState.locked_through ||
    JSON.stringify(catalog.items) !== JSON.stringify(nextCatalog.items);
  state = nextState;
  catalog = nextCatalog;
  const alert = state.alerts[0];
  const lines = node("ul");
  lines.append(...alert.notices.map((line) => node("li", line)));
  $("notice").classList.toggle("active", state.active);
  $("alert-body").replaceChildren(node("strong", alert.title), lines);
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
  await refresh();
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
