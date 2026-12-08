import {$, api, element, handle, message, metrics} from "./common.js";

async function refresh() {
  const status = await api("/api/audit/status");
  const receipt = status.latest_receipt;
  $("audit-state").textContent = status.wave2_submitted ? "两轮排班已提交" :
    status.wave1_pushed ? "等待第二轮排班" : "等待第一轮短信推送";
  $("verify").disabled = !status.wave2_submitted;
  $("export").disabled = !status.export_ready;
  if (receipt) {
    const report = receipt.summary;
    const revenue = report.track_net_revenue;
    $("receipt").replaceChildren(element("p", "回执 #" + receipt.receipt_id + " · 已核验"),
      metrics({...report, net_cardio: revenue.CARDIO, net_neuro: revenue.NEURO, net_metab: revenue.METAB}));
  } else {
    $("receipt").textContent = "暂无核验回执";
  }
}

$("verify").onclick = handle(async () => {
  await api("/api/audit/verify", {});
  message("核验已备案");
  await refresh();
});
$("export").onclick = handle(async () => {
  const report = await api("/api/audit/export", {});
  const files = report.files.map((path) => path.split("/").pop());
  $("downloads").replaceChildren(...files.map((file) => {
    const item = element("p");
    item.append(element("a", file, {href: "/api/audit/export/" + encodeURIComponent(file)}));
    return item;
  }));
  message("已导出排班与汇总");
});
handle(refresh)();
