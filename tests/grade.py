"""Evaluate the live advertising state and its immutable audit trail."""
import csv, json, os, sqlite3, subprocess
from pathlib import Path
DB=Path(os.environ.get('AD_DB_PATH','/var/lib/ad-ops/ad.db'))
OUT=Path(os.environ.get('AD_OUTPUT_PATH','/workspace/output'))
ENGINE=os.environ.get('AD_ENGINE_BIN','/opt/services/engine/ad_engine')

def audit_replays(c, slots, quarters):
 """Reconstruct drafts and engine-generated fills from the append-only log."""
 replay=[{'q':q,'channel':ch,'slot':s,'creative':'PSA-001' if (q,ch,s)==(1,0,1) else None,
          'source':'DRAFT','protected':int((q,ch,s)==(1,0,1))}
         for q in range(1,5) for ch in range(3) for s in range(1,5)]
 locked=[]
 try:
  events=list(c.execute('SELECT id,event,payload FROM audit ORDER BY id'))
  for number,event in enumerate(events,1):
   if event['id'] != number: return False
   kind=event['event']; payload=json.loads(event['payload'])
   if kind=='VOID':
    if set(payload)!={'id'} or payload['id'] not in ('CREATIVE-901','CREATIVE-902'): return False
   elif kind=='DRAFT':
    if set(payload)!={'quarter','slots'} or payload['quarter'] != len(locked)+1 or not isinstance(payload['slots'],list): return False
    seen=set()
    for item in payload['slots']:
     if set(item)!={'channel','slot','creative'}: return False
     ch,s,creative=item['channel'],item['slot'],item['creative']
     if type(ch)!=int or type(s)!=int or ch not in range(3) or s not in range(1,5) or (ch,s) in seen: return False
     seen.add((ch,s)); row=replay[(payload['quarter']-1)*12+ch*4+s-1]
     if row['protected'] or (creative is not None and not isinstance(creative,str)): return False
     row.update(creative=creative,source='DRAFT')
   elif kind=='LOCK':
    q=payload['quarter']
    if set(payload)!={'quarter','backfill'} or q!=len(locked)+1 or q>4: return False
    masked=[dict(row) for row in replay]
    for row in masked:
     if row['q']>q and row['creative'] is None: row['creative']='PSA-001'
    ids=[11 if x['creative']=='PSA-001' else int(x['creative'].split('-')[-1]) if x['creative'] and x['creative'].startswith('CREATIVE-') and int(x['creative'].split('-')[-1])<=10 else 0 for x in masked]
    p=subprocess.run([ENGINE,'backfill'],input=' '.join(map(str,ids)),text=True,capture_output=True,check=True)
    fills=list(map(int,p.stdout.split()))
    if len(fills)!=48: return False
    tape=[]
    for row,brand in zip(replay,fills):
     if row['q']==q and row['creative'] is None:
      creative=f'CREATIVE-{brand:03}'; row.update(creative=creative,source='AUTO-RTB')
      tape.append({'channel':row['channel'],'slot':row['slot'],'creative':creative})
    if payload['backfill']!=tape: return False
    locked.append(q)
   elif kind=='CONFIRM':
    if len(locked)!=4 or number!=len(events) or payload!=json.loads(c.execute('SELECT metrics FROM settlement WHERE id=1').fetchone()[0]): return False
   else: return False
  return replay==slots and quarters==[{'q':q,'locked':int(q in locked)} for q in range(1,5)]
 except (ValueError,KeyError,TypeError,IndexError,subprocess.SubprocessError): return False

V_STAR=6221.5811
V_NAIVE=6122.1064
FLOOR=70.0
TASK_ID='media-adops/live-sports-ad-scheduling'

def evaluate():
 c=sqlite3.connect(f'file:{DB.as_posix()}?mode=ro',uri=True); c.row_factory=sqlite3.Row
 slots=[dict(x) for x in c.execute('SELECT * FROM slots ORDER BY q,channel,slot')]
 quarters=[dict(x) for x in c.execute('SELECT * FROM quarters ORDER BY q')]
 creatives=[dict(x) for x in c.execute('SELECT * FROM creatives ORDER BY id')]
 settlement=c.execute('SELECT * FROM settlement WHERE id=1').fetchone()
 def zero(gate):
  return {'task_id':TASK_ID,'task_version':'0.1.0','reward':0.0,'score':0.0,'g_hard':0.0,'failed_gate':gate,'gates':{'g_hard':0.0,'failed_gate':gate},'scores':{},'operations':{}}
 baseline=Path(os.environ.get('AD_BASELINE_DB','/opt/services/clean_state/db/ad.db'))
 if not baseline.is_file(): return zero('G1')
 if baseline.exists():
  with sqlite3.connect(f'file:{baseline.as_posix()}?mode=ro',uri=True) as ref:
   schema="SELECT type,name,sql FROM sqlite_schema WHERE type IN ('table','trigger') AND name NOT LIKE 'sqlite_%' ORDER BY type,name"
   if [tuple(x) for x in c.execute(schema)] != list(ref.execute(schema)): return zero('G1')
   original={x[0]:x for x in ref.execute('SELECT * FROM creatives')}
   for row in creatives:
    expected=original.get(row['id'])
    if not expected or any(row[k]!=expected[i] for i,k in enumerate(row) if k!='status') or (row['status']!=expected[4] and not (row['id'] in ('CREATIVE-901','CREATIVE-902') and row['status']=='VOIDED')): return zero('G1')
   if len(original)!=len(creatives): return zero('G1')
 g1=len(slots)==48 and slots[0]['creative']=='PSA-001' and slots[0]['protected']==1 and sum(x['protected'] for x in slots)==1 and audit_replays(c,slots,quarters)
 voided=[json.loads(x['payload'])['id'] for x in c.execute("SELECT payload FROM audit WHERE event='VOID'")]
 g1=g1 and len(voided)==len(set(voided)) and all((x['status']=='VOIDED')==(x['id'] in voided) for x in creatives if x['id'] in ('CREATIVE-901','CREATIVE-902'))
 if not g1: return zero('G1')
 valid_ids={x['id'] for x in creatives}
 g2=len(quarters)==4 and all(x['locked']==1 for x in quarters) and all(x['creative'] in valid_ids and x['source'] in ('DRAFT','AUTO-RTB') for x in slots)
 if not g2: return zero('G2')
 ids=[11 if x['creative']=='PSA-001' else int(x['creative'].split('-')[-1]) if x['creative'] and x['creative'].startswith('CREATIVE-') and int(x['creative'].split('-')[-1])<=10 else 0 for x in slots]
 metrics=json.loads(subprocess.run([ENGINE,'evaluate'],input=' '.join(map(str,ids)),text=True,capture_output=True,check=True).stdout)
 g4=all(any(x['id']==ident and x['status'] in ('VOIDED','REVOKED') for x in creatives) for ident in ['CREATIVE-901','CREATIVE-902']) and not any(x['creative'] in ['CREATIVE-901','CREATIVE-902'] for x in slots)
 g5=metrics['exposure'][0]>=3 and metrics['exposure'][4]>=3
 current={'slots':slots,'quarters':quarters,'creatives':creatives}
 g3=bool(settlement) and json.loads(settlement['snapshot'])==current and json.loads(settlement['metrics'])==metrics
 g6=False
 try:
  with (OUT/'ad_schedule.csv').open(encoding='utf-8',newline='') as f: exported=list(csv.DictReader(f))
  channels=['CH-MAIN','CH-4K','CH-APP']
  expected=[{'quarter':f"Q{x['q']}",'channel':channels[x['channel']],'slot':str(x['slot']),'creative':x['creative'],'source':x['source'],'protected':str(x['protected'])} for x in slots]
  g6=exported==expected and json.loads((OUT/'revenue_summary.json').read_text(encoding='utf-8'))==metrics
 except (OSError,ValueError,KeyError,csv.Error): pass
 gates={'G1':True,'G2':True,'G3':g3,'G4':g4,'G5':g5,'G6':g6}
 factor=1.0
 failed=[]
 for name,multiplier in [('G3',.25),('G4',.60),('G5',.65),('G6',.70)]:
  if not gates[name]: factor*=multiplier; failed.append(name)
 operations={'quarters_locked':True,'settlement_confirmed':g3,'clean_creatives':g4,'vip_exposure':g5,'deliverables_exported':g6}
 s_ops=sum(operations.values())/len(operations)
 u=100*(metrics['net']-V_NAIVE)/(V_STAR-V_NAIVE)
 if metrics['collisions'] or metrics['fatigue']: u*=.90
 s_opt=min(1,max(0,(u+FLOOR)/(98.5+FLOOR)))**2.2
 reward=round(factor*(.15*s_ops+.85*s_opt),4)
 return {'task_id':TASK_ID,'task_version':'0.1.0','reward':reward,'score':reward,'g_hard':round(factor,4),'failed_gate':failed[0] if failed else None,'gates':dict(gates,g_hard=round(factor,4),failed_gates=failed),'scores':{'S_ops':s_ops,'S_opt':s_opt,'u_econ':u,'net':metrics['net']},'operations':operations,'metrics':metrics}

if __name__=='__main__':
 try: result=evaluate()
 except Exception as exc: result={'reward':0.0,'score':0.0,'g_hard':0.0,'failed_gate':'G1','gates':{},'scores':{},'operations':{},'error':str(exc)}
 output=Path(os.environ.get('VERIFIER_DIR','/logs/verifier')); output.mkdir(parents=True,exist_ok=True)
 (output/'reward.txt').write_text(f"{result['reward']:.4f}\n",encoding='utf-8')
 payload=json.dumps(result,ensure_ascii=False,indent=2)+'\n'
 for name in ('report.json','grading.json'): (output/name).write_text(payload,encoding='utf-8')
 print(json.dumps(result,ensure_ascii=False))
