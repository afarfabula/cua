"use strict";

const dispatchForm = byId("dispatch");

function refreshChart() {
  byId("chart").src = `/api/ems/telemetry.png?v=${Date.now()}`;
}

async function loadDispatch() {
  const [forecast, dispatch, buses, status] = await Promise.all([
    api("/api/ems/forecast/hourly"), api("/api/ems/dispatch"), api("/api/ems/buses"), api("/api/ems/status"),
  ]);
  byId("hours").replaceChildren(...forecast.map((row, index) => {
    const tr = element("tr");
    const heading = element("th", `${String(row.hour).padStart(2, "0")}:00`);
    heading.scope = "row";
    tr.append(heading);
    for (const value of [row.gross_load_mw, row.pv_mw, row.net_load_mw]) tr.append(element("td", number(value)));
    dispatch[index].quarter_mw.forEach((power, quarter) => {
      const control = element("input");
      Object.assign(control, {type: "number", min: -8, max: 8, step: "any", value: power, required: true,
        name: `h${row.hour}q${quarter}`, disabled: status.settlement_committed});
      control.setAttribute("aria-label", `${row.hour} 时第 ${quarter + 1} 刻功率`);
      tr.append(element("td", control));
    });
    tr.append(element("td", number(row.bus0_mw)));
    return tr;
  }));
  table(byId("buses"), null, ["母线", "名称", "参考负荷 MW", "保护"], buses.map((row) =>
    [row.bus_id, row.name, number(row.reference_mw), row.locked ? "已锁定" : "常规"]));
  byId("save").disabled = status.settlement_committed;
  const failures = [
    ["soc_ok", "区间荷电状态越界"], ["end_soc_ok", "日末荷电状态不足"],
    ["power_limit_ok", "功率越界"], ["ramp_ok", "相邻刻爬坡越限"], ["bus0_ok", "母线异常"],
  ].filter(([key]) => !status[key]).map(([, label]) => label);
  const state = status.settlement_committed ? "已结算" : status.valid ? "排程符合电池与母线约束" : failures.join("、");
  notice(`${state} · 日末荷电状态 ${number(status.end_soc_pct, 2)}%`, !status.valid);
}

dispatchForm.addEventListener("submit", handle(async () => {
  const form = new FormData(dispatchForm);
  const payload = Array.from({length: 24}, (_, hour) => ({
    hour, bus0_mw: 4, quarter_mw: Array.from({length: 4}, (_, quarter) => Number(form.get(`h${hour}q${quarter}`))),
  }));
  byId("save").disabled = true;
  try {
    await api("/api/ems/dispatch", "PUT", payload);
    await loadDispatch();
  } catch (error) {
    byId("save").disabled = false;
    throw error;
  }
}));
byId("load").addEventListener("click", handle(loadDispatch));
byId("refresh-chart").addEventListener("click", refreshChart);
handle(loadDispatch)();
