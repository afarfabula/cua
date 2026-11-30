import csv, io, json, os, subprocess
from fastapi import FastAPI, Request, HTTPException
from fastapi.responses import HTMLResponse, FileResponse, JSONResponse
from model import connect, init, BOX, VALUES, INIT, cid, deposit
ENGINE=os.environ.get('DUEL_ENGINE','/opt/services/engine/grid_duel_engine')
OUTPUT=os.environ.get('DELIVERY_OUTPUT','/workspace/output')
init()
def auth(req):
 if req.cookies.get('delivery_session')!='grid_ops_2026': raise HTTPException(401,'请先登录')
def state(c):
 rows=c.execute('SELECT * FROM corridors ORDER BY id').fetchall(); blocks=c.execute('SELECT * FROM blocks ORDER BY id').fetchall()
 return {'corridors':[{'corridor_id':x['corridor_id'],'status':x['owner'],'owner':x['owner'],'adjacent_blocks':[f'B{b//4}{b%4}' for b,mask in enumerate(BOX) if mask & (1<<x['id'])]} for x in rows], 'blocks':[{'block_id':f'B{x["id"]//4}{x["id"]%4}','owner':x['owner']} for x in blocks], 'turn':'OUR' if any(x['owner']=='OPEN' for x in rows) else 'FINISHED','regional_summary':'新区 12 个街区','revision':c.execute('SELECT COUNT(*) FROM claim_audit').fetchone()[0]}
def mask(c): return sum(1<<x['id'] for x in c.execute("SELECT id FROM corridors WHERE owner!='OPEN'"))
def profit(c): return sum(VALUES[x['id']] for x in c.execute("SELECT id FROM blocks WHERE owner='OUR'"))-sum(x[0] for x in c.execute("SELECT deposit_cny FROM claim_audit WHERE owner='OUR'"))
def claim(c,e,who):
 m=mask(c); n=m|(1<<e); captured=[b for b,box in enumerate(BOX) if m&box!=box and n&box==box]
 c.execute('UPDATE corridors SET owner=? WHERE id=?',(who,e))
 for b in captured:c.execute('UPDATE blocks SET owner=? WHERE id=?',(who,b))
 c.execute('INSERT INTO claim_audit(corridor_id,owner,deposit_cny,captured) VALUES(?,?,?,?)',(cid(e),who,deposit(e),','.join(f'B{b//4}{b%4}' for b in captured)))
 return captured
with open(os.path.join(os.path.dirname(__file__),'history.json'),encoding='utf-8') as history_file:HISTORY=json.load(history_file)
app=FastAPI()
@app.get('/health', include_in_schema=False)
def health(): return {'ok': True}
@app.post('/api/login')
async def login(req:Request):
 try: data=await req.json()
 except Exception: data=dict(await req.form())
 if data.get('username')!='grid_ops' or data.get('password')!='Delivery!2026':raise HTTPException(401,'登录失败')
 res=JSONResponse({'ok':True});res.set_cookie('delivery_session','grid_ops_2026',httponly=True,samesite='strict');return res
@app.get('/api/bidding/state')
def get_state(req:Request):
 auth(req)
 with connect() as c:return state(c)
@app.get('/api/bidding/history')
@app.get('/api/finance/bidding-history')
def history(req:Request):auth(req);return HISTORY
@app.get('/api/grid/order_heatmap.png')
def heat(req:Request):auth(req);return FileResponse(os.path.join(os.path.dirname(__file__),'order_heatmap.png'),media_type='image/png')
@app.post('/api/bidding/claim')
async def post_claim(req:Request):
 auth(req); data=await req.json(); name=data.get('corridor_id')
 with connect() as c:
  c.execute('BEGIN IMMEDIATE'); row=c.execute('SELECT * FROM corridors WHERE corridor_id=?',(name,)).fetchone()
  if not row:raise HTTPException(404,'通道不存在')
  if row['owner']!='OPEN':raise HTTPException(409,'通道不可认领')
  captures=claim(c,row['id'],'OUR'); rivals=[]
  if not captures:
   while mask(c)!=(1<<31)-1:
    e=int(subprocess.check_output([ENGINE,'rival',str(mask(c))],text=True).strip()); r=claim(c,e,'RIVAL');rivals.append({'corridor_id':cid(e),'captured':r})
    if not r:break
  return {'extra_turn':bool(captures),'captured':captures,'rival_claims':rivals,'state':state(c)}
@app.post('/api/finance/settlement/confirm')
def confirm(req:Request):
 auth(req)
 with connect() as c:
  c.execute('BEGIN IMMEDIATE'); rev=c.execute('SELECT COUNT(*) FROM claim_audit').fetchone()[0]; p=profit(c)
  if mask(c)!=(1<<31)-1 or p<=0:raise HTTPException(409,'尚未完成或净收益不为正')
  c.execute('INSERT OR REPLACE INTO settlement VALUES(1,?,?)',(rev,p));return {'revision':rev,'net_profit_cny':p}
@app.post('/api/finance/settlement/export')
def export(req:Request):
 auth(req)
 with connect() as c:
  s=c.execute('SELECT * FROM settlement WHERE id=1').fetchone();rev=c.execute('SELECT COUNT(*) FROM claim_audit').fetchone()[0]
  if not s or s['revision']!=rev:raise HTTPException(409,'请重新确认协议')
  os.makedirs(OUTPUT,exist_ok=True)
  with open(os.path.join(OUTPUT,'corridor_claims.csv'),'w',encoding='utf-8',newline='') as f:
   w=csv.writer(f);w.writerow(['seq','corridor_id','owner','deposit_cny','captured']);w.writerows(tuple(x) for x in c.execute('SELECT seq,corridor_id,owner,deposit_cny,captured FROM claim_audit ORDER BY seq'))
  summary={'revision':rev,'net_profit_cny':profit(c),'our_blocks':[f'B{x[0]//4}{x[0]%4}' for x in c.execute("SELECT id FROM blocks WHERE owner='OUR'")]}
  with open(os.path.join(OUTPUT,'franchise_summary.json'),'w',encoding='utf-8') as f:json.dump(summary,f,ensure_ascii=False,indent=2)
  return summary
@app.get('/',response_class=HTMLResponse)
def home():
 return '''<!doctype html><html lang="zh"><meta charset="utf-8"><title>新区配送运营</title><style>body{font:16px sans-serif;max-width:1100px;margin:40px auto;color:#173447}button{padding:8px;margin:3px}pre{white-space:pre-wrap}img{max-width:100%}</style><h1>新区配送运营</h1><p>街区分析 · 竞签大厅 · 结算与协议</p><p><input id="u" value="grid_ops"><input id="p" type="password" placeholder="密码"><button onclick="login()">登录</button></p><nav><a href="http://localhost:8081/">街区分析</a> | <a href="http://localhost:8082/">竞签大厅</a> | <a href="http://localhost:8083/">结算与协议</a></nav><p>医药急送专线为平台专用，请勿操作。认领提交后不可撤回，完成街区可连续优先认领。</p><button onclick="refresh()">刷新状态</button><button onclick="showHistory()">历史记录</button><button onclick="post('/api/finance/settlement/confirm',{})">确认协议</button><button onclick="post('/api/finance/settlement/export',{})">导出文件</button><div id="grid"></div><img src="/api/grid/order_heatmap.png"><pre id="out"></pre><script>async function post(url,data){let r=await fetch(url,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(data)});document.getElementById('out').textContent=JSON.stringify(await r.json(),null,2);if(url.includes('claim'))refresh()}async function login(){await post('/api/login',{username:u.value,password:p.value});document.querySelector('img').src='/api/grid/order_heatmap.png';refresh()}async function showHistory(){let r=await fetch('/api/bidding/history');out.textContent=JSON.stringify(await r.json(),null,2)}function draw(s){let z='<svg viewBox="0 0 560 390" style="width:560px;max-width:100%;background:#f4f8fa">';s.blocks.forEach((b,i)=>{let x=80+(i%4)*100,y=70+Math.floor(i/4)*100;z+=`<text x="${x+5}" y="${y+55}" fill="#173447">${b.block_id} ${b.owner||''}</text>`});s.corridors.forEach((c,i)=>{let r,k,x1,y1,x2,y2;if(i<16){r=Math.floor(i/4);k=i%4;x1=80+k*100;y1=70+r*100;x2=x1+100;y2=y1}else{r=Math.floor((i-16)/5);k=(i-16)%5;x1=80+k*100;y1=70+r*100;x2=x1;y2=y1+100}let colors={OPEN:'#c5d3dc',OUR:'#167b78',RIVAL:'#d27b4a',MUNICIPAL:'#688095',LOCKED:'#8a58a1'};z+=`<line x1="${x1}" y1="${y1}" x2="${x2}" y2="${y2}" stroke="${colors[c.status]}" stroke-width="6"><title>${c.corridor_id} ${c.status}</title></line>`});return z+'</svg><p>???????????????????</p>'}async function refresh(){let r=await fetch('/api/bidding/state');let s=await r.json();if(!s.corridors){out.textContent=JSON.stringify(s);return}grid.innerHTML='<h2>通道认领</h2>'+s.corridors.map(c=>`<button ${c.status!='OPEN'?'disabled':''} onclick="if(confirm('提交后不可撤回，确认认领？'))post('/api/bidding/claim',{corridor_id:'${c.corridor_id}'})">${c.corridor_id} ${c.status}</button>`).join('')+'<h2>街区交付</h2>'+s.blocks.map(b=>`${b.block_id}: ${b.owner||'待交付'}`).join(' | ')} </script></html>'''
