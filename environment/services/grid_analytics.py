from common import create_app
from portal_ui import PORTALS, page

MARKUP = """
<div class="cols">
  <section class="card">
    <div class="card-head"><h2>订单热力图</h2><button id="refresh-map">重新查询</button></div>
    <p id="map-placeholder" class="caption">街区标注季度抽佣，通道标注每次认领需缴纳的保证金。</p>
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
#heatmap{width:100%;display:block;border:1px solid var(--line);border-radius:8px;margin-top:12px}
.protected h2{margin:12px 0 7px}
.protected code{font-size:18px;color:var(--accent);font-weight:700}
"""

SCRIPT = """
let fetching = false;
let imageUrl;

function banner(window, stage, total) {
  return '勘察窗口剩余 ' + stage + ' | 全场总剩余 ' + total + ' | 剩余查询次数 ' + window.ops_remaining + '/12';
}
function updateControls(window, closed) {
  $('refresh-map').disabled = closed || fetching;
}
async function loadHeatmap() {
  if (fetching || !current || current.closed) return;
  fetching = true;
  tick();
  message('');
  try {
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
  } catch (error) {
    message(error.message, true);
  } finally {
    fetching = false;
    tick();
  }
}
function loadPortal(window) {
  if (!window.closed) return loadHeatmap();
}
$('refresh-map').addEventListener('click', loadHeatmap);
"""

app = create_app(1, PORTALS[0], page(
    1, "核对新区街区抽佣、通道保证金与平台专线。", "街区分析台勘察窗口已关闭",
    MARKUP, STYLE, SCRIPT,
))
