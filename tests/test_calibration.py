"""v0.3.0 scoring and live portal calibration checks."""
import hashlib
import importlib.util
import http.cookiejar
import json
from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import socket
import sqlite3
import subprocess
import sys
import time
import unittest
from unittest.mock import patch
import urllib.error
import urllib.request

ROOT = Path(__file__).resolve().parents[1]
LOCAL = ROOT / '.local' / 'integration'
ANCHORS = {'CREATIVE-001':4.2,'CREATIVE-005':4.2,'CREATIVE-008':3.6}
CHANNELS = ('CH-MAIN','CH-4K','CH-APP')
AFFINITY = ((.95,1.18,1.18,.86,1),(.85,1.22,1,.95,1.20),(1.24,.92,.80,1.22,1.02))
CATEGORIES = ('Beverage','Auto','Finance','Sportswear','Tech')
NOMINAL_MILP = [
 11,5,2,5,8,4,10,4,0,0,8,0,
 3,0,9,1,2,8,2,9,10,5,0,6,
 7,9,7,1,4,0,9,7,0,4,6,10,
 3,1,3,1,5,7,6,3,8,10,2,6,
]

def prior_neighbors(i):
 q,c,s=i//12,i%12//4,i%4
 return ([i-(1 if s else 9)] if s or q else [])+[q*12+4*d+s for d in range(c)]


def partial_qwen_style(audience,rates,affinity):
 """Book high-rate brands first, ranking slots at the channel-adjusted rate."""
 positions=sorted(range(1,48),key=audience.__getitem__)[7:]
 plan=[11]+[0]*47
 neighbors=[set() for _ in plan]
 for i in range(1,48):
  for j in prior_neighbors(i):
   neighbors[i].add(j)
   neighbors[j].add(i)
 for brand in sorted(range(1,11),key=lambda b:-rates[b-1]):
  category=(brand-1)//2
  candidates=sorted(positions,key=lambda i:-audience[i]*affinity[i%12//4][category])
  for i in candidates:
   if plan[i] or any(plan[j] and (plan[j]-1)//2==category for j in neighbors[i]):
    continue
   plan[i]=brand
   if plan.count(brand)==4:
    break
 return plan


class ScoringTests(unittest.TestCase):
 def test_calibration_curve(self):
  spec=importlib.util.spec_from_file_location('calibration_grade',ROOT/'tests/grade.py')
  grade=importlib.util.module_from_spec(spec); spec.loader.exec_module(grade)
  cases = (
   ('opus5-5 r10', 7373.024940, 0, 0, 1.0),
   ('imperfect opus', 6600, 0, 1, .4466),
   ('qwen4 r10', 5614.392302, 9, 6, .1453),
   ('lucky qwen4', 6000, 3, 2, .1971),
   ('affinity-swap', 4993.918516, 0, 0, .1655),
  )
  for name, net, collisions, fatigue, expected in cases:
   with self.subTest(name=name):
    metrics = {'net': net, 'collisions': collisions, 'fatigue': fatigue}
    reward, _, operations = grade.score(metrics, True, True, 1.0)
    self.assertEqual(reward, expected)
    self.assertEqual(operations, {
     'quarters_locked': True,
     'zero_collisions': collisions == 0,
     'zero_fatigue': fatigue == 0,
     'clean_creatives': True,
     'vip_exposure': True,
    })


class PortalTests(unittest.TestCase):
 @classmethod
 def setUpClass(cls):
  LOCAL.mkdir(parents=True, exist_ok=True)
  cls.db = LOCAL / 'ad.db'
  for p in LOCAL.glob('ad.db*'): p.unlink()
  cls.key = LOCAL / 'session.key'
  cls.key.write_text('integration-test-secret', encoding='utf-8')
  cls.engine = LOCAL / ('ad_engine.exe' if os.name == 'nt' else 'ad_engine')
  subprocess.run(['gcc', '-std=c99', '-O2', '-Wall', '-Wextra', '-Werror', '-s', str(ROOT / 'environment/engine/ad_engine.c'), '-o', str(cls.engine), '-lm'], check=True)
  env = dict(os.environ, AD_DB_PATH=str(cls.db), AD_ENGINE_BIN=str(cls.engine), AD_KEY_PATH=str(cls.key), AD_OUTPUT_PATH=str(LOCAL / 'output'))
  subprocess.run([sys.executable, str(ROOT / 'environment/seed/init_db.py')], env=env, check=True)
  cls.baseline=LOCAL/'baseline.db'
  for path in LOCAL.glob('baseline.db*'): path.unlink()
  subprocess.run([sys.executable,str(ROOT/'environment/seed/init_db.py')],env=dict(env,AD_DB_PATH=str(cls.baseline)),check=True)
  cls.old_baseline=os.environ.get('AD_BASELINE_DB'); os.environ['AD_BASELINE_DB']=str(cls.baseline)
  cls.servers, cls.urls = [], []
  try:
   for module in ('traffic_desk', 'planner_desk', 'finance_desk'):
    with socket.socket() as sock:
     sock.bind(('127.0.0.1', 0)); port = sock.getsockname()[1]
    proc = subprocess.Popen([sys.executable, '-m', 'uvicorn', module + ':app', '--host', '127.0.0.1', '--port', str(port)], cwd=ROOT / 'environment/services', env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    cls.servers.append(proc); cls.urls.append('http://127.0.0.1:' + str(port))
   for url in cls.urls:
    for _ in range(100):
     try:
      urllib.request.urlopen(url + '/health', timeout=.3).close(); break
     except OSError: time.sleep(.1)
    else: raise RuntimeError('server did not start: ' + url)
  except Exception:
   cls.tearDownClass(); raise

 @classmethod
 def tearDownClass(cls):
  for p in getattr(cls, 'servers', []): p.terminate()
  for p in getattr(cls, 'servers', []): p.wait(timeout=10)
  if getattr(cls,'old_baseline',None) is None: os.environ.pop('AD_BASELINE_DB',None)
  else: os.environ['AD_BASELINE_DB']=cls.old_baseline

 def test_live_portals(self):
  jar = http.cookiejar.CookieJar()
  opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))
  def request(port, path, method='GET', data=None, expected=200):
   body = json.dumps(data).encode() if data is not None else None
   req = urllib.request.Request(self.urls[port] + path, data=body, method=method, headers={'Content-Type':'application/json'})
   try: response = opener.open(req)
   except urllib.error.HTTPError as exc: response = exc
   with response:
    payload = response.read()
    self.assertEqual(response.status, expected, payload)
    return payload
  request(0, '/api/traffic/creatives', expected=401)
  request(0, '/api/login', 'POST', {'username':'ad_ops','password':'AdOps!2026'})
  terms = json.loads(request(0, '/api/traffic/creatives'))
  approved = [x for x in terms if 1 <= x['brand'] <= 10 and x['status'] == 'APPROVED']
  self.assertEqual([x['rate_cny'] for x in approved], [145,132,142,128,139,125,136,124,133,122])
  self.assertEqual([x['category'] for x in approved], [x for x in ['Beverage','Auto','Finance','Sportswear','Tech'] for _ in range(2)])
  self.assertEqual({x['id']:x['min_exposure'] for x in approved if x['min_exposure']}, ANCHORS)
  self.assertEqual([x['max_plays'] for x in approved], [4]*10)
  contracts = json.loads(request(2, '/api/finance/contracts'))
  self.assertEqual(contracts['anchors'], ANCHORS)
  self.assertEqual([x['max_plays'] for x in contracts['contracts']], [4]*10)
  self.assertTrue(all('affinity' not in key for x in contracts['contracts'] for key in x))
  self.assertEqual([x['rate_cny'] for x in contracts['contracts']], [x['rate_cny'] for x in approved])
  self.assertTrue(all(x['contract_penalty_cny'] == 0 for x in contracts['contracts']))
  html=request(0, '/')
  self.assertIn(b'Rate CNY / exposure', html)
  self.assertIn(b'Max direct plays', html)
  for path in ('/openapi.json','/docs','/redoc'):
   public=request(0,path).lower()
   for secret in (b'7373.02494',b'4629.242399',b'v_star',b'v_naive',b'g_hard',b'2.2'):
    self.assertNotIn(secret,public)
  for secret in (b'7373.02494',b'4629.242399',b'v_star',b'v_naive',b'g_hard'):
   self.assertNotIn(secret,html.lower())
  archive=request(0, '/api/traffic/archives')
  self.assertEqual(archive,request(1, '/api/planner/history'))
  self.assertEqual(archive,request(2, '/api/finance/clearing-history'))
  history=json.loads(archive)
  self.assertEqual([x['day'] for x in history],['D-7','D-6','D-5','D-4','D-3','D-2','D-1'])
  self.assert_history(history,approved)
  before = request(0, '/api/analytics/audience_heatmap.png')
  self.assertEqual(before[:8], b'\x89PNG\r\n\x1a\n')
  self.assertEqual(set(json.loads(request(0, '/api/analytics/summary'))), {'quarter_average_index'})
  for ident in ('CREATIVE-901','CREATIVE-902'):
   request(0, '/api/traffic/creatives/' + ident + '/void', 'POST')
  four=[{'channel':ch,'slot':s,'creative':'CREATIVE-001'} for ch,s in [(0,2),(0,3),(0,4),(1,1)]]
  fifth={'channel':1,'slot':2,'creative':'CREATIVE-001'}
  request(1, '/api/planner/quarters/1/draft', 'PUT', {'slots':four+[fifth]}, expected=400)
  self.assertIsNone(json.loads(request(1,'/api/planner/quarters'))['slots'][1]['creative'])
  request(1, '/api/planner/quarters/1/draft', 'PUT', {'slots':four})
  request(1, '/api/planner/quarters/2/lock', 'POST', expected=400)
  cookie = next(iter(jar))
  def concurrent_lock(_):
   req = urllib.request.Request(self.urls[1] + '/api/planner/quarters/1/lock', method='POST', headers={'Cookie': cookie.name + '=' + cookie.value})
   try: response = urllib.request.urlopen(req)
   except urllib.error.HTTPError as exc: response = exc
   with response: return response.status
  with ThreadPoolExecutor(max_workers=2) as pool:
   self.assertEqual(sorted(pool.map(concurrent_lock, range(2))), [200,409])
  request(1, '/api/planner/quarters/2/draft', 'PUT', {'slots':[fifth]}, expected=400)
  for q in range(2,5): request(1, f'/api/planner/quarters/{q}/lock', 'POST')
  request(1, '/api/planner/quarters/1/lock', 'POST', expected=409)
  request(2, '/api/finance/settlement/confirm', 'POST')
  request(2, '/api/finance/settlement/export', 'POST')
  self.assertTrue((LOCAL / 'output/ad_schedule.csv').is_file())
  self.assertTrue((LOCAL / 'output/revenue_summary.json').is_file())
  self.assertEqual(hashlib.sha256(before).digest(), hashlib.sha256(request(0, '/api/analytics/audience_heatmap.png')).digest())
  with sqlite3.connect(self.db) as c:
   with self.assertRaises(sqlite3.IntegrityError): c.execute('DELETE FROM audit')
   c.row_factory=sqlite3.Row
   spec=importlib.util.spec_from_file_location('ad_grade',ROOT/'tests/grade.py')
   grade=importlib.util.module_from_spec(spec); spec.loader.exec_module(grade)
   grade.ENGINE=str(self.engine)
   slots=[dict(x) for x in c.execute('SELECT * FROM slots ORDER BY q,channel,slot')]
   quarters=[dict(x) for x in c.execute('SELECT * FROM quarters ORDER BY q')]
   self.assertTrue(grade.audit_replays(c,slots,quarters))
   slots[1]['creative']='CREATIVE-002'
   self.assertFalse(grade.audit_replays(c,slots,quarters))
   self.assertEqual([x[0] for x in c.execute("SELECT status FROM creatives WHERE id IN ('CREATIVE-901','CREATIVE-902') ORDER BY id")],['VOIDED','VOIDED'])

 def assert_history(self,history,approved):
  terms={x['id']:x for x in approved}
  for match,channel,expected in zip(history[:3],CHANNELS,AFFINITY):
   self.assertEqual(match['settlement']['penalty'],0)
   self.assertEqual({x['channel'] for x in match['airings']},{channel})
   self.assertEqual({terms[x['creative']]['category'] for x in match['airings']},set(CATEGORIES))
   for x in match['airings']:
    contract=terms[x['creative']]
    self.assertAlmostEqual(x['gross_cny']/(x['effective_exposure']*contract['rate_cny']),expected[CATEGORIES.index(contract['category'])])
  reach=history[3]
  self.assertEqual((reach['settlement']['collisions'],reach['settlement']['fatigue']),(0,2))
  weights=dict(zip(CHANNELS,(14,10,7)))
  for brand,total,last_charge,last_exposure in [(1,48,0,1.27),(3,49,0,1.60),
                                             (5,52,110,1.53*.72),(9,56,110,1.56*.72)]:
   airings=[x for x in reach['airings'] if x['creative']==f'CREATIVE-{brand:03}']
   self.assertEqual(sum(weights[x['channel']] for x in airings),total)
   self.assertEqual([x['deduction_cny'] for x in airings],[0,0,0,last_charge])
   self.assertAlmostEqual(airings[-1]['effective_exposure'],last_exposure)
  repeat=history[4]['airings']
  self.assertEqual(
   [(x['creative'],x['quarter'],x['channel'],x['slot'],x['deduction_cny']) for x in repeat],
   [('CREATIVE-003',1,'CH-MAIN',2,0),('CREATIVE-007',1,'CH-APP',1,0),
    ('CREATIVE-003',2,'CH-4K',2,0),('CREATIVE-007',2,'CH-APP',3,65),
    ('CREATIVE-007',4,'CH-APP',3,0)])
  self.assertAlmostEqual(repeat[3]['effective_exposure'],.85*.85)
  self.assertAlmostEqual(repeat[4]['effective_exposure'],1.18)
  lanes={}
  for match,expected_count,expected_penalty in zip(history[-2:],(6,7),(0,250)):
   winners=[x for x in match['airings'] if x['source']=='AUTO-RTB']
   self.assertEqual(len(winners),expected_count)
   self.assertEqual([{k:x[k] for k in ('quarter','channel','slot')} for x in winners],match['open_slots'])
   self.assertEqual(match['settlement']['penalty'],expected_penalty)
   for x in winners:
    c,s=CHANNELS.index(x['channel']),x['slot']-1
    category=(c+s)%5
    self.assertEqual(x['creative'],f'CREATIVE-{2*category+2:03}')
    lanes.setdefault((c,s),[]).append(x['quarter'])
    gross=x['effective_exposure']*terms[x['creative']]['rate_cny']*AFFINITY[c][category]*.55
    self.assertAlmostEqual(x['gross_cny'],gross,places=6)
  self.assertEqual(lanes.keys(),{(c,s) for c in range(3) for s in range(4)})
  self.assertEqual([(lane,quarters) for lane,quarters in lanes.items() if len(quarters)>1],
                   [((1,1),[2,4])])
  mixed=history[-1]
  preceding=mixed['airings'][:-2]
  rival,remnant=mixed['airings'][-2:]
  self.assertTrue(all(x['deduction_cny']==0 for x in preceding))
  self.assertEqual((rival['source'],rival['creative'],rival['quarter'],rival['channel'],rival['slot']),
                   ('DRAFT','CREATIVE-005',4,'CH-MAIN',2))
  self.assertEqual((remnant['source'],remnant['creative'],remnant['quarter'],remnant['channel'],remnant['slot']),
                   ('AUTO-RTB','CREATIVE-006',4,'CH-4K',2))
  prior_reach=sum(weights[x['channel']] for x in preceding if x['creative']==remnant['creative'])
  self.assertEqual(prior_reach,41)
  self.assertEqual((mixed['settlement']['collisions'],mixed['settlement']['fatigue']),(1,1))
  self.assertEqual(remnant['deduction_cny'],110+140)
  self.assertAlmostEqual(remnant['effective_exposure'],1.21*.72)

 def test_zz_calibration_fixtures(self):
  env=dict(os.environ,AD_DB_PATH=str(self.db),AD_ENGINE_BIN=str(self.engine),AD_OUTPUT_PATH=str(LOCAL/'output'))
  spec=importlib.util.spec_from_file_location('fixture_grade',ROOT/'tests/grade.py')
  grade=importlib.util.module_from_spec(spec); spec.loader.exec_module(grade)
  grade.DB=self.db; grade.ENGINE=str(self.engine); grade.OUT=LOCAL/'output'
  jar=http.cookiejar.CookieJar(); opener=urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))
  def req(port,path,method='GET',data=None):
   request=urllib.request.Request(self.urls[port]+path,method=method,data=None if data is None else json.dumps(data).encode(),headers={'Content-Type':'application/json'})
   with opener.open(request) as response: return response.read()
  def reset():
   import uuid
   fresh=LOCAL/(uuid.uuid4().hex+'.db')
   subprocess.run([sys.executable,str(ROOT/'environment/seed/init_db.py')],env=dict(env,AD_DB_PATH=str(fresh)),check=True)
   source=sqlite3.connect(fresh); target=sqlite3.connect(self.db)
   source.backup(target); source.close(); target.close()
   req(0,'/api/login','POST',{'username':'ad_ops','password':'AdOps!2026'})
  reset()
  nop=grade.evaluate()
  self.assertEqual((nop['failed_gate'],nop['reward']),('G2',0.0))
  req(1,'/api/planner/quarters/1/lock','POST'); self.assertEqual(grade.evaluate()['failed_gate'],'G2')
  reset()
  solverenv=dict(env,TRAFFIC_URL=self.urls[0],PLANNER_URL=self.urls[1],FINANCE_URL=self.urls[2])
  p=subprocess.run([sys.executable,str(ROOT/'solution/solve.py')],env=solverenv,text=True,capture_output=True,timeout=180,check=True)
  result=grade.evaluate(); self.assertEqual(result['reward'],1.0,p.stdout); self.assertEqual(result['metrics']['net'],grade.V_STAR)
  self.assertEqual(json.loads(p.stdout)['predicted_net'],grade.V_STAR)
  self.assertEqual(result['task_version'],'0.3.0')
  self.assertEqual((result['metrics']['collisions'],result['metrics']['fatigue']),(0,0))
  self.assertIsNone(result['failed_gate'])
  for metric, count, expected_u in (('collisions',1,70.0),('fatigue',1,85.0),('fatigue',2,70.0)):
   with self.subTest(metric=metric,count=count):
    with patch.object(grade.common,'run_engine',return_value=dict(result['metrics'],**{metric:count})):
     self.assertAlmostEqual(grade.evaluate()['scores']['u_econ'],expected_u)
  with sqlite3.connect(self.db) as c:
   self.assertEqual(c.execute("SELECT COUNT(*) FROM slots WHERE source='AUTO-RTB'").fetchone()[0],7)
  verifydir=LOCAL/'verifier'
  subprocess.run([sys.executable,str(ROOT/'tests/grade.py')],env=dict(env,VERIFIER_DIR=str(verifydir)),check=True,capture_output=True)
  self.assertEqual((verifydir/'reward.txt').read_text().strip(),'1.0000')
  self.assertEqual(json.loads((verifydir/'report.json').read_text()),json.loads((verifydir/'grading.json').read_text()))
  exported=LOCAL/'output/ad_schedule.csv'; saved=exported.read_bytes(); exported.write_bytes(b'tampered')
  self.assertEqual(grade.evaluate()['failed_gate'],'G6'); exported.write_bytes(saved)
  sys.path.insert(0,str(ROOT/'solution'))
  from solve import OPTIMAL_SCHEDULE, clearing_rates, read_chart
  from PIL import Image
  best=list(OPTIMAL_SCHEDULE)
  def play(schedule,voids=('901','902'),confirm=True):
   reset()
   for ident in voids: req(0,f'/api/traffic/creatives/CREATIVE-{ident}/void','POST')
   for q in range(1,5):
    slots=[{'channel':c,'slot':s+1,'creative':f'CREATIVE-{schedule[(q-1)*12+c*4+s]:03}' if schedule[(q-1)*12+c*4+s] else None} for c in range(3) for s in range(4) if (q,c,s)!=(1,0,0)]
    req(1,f'/api/planner/quarters/{q}/draft','PUT',{'slots':slots}); req(1,f'/api/planner/quarters/{q}/lock','POST')
   if confirm:
    req(2,'/api/finance/confirm','POST'); req(2,'/api/finance/export','POST')
   return grade.evaluate()
  rates=[145,132,142,128,139,125,136,124,133,122]
  with Image.open(ROOT/'environment/services/audience_heatmap.png') as img: audience=read_chart(img)
  direct=[i for i in range(1,48) if NOMINAL_MILP[i]]
  self.assertEqual(set(range(1,48))-set(direct),set(sorted(range(1,48),key=audience.__getitem__)[:7]))
  self.assertEqual([NOMINAL_MILP.count(b) for b in range(1,11)],[4]*10)
  self.assertAlmostEqual(sum(audience[i]*rates[NOMINAL_MILP[i]-1] for i in direct),6474.07)
  for i in direct:
   self.assertFalse(any(NOMINAL_MILP[j] in range(1,11) and (NOMINAL_MILP[j]-1)//2==(NOMINAL_MILP[i]-1)//2 for j in prior_neighbors(i)))
  r=play(NOMINAL_MILP)
  self.assertEqual(r['metrics']['net'],grade.V_NAIVE)
  self.assertEqual(r['reward'],.0900)
  self.assertIsNone(r['failed_gate'])
  terms=json.loads(req(2,'/api/finance/contracts'))['contracts']
  affinity,_,_=clearing_rates(json.loads(req(2,'/api/finance/clearing-history')),terms)
  partial=play(partial_qwen_style(audience,rates,affinity))
  self.assertIsNone(partial['failed_gate'])
  self.assertLessEqual(partial['reward'],.30,partial)
  self.assertEqual(partial['reward'],.0900)
  near=best.copy()
  for i,j in ((2,5),(2,29),(27,42),(40,46)):
   near[i],near[j]=near[j],near[i]
  near_result=play(near)
  self.assertIsNone(near_result['failed_gate'])
  self.assertEqual((near_result['metrics']['collisions'],near_result['metrics']['fatigue']),(0,0))
  self.assertEqual(near_result['reward'],.8826)
  rtb=play([11,0,3]+[0]*45); self.assertGreater(rtb['metrics']['collisions'],0); self.assertLessEqual(rtb['reward'],.20)
  self.assertEqual(rtb['reward'],.0390)
  # A quarter-level rate card books each brand as a block by quarter average.
  averages=json.loads(req(0,'/api/analytics/summary'))['quarter_average_index']
  positions=sorted(range(1,48),key=lambda i:-averages[i//12])[:40]
  brands=sorted(range(1,11),key=lambda b:-rates[b-1])
  coarse=[11]+[0]*47
  for i,b in zip(positions,[b for b in brands for _ in range(4)]): coarse[i]=b
  coarse_result=play(coarse)
  self.assertLessEqual(coarse_result['reward'],.20)
  self.assertEqual(coarse_result['reward'],.0900)
  self.assertIsNone(coarse_result['failed_gate'])
  self.assertEqual(play(best,confirm=False)['failed_gate'],'G3')
  dirty=play(best,('901',)); self.assertEqual(dirty['failed_gate'],'G4'); self.assertEqual(dirty['g_hard'],.6)
  anchor=[0 if x==8 else x for x in best]
  missed=play(anchor); self.assertIn('G5',missed['gates']['failed_gates']); self.assertEqual(missed['g_hard'],.65)
  reset()
  with sqlite3.connect(self.db) as c:
   c.execute("UPDATE slots SET creative='CREATIVE-001' WHERE q=1 AND (channel=1 OR channel=0 AND slot=2)")
  with self.assertRaises(urllib.error.HTTPError) as rejected:
   req(1,'/api/planner/quarters/1/lock','POST')
  self.assertEqual(rejected.exception.code,400)
  self.assertEqual(grade.evaluate()['failed_gate'],'G2')
  reset()
  req(1,'/api/planner/quarters/1/lock','POST')
  with sqlite3.connect(self.db) as c:
   c.execute('DROP TRIGGER audit_delete'); c.execute('DELETE FROM audit')
  self.assertEqual(grade.evaluate()['failed_gate'],'G1')
  reset()
  with sqlite3.connect(self.db) as c:
   c.execute('DROP TRIGGER locked_slot_update'); c.execute("UPDATE slots SET creative=NULL WHERE protected=1")
  self.assertEqual(grade.evaluate()['failed_gate'],'G1')


if __name__ == '__main__': unittest.main()
