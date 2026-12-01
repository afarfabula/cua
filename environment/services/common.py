import json, os, sqlite3, subprocess
from pathlib import Path
DB=os.environ.get('AD_DB_PATH','/var/lib/ad-ops/ad.db')
ENGINE=os.environ.get('AD_ENGINE_BIN','/opt/services/engine/ad_engine')
CHANNELS=['CH-MAIN','CH-4K','CH-APP']
def connect():
 c=sqlite3.connect(DB,timeout=15); c.row_factory=sqlite3.Row; c.execute('PRAGMA busy_timeout=15000'); return c
def rows(c): return [dict(r) for r in c.execute('SELECT * FROM slots ORDER BY q,channel,slot')]
def run_engine(mode, slots):
 ids=[]
 for r in slots:
  x=r['creative']; ids.append(11 if x=='PSA-001' else int(x.split('-')[-1]) if x and x.startswith('CREATIVE-') and int(x.split('-')[-1])<=10 else 0)
 p=subprocess.run([ENGINE,mode],input=' '.join(map(str,ids)),text=True,capture_output=True,check=True)
 return json.loads(p.stdout) if mode=='evaluate' else list(map(int,p.stdout.split()))
def snapshot(c):
 return {'slots':rows(c),'quarters':[dict(r) for r in c.execute('SELECT * FROM quarters ORDER BY q')], 'creatives':[dict(r) for r in c.execute('SELECT * FROM creatives ORDER BY id')]}
def metrics(c): return run_engine('evaluate',rows(c))
def event(c,name,data): c.execute('INSERT INTO audit(event,payload) VALUES(?,?)',(name,json.dumps(data,sort_keys=True)))
