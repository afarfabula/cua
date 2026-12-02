from common import create_app
from portal_ui import PORTALS, page

MARKUP = """
<section class="card" id="fee-adjustments">
  <div class="card-head"><h2>本季通道保证金财务调整公告</h2></div>
  <p class="caption" id="fee-effective-note"></p>
  <div class="table-scroll">
    <table>
      <thead><tr><th>通道</th><th>初版保证金（元）</th><th>生效保证金（元）</th><th>调整原因</th></tr></thead>
      <tbody id="fee-adjustment-rows"></tbody>
    </table>
  </div>
</section>
<div class="cols">
  <section class="card">
    <div class="card-head"><h2>季度交付汇总</h2><span class="badge" id="progress">读取中</span></div>
    <dl class="metrics">
      <div><dt>我方街区</dt><dd id="blocks-count">—</dd></div>
      <div><dt>认领记录数</dt><dd id="revision">—</dd></div>
      <div><dt>我方净收益</dt><dd id="profit">—</dd></div>
    </dl>
    <p class="caption" id="our-blocks"></p>
  </section>
  <aside class="card">
    <h2>协议与清单</h2>
    <p class="caption" id="agreement">全部街区交付后可以确认协议。</p>
    <div class="action-row settlement-actions">
      <button class="primary" id="confirm-agreement" disabled>确认协议</button>
      <button id="export-files" disabled>导出文件</button>
      <button id="refresh-summary">刷新</button>
    </div>
    <p class="caption">文件保存到 <code>/workspace/output/</code>。</p>
  </aside>
</div>
"""

STYLE = """
:root{--accent:#52408b;--wash:#f2edfb}
.metrics{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:10px;margin:12px 0}
.metrics div{background:var(--wash);padding:12px;border-radius:10px}
.metrics dt{color:var(--muted);font-size:13px}
.metrics dd{margin:3px 0 0;font-size:clamp(16px,2.4vw,28px);color:var(--accent);font-weight:710;overflow-wrap:anywhere}
.settlement-actions{margin:14px 0}
"""

SCRIPT = """
const settlement = '/api/finance/settlement/';
let details = null;
let saving = false;

function banner(window, stage, total) {
  return '结算窗口剩余 ' + stage + ' | 全场总剩余 ' + total + ' | 确认余量 ' +
    window.ops_remaining.confirm + '/2 | 导出余量 ' + window.ops_remaining.export + '/3';
}
function updateControls(window, closed) {
  $('confirm-agreement').disabled = closed || saving || !details?.finished || details.net_profit_cny <= 0 || window.ops_remaining.confirm === 0;
  $('export-files').disabled = closed || saving || !details?.confirmed || window.ops_remaining.export === 0;
}
async function refresh() {
  try {
    details = await api(settlement + 'status');
    $('progress').textContent = details.finished ? '街区交付已完成' : '竞签进行中';
    $('blocks-count').textContent = details.our_blocks.length + ' / 12';
    $('revision').textContent = details.revision;
    $('profit').textContent = details.finished ? '¥' + details.net_profit_cny.toLocaleString('zh-CN') : '待结算';
    $('our-blocks').textContent = details.our_blocks.length ? '我方街区 · ' + details.our_blocks.join('、') : '';
    $('agreement').textContent = details.confirmed ? '协议已确认，可以导出交付文件。' :
      details.finished ? (details.net_profit_cny > 0 ? '核对收益后确认本季度协议。' : '净收益未达到协议确认条件。') : '全部街区交付后可以确认协议。';
    tick();
  } catch (error) {
    message(error.message, true);
  }
}
async function submit(action, success) {
  saving = true;
  tick();
  try {
    await api(settlement + action, {});
    message(success);
  } catch (error) {
    message(error.message, true);
  } finally {
    saving = false;
    await refresh();
  }
}
async function loadFeeAdjustments() {
  try {
    const notice = await api('/api/finance/fee-adjustments');
    $('fee-effective-note').textContent = notice.effective_note;
    const table = $('fee-adjustment-rows');
    table.replaceChildren();
    for (const item of notice.corridor_revisions) {
      const row = table.insertRow();
      for (const value of [item.corridor_id, item.base_deposit_cny, item.effective_deposit_cny, item.reason]) {
        row.insertCell().textContent = value;
      }
    }
  } catch (error) {
    message(error.message, true);
  }
}
$('confirm-agreement').addEventListener('click', () => submit('confirm', '协议已确认'));
$('export-files').addEventListener('click', () => submit('export', '交付文件已导出'));
$('refresh-summary').addEventListener('click', refresh);
async function loadPortal() {
  await loadFeeAdjustments();
  await refresh();
}
"""

app = create_app(3, PORTALS[2], page(
    3, "查阅通道保证金调整，核对季度收益并提交交付文件。", "结算与协议台提交窗口已关闭",
    MARKUP, STYLE, SCRIPT,
))
