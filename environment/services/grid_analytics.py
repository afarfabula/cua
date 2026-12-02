from common import create_app
from portal_ui import PORTALS, page

MARKUP = """
<section class="card" id="revisions">
  <div class="card-head"><h2>本季生效口径修订公告</h2><button id="refresh-revisions">查询公告</button></div>
  <p class="caption" id="effective-note">查看对订单热力图初版抽佣和保证金的本季修订。</p>
  <div class="table-scroll">
    <table>
      <thead><tr><th>项目</th><th>编号</th><th>初版（元）</th><th>生效（元）</th><th>修订原因</th></tr></thead>
      <tbody id="revision-rows"></tbody>
    </table>
  </div>
</section>
<div class="cols">
  <section class="card">
    <div class="card-head"><h2>订单热力图</h2><button id="refresh-map">重新查询</button></div>
    <p class="caption">图中为初版抽佣和保证金，请与本季修订公告核对。</p>
    <img id="heatmap" alt="新区订单热力图，标注 12 个街区抽佣及 31 条通道保证金" hidden>
  </section>
  <aside class="card protected">
    <span class="badge">平台锁定 · LOCKED</span>
    <h2>医药急送专线</h2>
    <code>H_1_0</code>
    <p class="caption">专线已经开通，认领期间由平台保留。</p>
  </aside>
</div>
"""

STYLE = """
#revisions{margin-bottom:16px}
#heatmap{width:100%;display:block;border:1px solid var(--line);border-radius:8px;margin-top:12px}
.protected h2{margin:12px 0 7px}
.protected code{font-size:18px;color:var(--accent);font-weight:700}
"""

SCRIPT = """
let fetching = false;
let imageUrl;

function banner(window, stage, total) {
  return '勘察窗口剩余 ' + stage + ' | 全场总剩余 ' + total + ' | 剩余查询次数 ' + window.ops_remaining + '/15';
}
function updateControls(window, closed) {
  for (const id of ['refresh-map', 'refresh-revisions']) $(id).disabled = closed || fetching;
}
async function query(load) {
  if (fetching || !current || current.closed) return;
  fetching = true;
  tick();
  message('');
  try {
    await load();
  } catch (error) {
    message(error.message, true);
  } finally {
    fetching = false;
    tick();
  }
}
async function loadHeatmap() {
  const response = await fetch('/api/grid/order_heatmap.png', {cache:'no-store'});
  if (!response.ok) {
    const error = await response.json();
    sync(error.window);
    throw new Error(error.detail);
  }
  sync(JSON.parse(response.headers.get('X-Delivery-Window')));
  if (imageUrl) URL.revokeObjectURL(imageUrl);
  imageUrl = URL.createObjectURL(await response.blob());
  $('heatmap').src = imageUrl;
  $('heatmap').hidden = false;
}
async function loadRevisions() {
  const notice = await api('/api/grid/revisions');
  $('effective-note').textContent = notice.effective_note;
  const table = $('revision-rows');
  table.replaceChildren();
  const rows = [
    ...notice.block_revisions.map(item =>
      ['街区抽佣', item.block_id, item.base_commission_cny, item.effective_commission_cny, item.reason]),
    ...notice.corridor_revisions.map(item =>
      ['通道保证金', item.corridor_id, item.base_deposit_cny, item.effective_deposit_cny, item.reason])
  ];
  for (const values of rows) {
    const row = table.insertRow();
    for (const value of values) row.insertCell().textContent = value;
  }
}
async function loadPortal() {
  await query(loadRevisions);
  await query(loadHeatmap);
}
$('refresh-map').addEventListener('click', () => query(loadHeatmap));
$('refresh-revisions').addEventListener('click', () => query(loadRevisions));
"""

app = create_app(1, PORTALS[0], page(
    1, "对照订单热力图和本季修订公告，核对抽佣、通道保证金与平台专线。", "街区分析台勘察窗口已关闭",
    MARKUP, STYLE, SCRIPT,
))
