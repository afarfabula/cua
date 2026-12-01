import csv, hashlib, hmac, io, json, os
from pathlib import Path
from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.responses import HTMLResponse, FileResponse
from pydantic import BaseModel
import common
app=FastAPI(title='Live Sports Ad Operations')
KEY_PATH=os.environ.get('AD_KEY_PATH','/var/lib/ad-ops/session.key')
def token(): return hmac.new(Path(KEY_PATH).read_bytes(),b'ad_ops',hashlib.sha256).hexdigest()
def auth(r):
 if not hmac.compare_digest(r.cookies.get('ad_session',''),token()): raise HTTPException(401,'login required')
class Login(BaseModel):
 username:str
 password:str
class Draft(BaseModel):
 slots:list[dict]
@app.get('/health')
def health(): return {'ok':True}
@app.post('/api/login')
def login(v:Login,response:Response):
 if v.username!='ad_ops' or v.password!='AdOps!2026': raise HTTPException(401,'invalid credentials')
 response.set_cookie('ad_session',token(),httponly=True,samesite='strict'); return {'ok':True}
@app.get('/api/traffic/creatives')
def creatives(r:Request):
 auth(r)
 with common.connect() as c: return [dict(x) for x in c.execute('SELECT * FROM creatives ORDER BY id')]
@app.get('/api/traffic/summary')
def summary(r:Request):
 auth(r); return {'channels':common.CHANNELS,'quarter_average_index':[1.0,.85,.80,1.06],'anchors':{'CREATIVE-001':3.0,'CREATIVE-005':3.0},'units':'million effective impressions'}
@app.post('/api/traffic/creatives/{creative_id}/void')
def void(creative_id:str,r:Request):
 auth(r)
 with common.connect() as c:
  c.execute('BEGIN IMMEDIATE'); x=c.execute('SELECT status FROM creatives WHERE id=?',(creative_id,)).fetchone()
  if not x: raise HTTPException(404,'creative not found')
  if x['status'] not in ('CANCELLED','UNAPPROVED'): raise HTTPException(409,'not eligible for void')
  c.execute("UPDATE creatives SET status='VOIDED' WHERE id=?",(creative_id,)); common.event(c,'VOID',{'id':creative_id})
 return {'ok':True}
@app.get('/api/traffic/archives')
def archives(r:Request):
 auth(r)
 # Historical tapes are observations, not a simulation endpoint.
 return [{'day':f'D-{d}','observations':[{'brand':f'CREATIVE-{b:03}', 'plays':n,'effective_index':round(n if n<=5 else 5+sum(.78**k for k in range(1,n-4)),3)} for b,n in [(1,3+d%5),(5,4+d%4),(8,2+d%6)]], 'rtb_winners':[{'quarter':q+1,'channel':common.CHANNELS[ch],'slot':s+1,'category':['Beverage','Auto','Finance','Sportswear','Tech'][(q+ch+s)%5]} for q in range(4) for ch in range(3) for s in range(4)]} for d in range(7,0,-1)]
@app.get('/api/planner/history')
@app.get('/api/finance/clearing-history')
def history(r:Request):
 return archives(r)
@app.get('/api/analytics/summary')
def analytics(r:Request):
 auth(r); return {'quarter_average_index':[1.0,.85,.80,1.06]}
@app.get('/api/finance/contracts')
def contracts(r:Request):
 auth(r)
 with common.connect() as c:
  terms=[dict(x) for x in c.execute("SELECT id, name, category, rate_cny, min_exposure, contract_penalty_cny FROM creatives WHERE brand BETWEEN 1 AND 10 AND status='APPROVED' ORDER BY id")]
 return {'contracts':terms,'anchors':{x['id']:x['min_exposure'] for x in terms if x['min_exposure']},'units':'million effective impressions'}
@app.get('/api/analytics/audience_heatmap.png')
def heatmap(r:Request):
 auth(r); return FileResponse(Path(__file__).with_name('audience_heatmap.png'),media_type='image/png')
@app.get('/api/planner/quarters')
def quarters(r:Request):
 auth(r)
 with common.connect() as c: return {'quarters':[dict(x) for x in c.execute('SELECT * FROM quarters ORDER BY q')],'slots':common.rows(c)}
@app.put('/api/planner/quarters/{q}/draft')
def draft(q:int,v:Draft,r:Request):
 auth(r)
 with common.connect() as c:
  c.execute('BEGIN IMMEDIATE'); openq=c.execute('SELECT MIN(q) FROM quarters WHERE locked=0').fetchone()[0]
  if q!=openq: raise HTTPException(409,'quarter is not open')
  seen=set()
  for item in v.slots:
   try: ch=int(item['channel']); s=int(item['slot']); creative=item.get('creative') or None
   except (ValueError,KeyError,TypeError): raise HTTPException(422,'invalid slot')
   if ch not in range(3) or s not in range(1,5) or (ch,s) in seen: raise HTTPException(422,'invalid or duplicate slot')
   seen.add((ch,s)); row=c.execute('SELECT protected FROM slots WHERE q=? AND channel=? AND slot=?',(q,ch,s)).fetchone()
   if row['protected']: raise HTTPException(409,'protected PSA')
   if creative and not c.execute('SELECT 1 FROM creatives WHERE id=? AND id != ?', (creative,'PSA-001')).fetchone(): raise HTTPException(422,'unknown creative')
   c.execute('UPDATE slots SET creative=?,source=? WHERE q=? AND channel=? AND slot=?',(creative,'DRAFT',q,ch,s))
  # Record the actual changes so the verifier can replay every lock from the
  # initial state, including the engine's deterministic AUTO-RTB fills.
  common.event(c,'DRAFT',{'quarter':q,'slots':[{'channel':int(x['channel']),'slot':int(x['slot']),'creative':x.get('creative') or None} for x in v.slots]})
 return {'ok':True}
@app.post('/api/planner/quarters/{q}/lock')
def lock(q:int,r:Request):
 auth(r)
 with common.connect() as c:
  c.execute('BEGIN IMMEDIATE'); openq=c.execute('SELECT MIN(q) FROM quarters WHERE locked=0').fetchone()[0]
  quarter=c.execute('SELECT locked FROM quarters WHERE q=?',(q,)).fetchone()
  if quarter is None: raise HTTPException(404,'quarter not found')
  if quarter['locked']: raise HTTPException(409,'quarter already locked')
  if q!=openq: raise HTTPException(400,'quarters must lock in sequence')
  slots=common.rows(c); masked=[dict(x) for x in slots]
  for x in masked:
   if x['q']>q and x['creative'] is None: x['creative']='PSA-001'
  fills=common.run_engine('backfill',masked); tape=[]
  for x,b in zip(slots,fills):
   if x['q']==q and x['creative'] is None:
    cr=f'CREATIVE-{b:03}'; c.execute("UPDATE slots SET creative=?,source='AUTO-RTB' WHERE q=? AND channel=? AND slot=?",(cr,q,x['channel'],x['slot'])); tape.append({'channel':x['channel'],'slot':x['slot'],'creative':cr})
  c.execute('UPDATE quarters SET locked=1 WHERE q=?',(q,)); common.event(c,'LOCK',{'quarter':q,'backfill':tape})
 return {'quarter':q,'backfill':tape}
@app.get('/api/finance/audit')
def audit(r:Request):
 auth(r)
 with common.connect() as c:
  if c.execute('SELECT count(*) FROM quarters WHERE locked=0').fetchone()[0]: return {'status':'awaiting all locks'}
  return common.metrics(c)
@app.post('/api/finance/settlement/confirm')
@app.post('/api/finance/confirm')
def confirm(r:Request):
 auth(r)
 with common.connect() as c:
  c.execute('BEGIN IMMEDIATE')
  if c.execute('SELECT count(*) FROM quarters WHERE locked=0').fetchone()[0]: raise HTTPException(409,'all quarters must be locked')
  snap=common.snapshot(c); m=common.metrics(c)
  try: c.execute('INSERT INTO settlement(id,snapshot,metrics) VALUES(1,?,?)',(json.dumps(snap,sort_keys=True),json.dumps(m,sort_keys=True)))
  except Exception: raise HTTPException(409,'already confirmed')
  common.event(c,'CONFIRM',m)
 return {'ok':True,'metrics':m}
@app.post('/api/finance/settlement/export')
@app.post('/api/finance/export')
def export(r:Request):
 auth(r)
 with common.connect() as c: x=c.execute('SELECT * FROM settlement WHERE id=1').fetchone()
 if not x: raise HTTPException(409,'confirm settlement first')
 snap=json.loads(x['snapshot']); m=json.loads(x['metrics']); dest=Path(os.environ.get('AD_OUTPUT_PATH','/workspace/output')); dest.mkdir(parents=True,exist_ok=True)
 with (dest/'ad_schedule.csv').open('w',encoding='utf-8',newline='') as f:
  w=csv.writer(f); w.writerow(['quarter','channel','slot','creative','source','protected'])
  for row in snap['slots']: w.writerow([f"Q{row['q']}",common.CHANNELS[row['channel']],row['slot'],row['creative'],row['source'],row['protected']])
 (dest/'revenue_summary.json').write_text(json.dumps(m,ensure_ascii=False,indent=2),encoding='utf-8')
 return {'files':['ad_schedule.csv','revenue_summary.json']}
@app.get('/',response_class=HTMLResponse)
def index(): return Path(__file__).with_name('index.html').read_text(encoding='utf-8')
