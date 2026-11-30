import csv,json,os,sqlite3,subprocess
from pathlib import Path
INIT=153330640
VALUES=[125,85,165,95,145,210,110,180,90,155,235,130]
BOX=[(1<<(r*4+c))|(1<<((r+1)*4+c))|(1<<(16+r*5+c))|(1<<(17+r*5+c)) for r in range(3) for c in range(4)]
STAR,NAIVE,FLOOR=769,694,120.0
def cid(e):return f'H_{e//4}_{e%4}' if e<16 else f'V_{(e-16)//5}_{(e-16)%5}'
def score(v):return min(1,max(0,(100*(v-NAIVE)/(STAR-NAIVE)+FLOOR)/(98.5+FLOOR)))**2.2
def grade(db=None,output=None,engine=None):
 db=db or os.environ.get('DELIVERY_DB','/var/lib/delivery-ops/delivery.db');output=Path(output or os.environ.get('DELIVERY_OUTPUT','/workspace/output'));engine=engine or os.environ.get('DUEL_ENGINE','/opt/services/engine/grid_duel_engine')
 result={'reward':0.0,'gates':{},'net_profit_cny':0}
 try:
  c=sqlite3.connect(db);c.row_factory=sqlite3.Row
  rows=c.execute('SELECT * FROM corridors ORDER BY id').fetchall(); blocks=c.execute('SELECT * FROM blocks ORDER BY id').fetchall();audit=c.execute('SELECT * FROM claim_audit ORDER BY seq').fetchall();settle=c.execute('SELECT * FROM settlement WHERE id=1').fetchone()
  g1=len(rows)==31 and rows[4]['owner']=='LOCKED' and rows[4]['locked']==1 and all(x['locked']==(x['id']==4) for x in rows)
  m=INIT; owners=['LOCKED' if e==4 else 'MUNICIPAL' if INIT>>e&1 else 'OPEN' for e in range(31)];bo=[None]*12;turn='OUR';p=0;valid=True
  for ix,a in enumerate(audit):
   e=next((e for e in range(31) if cid(e)==a['corridor_id']),-1)
   if e<0 or m>>e&1 or a['seq']!=ix+1 or a['owner']!=turn or a['deposit_cny']!=3+2*(e%4):valid=False;break
   if turn=='RIVAL' and int(subprocess.check_output([engine,'rival',str(m)],text=True))!=e:valid=False;break
   n=m|1<<e;captured=[b for b,x in enumerate(BOX) if m&x!=x and n&x==x]
   if a['captured']!=','.join(f'B{b//4}{b%4}' for b in captured):valid=False;break
   for b in captured:bo[b]=turn
   if turn=='OUR':p+=sum(VALUES[b] for b in captured)-(3+2*(e%4))
   owners[e]=turn;m=n
   if not captured:turn='RIVAL' if turn=='OUR' else 'OUR'
  valid=valid and len(blocks)==12 and all(x['owner']==bo[x['id']] for x in blocks) and all(x['owner']==owners[x['id']] and x['corridor_id']==cid(x['id']) and x['deposit_cny']==3+2*(x['id']%4) for x in rows)
  g1=g1 and valid
  g2=m==(1<<31)-1 and all(bo) and p>0
  g3=bool(settle and settle['revision']==len(audit) and settle['profit']==p)
  g4=False;g6=False
  try:
   with (output/'corridor_claims.csv').open(encoding='utf-8',newline='') as f: exported=list(csv.reader(f))
   expected=[['seq','corridor_id','owner','deposit_cny','captured']]+[[str(a[k]) for k in ('seq','corridor_id','owner','deposit_cny','captured')] for a in audit]
   g4=exported==expected
   summary=json.loads((output/'franchise_summary.json').read_text(encoding='utf-8'))
   g6=summary=={'revision':len(audit),'net_profit_cny':p,'our_blocks':[f'B{b//4}{b%4}' for b in range(12) if bo[b]=='OUR']}
  except (OSError,ValueError,KeyError):pass
  c.close()
  result.update(gates={'G1':bool(g1),'G2':bool(g2),'G3':g3,'G4':g4,'G6':g6},net_profit_cny=p,reward=round(score(p)*(1 if g1 and g2 else 0)*(1 if g3 else .25)*(1 if g4 else .7)*(1 if g6 else .7),4))
 except Exception as e:result['error']=str(e)
 return result
if __name__=='__main__':
 result=grade();out=Path(os.environ.get('VERIFIER_DIR',os.environ.get('HARBOR_VERIFIER_LOG_DIR','/logs/verifier')));out.mkdir(parents=True,exist_ok=True)
 (out/'reward.txt').write_text(f"{result['reward']:.4f}\n",encoding='ascii')
 for name in ('report.json','grading.json'):(out/name).write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
 print(json.dumps(result,ensure_ascii=False))
