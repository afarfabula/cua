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

const w4Settlement = "按成交档位分别结算，显示加权均价";

function showClearingHistory(history) {
  const days = Map.groupBy(history, (record) => record.day);
  byId("clearing-history").replaceChildren(...Array.from(days, ([day, records]) => {
    const details = element("details");
    const panel = element("div");
    details.append(element("summary", day), panel);
    const quote = (quantity, price) => `${number(quantity)} @ ${number(price, 2)}`;
    const opening = (tiers) => tiers.map((tier) => quote(tier.mwh, tier.ask_cny)).join(" / ");
    table(panel, `电量 MWh @ 价格 ¥/MWh · W4 ${w4Settlement}`,
      ["时段", "常规开盘盘口", "绿电开盘盘口", "常规申报", "绿电申报", "常规成交", "绿电成交", "成交额 ¥"],
      records.map(({window, opening_orderbook: book, bid, clearing: fill}) => [
        window, opening(book.grid), opening(book.green), quote(bid.grid_mwh, bid.grid_limit_cny),
        quote(bid.green_mwh, bid.green_limit_cny), quote(fill.cleared_grid_mwh, fill.grid_clearing_price),
        quote(fill.cleared_green_mwh, fill.green_clearing_price), number(fill.trade_cost_cny, 2),
      ]));
    return details;
  }));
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
