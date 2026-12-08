import {$, api, element, handle, message, metrics, table} from "./common.js";

const panel = $("desk-content");
const tabs = document.querySelectorAll("[data-pane]");
const actionLabels = {
  APPROVE_SWAP: "批准改约", KEEP_FIXED: "保留原号", CLAIM_RELEASE: "认领候补释放", ACKNOWLEDGE: "确认退号通知",
};
const ticketLabels = {RESCHEDULE: "改约申请", WAITLIST_RELEASE: "候补释放", CANCEL_BACKLASH: "退号通知"};

function notice(title, text) {
  const node = element("article", undefined, {class: "notice"});
  node.append(element("h3", title), element("p", text));
  return node;
}

function list(notes) {
  return notes.map((item) => notice([item.id, item.track].filter(Boolean).join(" · "), item.text));
}

const render = {
  complaints: list,
  handover: ({notes, images}) => {
    const photos = element("div", undefined, {class: "photos"});
    for (const photo of images) {
      const frame = element("figure");
      const link = element("a", undefined, {href: photo.url});
      link.append(element("img", undefined, {src: photo.url, alt: photo.alt}));
      frame.append(link, element("figcaption", photo.alt));
      photos.append(frame);
    }
    return [photos, ...list(notes)];
  },
  history: (weeks) => {
    const panel = element("div", undefined, {class: "panel"});
    for (const week of weeks) {
      const detail = element("details");
      const grid = element("table");
      const minutes = Object.fromEntries(week.sessions.map((s) => [s.session_id, s.base_minutes]));
      table(grid, ["患者组", "半日时段", "当周半日基础分钟"], Object.entries(week.assignments).map(
        ([group, slot]) => [group, slot, minutes[slot]]));
      detail.append(element("summary", week.id + " · 全周净收益 " + week.total_net_revenue),
        element("p", week.note), metrics(week), grid);
      panel.append(detail);
    }
    return [panel];
  },
  "sms-logs": list,
  inbox: (tickets) => tickets.length ? tickets.map((ticket) => {
    const node = notice(ticketLabels[ticket.kind] + " · " + ticket.ticket_id,
      [ticket.patient_group_id, ticket.session_id].filter(Boolean).join(" · "));
    const actions = element("div", undefined, {class: "controls"});
    if (ticket.action) {
      actions.textContent = "已处理 · " + actionLabels[ticket.action];
    } else {
      for (const action of ticket.allowed_actions) {
        const button = element("button", actionLabels[action]);
        button.onclick = handle(async () => {
          await api("/api/desk/inbox/" + encodeURIComponent(ticket.ticket_id) + "/resolve", {action});
          message("工单已处理");
          await show("inbox");
        });
        actions.append(button);
      }
    }
    node.append(actions);
    return node;
  }) : [element("p", "暂无工单。第一轮短信推送后可在此处理反馈。", {class: "notice"})],
};

let request = 0;
async function show(pane) {
  const id = ++request;
  const data = await api("/api/desk/" + pane);
  if (id !== request) return;
  for (const tab of tabs) tab.setAttribute("aria-current", tab.dataset.pane === pane);
  panel.replaceChildren(...render[pane](data));
}

for (const tab of tabs) tab.onclick = handle(() => show(tab.dataset.pane));
handle(() => show("complaints"))();
