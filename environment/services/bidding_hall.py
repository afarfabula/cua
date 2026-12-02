from common import create_app
from portal_ui import PORTALS, page

MARKUP = """
<div class="cols">
  <section class="card">
    <div class="card-head"><h2>实时竞签网格</h2><span class="badge" id="turn">读取中</span></div>
    <div class="legend" id="legend"></div>
    <div id="grid"></div>
  </section>
  <aside class="card">
    <div class="card-head"><h2>开放通道</h2><button id="refresh-grid">刷新</button></div>
    <p class="caption">认领提交后不可撤销。完成街区的一方可继续认领。</p>
    <div class="action-row" id="claims"></div>
  </aside>
</div>
<details class="card" id="history">
  <summary>往季竞签记录 · M-5 至 M-1</summary>
  <div id="history-body" hidden>
    <div class="action-row history-filter"><label for="quarter">季度</label><select id="quarter"></select></div>
    <p id="preset" class="caption"></p>
    <p id="review-note" class="caption"></p>
    <details class="history-filter"><summary>街区抽佣与通道保证金</summary><p id="past-values"></p><p id="past-deposits"></p></details>
    <div class="table-scroll"><table><thead><tr><th>顺序</th><th>通道</th><th>认领方</th><th>保证金（元）</th><th>交付街区</th></tr></thead><tbody id="history-claims"></tbody></table></div>
  </div>
</details>
"""

STYLE = """
:root{--accent:#12635b;--wash:#e7f6ee}
#grid{margin-top:12px}
#grid svg{width:100%;display:block;background:#f4f8fa;border-radius:11px}
#grid [data-corridor][aria-disabled="false"]{cursor:pointer}
#grid [data-corridor][aria-disabled="false"]:hover .edge-line,
#grid [data-corridor][aria-disabled="false"]:focus .edge-line{stroke:#073f32;stroke-width:10}
#claims{margin-top:13px;gap:7px}
#claims button{padding:5px 9px;font-family:ui-monospace,Consolas,monospace}
summary{cursor:pointer;font-weight:650}
.history-filter{margin:12px 0}
#past-values,#past-deposits{margin:6px 0;color:var(--muted)}
"""

SCRIPT = r"""
const LABELS = {OPEN:'开放', OUR:'我方', RIVAL:'竞对', MUNICIPAL:'市政', LOCKED:'锁定'};
const COLORS = {OPEN:'#657f96', OUR:'#148368', RIVAL:'#cb642e', MUNICIPAL:'#283d58', LOCKED:'#8552a2'};
let board = null;
let submitting = false;
let past = null;

function banner(window, stage, total) {
  return '竞签窗口剩余 ' + stage + ' | 全场总剩余 ' + total + ' | 剩余违规容错 ' + window.invalid_strikes_remaining + '/3';
}

function updateControls(window, closed) {
  const enabled = !closed && !submitting && board && board.turn === 'OUR';
  for (const control of $('claims').querySelectorAll('button')) control.disabled = !enabled;
  for (const edge of $('grid').querySelectorAll('[data-corridor]')) {
    edge.setAttribute('aria-disabled', String(!enabled));
    edge.setAttribute('tabindex', enabled ? '0' : '-1');
  }
}

function draw(state) {
  board = state;
  $('turn').textContent = (state.turn === 'FINISHED' ? '全部街区已交付' : '我方认领') + ' · 已提交 ' + state.revision;
  const blocks = state.blocks.map((block, index) => {
    const x = 37 + index % 4 * 124, y = 32 + Math.floor(index / 4) * 98;
    const fill = {OUR:'#d6f1e5', RIVAL:'#fbe7da'}[block.owner] || '#fff';
    return '<rect x="' + (x+8) + '" y="' + (y+8) + '" width="108" height="82" rx="7" fill="' + fill + '"/>' +
      '<text x="' + (x+62) + '" y="' + (y+43) + '" text-anchor="middle" fill="#20354a" font-weight="650">' + block.block_id + '</text>' +
      '<text x="' + (x+62) + '" y="' + (y+65) + '" text-anchor="middle" fill="#53647b" font-size="12">' + (LABELS[block.owner] || '待交付') + '</text>';
  });
  const corridors = state.corridors.map(corridor => {
    const [direction, row, col] = corridor.corridor_id.split('_');
    const horizontal = direction === 'H';
    const x = 37 + Number(col)*124, y = 32 + Number(row)*98;
    const coordinates = ' x1="' + (x+(horizontal?9:0)) + '" y1="' + (y+(horizontal?0:9)) +
      '" x2="' + (x+(horizontal?115:0)) + '" y2="' + (y+(horizontal?0:89)) + '"';
    const label = corridor.corridor_id + ' · ' + LABELS[corridor.status];
    const interaction = corridor.status === 'OPEN' ? ' data-corridor="' + corridor.corridor_id +
      '" role="button" aria-label="' + label + '" tabindex="-1" aria-disabled="true"' : '';
    const hitArea = corridor.status === 'OPEN' ? '<rect x="' + (x+(horizontal?9:-11)) +
      '" y="' + (y+(horizontal?-11:9)) + '" width="' + (horizontal?106:22) +
      '" height="' + (horizontal?22:80) + '" fill="transparent"/>' : '';
    return '<g' + interaction + '><title>' + label + '</title>' + hitArea +
      '<line' + coordinates + ' class="edge-line" stroke="' + COLORS[corridor.status] +
      '" stroke-width="6" stroke-linecap="round"' + (corridor.status === 'OPEN' ? ' stroke-dasharray="6 6"' : '') + '/></g>';
  });
  $('grid').innerHTML = '<svg viewBox="0 0 570 358" aria-label="3 行 4 列街区与接驳通道">' +
    blocks.join('') + corridors.join('') + '</svg>';
  $('claims').innerHTML = state.corridors.filter(corridor => corridor.status === 'OPEN')
    .map(corridor => '<button type="button" data-corridor="' + corridor.corridor_id + '" disabled>' + corridor.corridor_id + '</button>').join('');
  tick();
}

async function refresh() {
  try {
    draw(await api('/api/bidding/state'));
  } catch (error) {
    message(error.message, true);
  }
}

async function submit(identifier) {
  tick();
  if (submitting || !board || board.turn !== 'OUR' || !$('closed').hidden) return;
  if (!confirm('确认认领 ' + identifier + '？提交后不可撤销。')) return;
  submitting = true;
  message('');
  tick();
  try {
    const result = await api('/api/bidding/claim', {corridor_id:identifier});
    draw(result.state);
    const rival = result.rival_claims.map(item => item.corridor_id).join('、');
    message('已认领 ' + identifier + (rival ? ' · 竞对认领 ' + rival : result.extra_turn ? ' · 我方继续认领' : '') +
      (result.rival_passed ? ' · 竞对放弃本轮认领，由我方继续认领' : ''));
  } catch (error) {
    message(error.message, true);
    await refresh();
  } finally {
    submitting = false;
    tick();
  }
}

function showQuarter() {
  const quarter = past[Number($('quarter').value)];
  $('preset').textContent = '开局预设通道 · ' + quarter.initial_occupied.join('、');
  $('review-note').textContent = '运营复盘 · ' + quarter.review_note;
  const amounts = entries => Object.entries(entries).map(([code, amount]) => code + ' ¥' + amount).join(' · ');
  $('past-values').textContent = amounts(quarter.block_values);
  $('past-deposits').textContent = amounts(quarter.corridor_deposits);
  const table = $('history-claims');
  table.replaceChildren();
  for (const [index, claim] of quarter.claims.entries()) {
    const row = table.insertRow();
    for (const value of [index+1, claim.corridor_id, LABELS[claim.owner], claim.deposit_cny, claim.captured.join('、') || '—']) {
      row.insertCell().textContent = value;
    }
    if (quarter.rival_passed_after_claims.includes(index+1)) {
      const pass = table.insertRow().insertCell();
      pass.colSpan = 5;
      pass.textContent = '竞对放弃本轮认领';
    }
  }
}

$('legend').innerHTML = Object.entries(LABELS).map(([key, label]) =>
  '<span><i style="--swatch:' + COLORS[key] + '"></i>' + label + ' <code>' + key + '</code></span>').join('');
$('refresh-grid').addEventListener('click', refresh);
for (const panel of [$('grid'), $('claims')]) {
  panel.addEventListener('click', event => {
    const control = event.target.closest('[data-corridor]');
    if (control && !control.disabled && control.getAttribute('aria-disabled') !== 'true') submit(control.dataset.corridor);
  });
}
$('grid').addEventListener('keydown', event => {
  if ((event.key === 'Enter' || event.key === ' ') && event.target.getAttribute('aria-disabled') === 'false') {
    event.preventDefault();
    submit(event.target.dataset.corridor);
  }
});
$('history').addEventListener('toggle', async () => {
  if (!$('history').open || past) return;
  try {
    past = await api('/api/bidding/history');
    $('quarter').replaceChildren(...past.map((quarter, index) => new Option(quarter.quarter, index)));
    showQuarter();
    $('history-body').hidden = false;
  } catch (error) {
    message(error.message, true);
  }
});
$('quarter').addEventListener('change', showQuarter);
function loadPortal() {return refresh();}
"""

app = create_app(2, PORTALS[1], page(
    2, "查看街区归属，认领开放通道，或回看往季竞签。", "竞签大厅提交窗口已关闭",
    MARKUP, STYLE, SCRIPT,
))
