"use strict";

const bidForm = byId("bid");
const bidButton = byId("submit-bid");
const windowHours = {W1: "00–06 时", W2: "06–12 时", W3: "12–18 时", W4: "18–24 时"};
const sessionLabel = {OPEN: "可报价", LOCKED: "待开放", CLEARED: "已出清"};
let selected;
let selectionVersion = 0;

async function loadExchange(preferred) {
  const version = ++selectionVersion;
  bidButton.disabled = true;
  const sessions = await api("/api/exchange/sessions");
  if (version !== selectionVersion) return;
  const current = sessions.find((row) => row.window === preferred)
    || sessions.find((row) => row.status === "OPEN") || sessions.at(-1);
  selected = current.window;
  byId("sessions").replaceChildren(...sessions.map((row) => {
    const control = element("button", `${row.window} · ${windowHours[row.window]} · ${sessionLabel[row.status]}`);
    control.className = "secondary";
    control.setAttribute("aria-pressed", String(row.window === selected));
    control.addEventListener("click", handle(() => loadExchange(row.window)));
    return control;
  }));
  table(byId("tape"), null, ["时段", "常规 MWh", "常规 ¥/MWh", "绿电 MWh", "绿电 ¥/MWh", "成交额 ¥", "市场提示"],
    sessions.filter((row) => row.clearing).map(({window, clearing: row}) => [
      window === "W4" ? `W4 · ${w4Settlement}` : window,
      number(row.cleared_grid_mwh), number(row.grid_clearing_price), number(row.cleared_green_mwh),
      number(row.green_clearing_price), number(row.trade_cost_cny, 2), row.advisory,
    ]));
  const book = await api(`/api/exchange/sessions/${current.window}/orderbook`);
  if (version !== selectionVersion) return;
  byId("book-title").textContent = current.window === "W4"
    ? `W4 卖方盘口 · ${w4Settlement}` : `${current.window} 卖方盘口`;
  for (const [id, caption, asks] of [["grid-book", "常规电", book.grid], ["green-book", "绿电 PPA", book.green]]) {
    table(byId(id), caption, ["档位", "可售量 MWh", "卖价 ¥/MWh"], asks.map((row, index) =>
      [index + 1, number(row.mwh), number(row.ask_cny)]));
  }
  bidButton.disabled = current.status !== "OPEN";
}

bidForm.addEventListener("submit", handle(async () => {
  const windowName = selected;
  const form = new FormData(bidForm);
  const fields = ["grid_mwh", "grid_limit_cny", "green_mwh", "green_limit_cny"];
  bidButton.disabled = true;
  try {
    const result = await api(`/api/exchange/sessions/${windowName}/bid`, "POST",
      Object.fromEntries(fields.map((key) => [key, Number(form.get(key))])));
    bidForm.reset();
    await loadExchange();
    notice(`${result.window} 已出清，成交额 ¥${number(result.trade_cost_cny, 2)}。`);
  } catch (error) {
    await loadExchange(windowName);
    throw error;
  }
}));
byId("refresh").addEventListener("click", handle(() => loadExchange(selected)));
handle(() => loadExchange())();
handle(async () => showClearingHistory(await api("/api/exchange/history")))();
