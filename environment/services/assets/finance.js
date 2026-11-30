"use strict";

const dialog = byId("reverse-dialog");
let recordToReverse;

function showSettlement(summary) {
  const committed = Boolean(summary);
  byId("confirm").disabled = committed;
  byId("export").disabled = !committed;
  if (!committed) return;
  const details = element("dl");
  for (const [label, value] of [
    ["结算编号", summary.settlement_code], ["总成本（¥）", number(summary.total_effective_cost_cny, 2)],
    ["15 分钟最大需量（MW）", number(summary.peak_15m_mw)],
    ["绿电占比", `${number(summary.green_ratio_pct, 2)}%`],
    ["偏差考核（¥）", number(summary.imbalance_penalty_cny, 2)],
    ["需量附加费（¥）", number(summary.demand_ratchet_cny, 2)],
  ]) {
    const item = element("div");
    item.append(element("dt", label), element("dd", value));
    details.append(item);
  }
  byId("settlement").replaceChildren(details);
}

async function loadFinance() {
  const [entries, archive, settlement] = await Promise.all([
    api("/api/finance/ledger"), api("/api/finance/archives"), api("/api/finance/settlement"),
  ]);
  table(byId("ledger"), null, ["记录号", "关联编号", "说明", "金额 ¥", "绿证 MWh", "状态", "操作"],
    entries.map((row) => {
      const button = element("button", "冲红");
      button.className = "secondary";
      button.disabled = row.status !== "ACTIVE" || settlement.committed;
      button.setAttribute("aria-label", `冲红 ${row.record_id}`);
      button.addEventListener("click", () => {
        recordToReverse = row.record_id;
        byId("reverse-text").textContent = `${row.record_id} · ${row.description}`;
        dialog.returnValue = "";
        dialog.showModal();
      });
      return [row.record_id, row.reference, row.description, number(row.amount_cny, 2),
        number(row.green_mwh), row.status, button];
    }));
  table(byId("leases"), "退租电表", ["电表", "租户", "退租日期", "状态"],
    archive.tenant_terminations.map((row) => [row.meter_id, row.tenant, row.lease_ended, row.status]));
  table(byId("certificates"), "绿证登记", ["证书号", "批次", "绿电 MWh", "入账日期", "状态"],
    archive.certificate_registry.map((row) => [row.certificate_id, row.lot, number(row.green_mwh), row.booked_on, row.status]));
  showSettlement(settlement.summary);
}

dialog.addEventListener("close", handle(async () => {
  if (dialog.returnValue !== "reverse") return;
  const record = recordToReverse;
  await api(`/api/finance/ledger/${encodeURIComponent(record)}/reverse`, "POST");
  await loadFinance();
  notice(`${record} 已冲红。`);
}));
byId("confirm").addEventListener("click", handle(async () => {
  await api("/api/finance/settlement/confirm", "POST");
  await loadFinance();
  notice("结算已确认。");
}));
byId("export").addEventListener("click", handle(async () => {
  const result = await api("/api/finance/settlement/export", "POST");
  notice(`已导出 ${result.files.map((path) => path.split("/").at(-1)).join(" 和 ")}。`);
}));
byId("refresh").addEventListener("click", handle(loadFinance));
handle(loadFinance)();
handle(async () => showClearingHistory(await api("/api/finance/clearing-history")))();
