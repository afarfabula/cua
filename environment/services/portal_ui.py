STYLES = """
:root{color-scheme:light;--ink:#18263a;--muted:#53647b;--line:#dce4ee;--accent:#175b80;--wash:#eaf4fa;--bg:#f4f7fb}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--ink);font:15px/1.55 system-ui,"Microsoft YaHei","Noto Sans CJK SC",sans-serif}
[hidden]{display:none!important}
a{color:inherit;text-decoration:none}
button,input,select{font:inherit}
button{border:1px solid var(--line);border-radius:9px;background:white;color:var(--ink);padding:8px 13px;cursor:pointer}
button:hover:not(:disabled){border-color:var(--accent);color:var(--accent)}
button:disabled{cursor:not-allowed;opacity:.52}
button:focus-visible,a:focus-visible,select:focus-visible,input:focus-visible,[tabindex]:focus-visible{outline:3px solid #3b8cba;outline-offset:3px}
button.primary{background:var(--accent);color:#fff;border-color:var(--accent);font-weight:650}
button.primary:hover:not(:disabled){background:var(--ink);color:#fff}
header{background:#15283e;color:#fff}
.wrap{width:min(1192px,calc(100% - 36px));margin:auto}
.header-inner{min-height:66px;display:flex;flex-wrap:wrap;align-items:center;justify-content:space-between;gap:12px;padding:10px 0}
.brand{font-size:16px;font-weight:680;letter-spacing:.05em}
nav{display:flex;flex-wrap:wrap;gap:5px}
nav a{padding:7px 11px;border-radius:8px;color:#d9e4f1}
nav a[aria-current="page"],nav a:hover{background:#29415f;color:#fff}
main{padding:26px 0 54px}
.heading{display:flex;justify-content:space-between;align-items:flex-start;gap:12px;margin-bottom:14px}
h1,h2,h3,p{margin:0}
h1{font-size:31px;letter-spacing:-.025em}
h2{font-size:19px;line-height:1.3}
h3{font-size:15px}
.caption{color:var(--muted);margin-top:5px}
.badge{border:1px solid var(--line);background:#fff;color:var(--muted);padding:4px 10px;border-radius:100px;font-size:13px;white-space:nowrap}
.ticker{padding:12px 15px;border:1px solid var(--line);border-radius:11px;background:var(--wash);color:var(--accent);font-variant-numeric:tabular-nums;font-weight:670;margin-bottom:14px}
.notice{border:1px solid #f0c696;background:#fff3e3;color:#773a12;padding:11px 14px;border-radius:9px;margin-bottom:14px}
#message:empty{display:none}
#message{margin-bottom:12px;color:var(--accent);font-weight:600;overflow-wrap:anywhere}
#message.error{color:#8d3226}
.card{background:white;border:1px solid var(--line);border-radius:14px;padding:18px;margin-bottom:14px;min-width:0;box-shadow:0 3px 12px #15283e08}
.card-head{display:flex;align-items:center;justify-content:space-between;gap:12px;margin-bottom:12px}
#login{display:flex;flex-wrap:wrap;align-items:end;gap:10px}
#login label{display:grid;gap:3px;font-size:13px;color:var(--muted)}
#login input,select{min-width:120px;padding:7px 9px;border:1px solid var(--line);border-radius:8px;background:#fff;color:var(--ink)}
.cols{display:grid;grid-template-columns:minmax(0,1fr) minmax(230px, .34fr);gap:14px}
.action-row,.legend{display:flex;align-items:center;flex-wrap:wrap;gap:8px 12px}
.legend span{white-space:nowrap;font-size:13px;color:var(--muted)}
.legend i{display:inline-block;width:11px;height:11px;background:var(--swatch);border-radius:3px;margin-right:5px}
.table-scroll{overflow:auto}
table{border-collapse:collapse;width:100%;text-align:left}
td,th{padding:6px 9px;border-bottom:1px solid var(--line);white-space:nowrap}
th{color:var(--muted);font-size:13px}
code{font-family:ui-monospace,Consolas,monospace}
@media(max-width:760px){.cols{grid-template-columns:1fr}main{padding-top:18px}.heading{flex-wrap:wrap}h1{font-size:25px}.card{padding:13px}}
"""

SCRIPT = """
const $ = id => document.getElementById(id);
let current = null;
let syncedAt = 0;
let active = false;

function message(text, error = false) {
  $('message').textContent = text;
  $('message').classList.toggle('error', error);
}

function clock(seconds) {
  const m = Math.floor(seconds / 60);
  return [m, seconds % 60].map(part => String(part).padStart(2, '0')).join(':');
}

function tick() {
  if (!current) return;
  const elapsed = Math.floor((performance.now() - syncedAt) / 1000);
  const stageLeft = Math.max(0, current.stage_remaining_sec - (current.started ? elapsed : 0));
  const totalLeft = Math.max(0, current.total_remaining_sec - elapsed);
  const closed = current.closed || totalLeft === 0 || (current.started && stageLeft === 0);
  const stageClock = current.started || closed ? clock(stageLeft) : '待开启';
  $('ticker').textContent = banner(current, stageClock, clock(totalLeft));
  $('closed').hidden = !closed;
  const reason = current.closed_reason || (totalLeft === 0 ? '全场时间窗口已关闭' : '当前阶段时间窗口已关闭');
  $('reason').textContent = closed ? ' · ' + reason : '';
  updateControls(current, closed);
}

function sync(window) {
  if (!window) return;
  current = window;
  syncedAt = performance.now();
  tick();
}

async function api(path, data) {
  const options = {cache: 'no-store'};
  if (data !== undefined) Object.assign(options, {method:'POST',
      headers:{'Content-Type':'application/json'}, body:JSON.stringify(data)});
  const response = await fetch(path, options);
  const payload = await response.json();
  const header = response.headers.get('X-Delivery-Window');
  sync(payload.window || (header && JSON.parse(header)));
  if (!response.ok) {
    const error = new Error(payload.detail || '请求未完成');
    error.status = response.status;
    throw error;
  }
  return payload;
}

async function boot() {
  try {
    const result = await api('/api/session/status');
    active = true;
    $('login').hidden = true;
    $('identity').textContent = '已登录 · grid_ops';
    $('portal').hidden = false;
    await loadPortal(result.window);
  } catch (error) {
    if (error.status !== 401) message(error.message, true);
  }
}

$('login').addEventListener('submit', async event => {
  event.preventDefault();
  const button = event.currentTarget.querySelector('button');
  button.disabled = true;
  try {
    await api('/api/login', {username:$('username').value, password:$('password').value});
    location.reload();
  } catch (error) {
    message(error.message, true);
    button.disabled = false;
  }
});

for (const link of document.querySelectorAll('nav a')) {
  const target = new URL('/', location.href);
  target.port = link.dataset.port;
  link.href = target.href;
}
setInterval(tick, 250);
setInterval(() => {
  if (active) api('/api/session/status').catch(error => message(error.message, true));
}, 5000);
"""

PORTALS = ("街区分析台", "竞签大厅", "结算与协议台")


def page(stage, description, closed, markup, style, script):
    title = PORTALS[stage - 1]
    nav = "".join(
        f'<a data-port="{8080 + index}" href="http://localhost:{8080 + index}/"'
        + (' aria-current="page"' if index == stage else '') + f'>{name}</a>'
        for index, name in enumerate(PORTALS, 1)
    )
    return f"""<!doctype html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>{title} · 新区配送运营</title>
  <style>{STYLES}{style}</style>
</head>
<body>
<header><div class="wrap header-inner"><span class="brand">新区配送运营</span><nav aria-label="工作台导航">{nav}</nav></div></header>
<main class="wrap">
  <div class="heading"><div><h1>{title}</h1><p class="caption">{description}</p></div>
  <span class="badge" id="identity">待登录</span></div>
  <div class="ticker" id="ticker">登录后显示实时窗口</div>
  <div class="notice" id="closed" role="status" hidden><strong>{closed}</strong><span id="reason"></span></div>
  <form id="login" class="card">
    <label>账号<input id="username" name="username" autocomplete="username" value="grid_ops" required></label>
    <label>密码<input id="password" name="password" type="password" autocomplete="current-password" required></label>
    <button class="primary" type="submit">登录</button>
  </form>
  <div id="message" role="status"></div>
  <div id="portal" hidden>{markup}</div>
</main>
<script>{SCRIPT}{script}
boot();
</script>
</body>
</html>
"""
