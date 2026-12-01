import json, os, sqlite3, subprocess
from collections import Counter
DB=os.environ.get('AD_DB_PATH','/var/lib/ad-ops/ad.db')
ENGINE=os.environ.get('AD_ENGINE_BIN','/opt/services/engine/ad_engine')
CHANNELS=['CH-MAIN','CH-4K','CH-APP']
QUARTER_AVERAGES=[1.09,1.10,1.08,1.31]
def connect():
 c=sqlite3.connect(DB,timeout=15); c.row_factory=sqlite3.Row; c.execute('PRAGMA busy_timeout=15000'); return c
def rows(c): return [dict(r) for r in c.execute('SELECT * FROM slots ORDER BY q,channel,slot')]
def exceeds_play_caps(slots, creatives):
 brands={x['id']:x['brand'] for x in creatives}
 caps={x['brand']:x['max_plays'] for x in creatives if x['id']==f"CREATIVE-{x['brand']:03}"}
 counts=Counter(brands.get(x['creative']) for x in slots if x['source']=='DRAFT')
 return any(counts[b]>cap for b,cap in caps.items())
def slot_code(row):
 creative=row['creative']
 if creative=='PSA-001': return 11
 if creative and creative.startswith('CREATIVE-') and creative[9:].isdigit():
  brand=int(creative[9:])
  if 1<=brand<=10: return brand+(100 if row['source']=='AUTO-RTB' else 0)
 return 0
def run_codes(mode, codes, engine=ENGINE):
 p=subprocess.run([engine,mode],input=' '.join(map(str,codes)),text=True,capture_output=True,check=True)
 if mode!='backfill': return json.loads(p.stdout)
 result=list(map(int,p.stdout.split()))
 if len(result)!=48: raise ValueError('invalid backfill response')
 return result
def run_engine(mode, slots, engine=ENGINE):
 return run_codes(mode,map(slot_code,slots),engine)
def lock_fills(slots, quarter, engine=ENGINE):
 codes=[11 if x['q']>quarter else (slot_code(x) or (11 if x['creative'] is not None else 0)) for x in slots]
 fills=run_codes('backfill',codes,engine)
 return [{'channel':x['channel'],'slot':x['slot'],'creative':f'CREATIVE-{code-100:03}'}
         for x,code in zip(slots,fills) if x['q']==quarter and x['creative'] is None]
def snapshot(c):
 return {'slots':rows(c),'quarters':[dict(r) for r in c.execute('SELECT * FROM quarters ORDER BY q')], 'creatives':[dict(r) for r in c.execute('SELECT * FROM creatives ORDER BY id')]}
def metrics(c): return run_engine('evaluate',rows(c))
def event(c,name,data): c.execute('INSERT INTO audit(event,payload) VALUES(?,?)',(name,json.dumps(data,sort_keys=True)))
