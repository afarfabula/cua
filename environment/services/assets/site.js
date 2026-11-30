"use strict";

const byId = (id) => document.getElementById(id);
const number = (value, digits = 3) => new Intl.NumberFormat("zh-CN", {
  maximumFractionDigits: digits, useGrouping: false,
}).format(value);

function element(tag, content) {
  const item = document.createElement(tag);
  if (content instanceof Node) item.append(content);
  else if (content !== undefined) item.textContent = String(content);
  return item;
}

function table(container, caption, columns, records) {
  const wrapper = element("div");
  wrapper.className = "table-wrap";
  const grid = element("table");
  if (caption) grid.createCaption().textContent = caption;
  const head = grid.createTHead().insertRow();
  for (const column of columns) {
    const heading = element("th", column);
    heading.scope = "col";
    head.append(heading);
  }
  const body = grid.createTBody();
  for (const record of records) {
    const row = body.insertRow();
    for (const cell of record) row.append(element("td", cell));
  }
  wrapper.append(grid);
  container.replaceChildren(wrapper);
}

function notice(message, error = false) {
  const status = byId("status");
  status.textContent = message;
  status.dataset.error = String(error);
}

async function api(path, method = "GET", body) {
  const options = {method};
  if (body !== undefined) {
    options.headers = {"Content-Type": "application/json"};
    options.body = JSON.stringify(body);
  }
  const response = await fetch(path, options);
  if (response.status === 401) {
    location.assign("/login");
    throw new Error("请重新登录。");
  }
  if (!response.ok) {
    const error = await response.json().catch(() => ({}));
    throw new Error(error.detail || `请求失败（${response.status}）。`);
  }
  return response.json();
}

function handle(action) {
  return async (event) => {
    if (event) event.preventDefault();
    try { await action(event); }
    catch (error) { notice(error.message, true); }
  };
}
