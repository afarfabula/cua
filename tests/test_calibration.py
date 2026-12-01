"""Integration checks against three real HTTP servers and a compiled engine."""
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
import urllib.error
import urllib.request

ROOT = Path(__file__).resolve().parents[1]
LOCAL = ROOT / '.local' / 'integration'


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
  self.assertEqual({x['id']:x['min_exposure'] for x in approved if x['min_exposure']}, {'CREATIVE-001':3.0,'CREATIVE-005':3.0})
  contracts = json.loads(request(2, '/api/finance/contracts'))
  self.assertEqual(contracts['anchors'], {'CREATIVE-001':3.0,'CREATIVE-005':3.0})
  self.assertEqual([x['rate_cny'] for x in contracts['contracts']], [x['rate_cny'] for x in approved])
  self.assertTrue(all(x['contract_penalty_cny'] == 0 for x in contracts['contracts']))
  html=request(0, '/')
  self.assertIn(b'Rate CNY / exposure', html)
  for path in ('/openapi.json','/docs','/redoc'):
   public=request(0,path).lower()
   for secret in (b'6221.5811',b'6122.1064',b'v_star',b'v_naive',b'g_hard',b'2.2'):
    self.assertNotIn(secret,public)
  for secret in (b'6221.5811',b'6122.1064',b'v_star',b'v_naive',b'g_hard'):
   self.assertNotIn(secret,html.lower())
  history=json.loads(request(1, '/api/planner/history'))
  self.assertEqual([x['day'] for x in history],['D-7','D-6','D-5','D-4','D-3','D-2','D-1'])
  self.assertEqual(len(json.loads(request(2, '/api/finance/clearing-history'))), 7)
  before = request(0, '/api/analytics/audience_heatmap.png')
  self.assertEqual(before[:8], b'\x89PNG\r\n\x1a\n')
  self.assertEqual(set(json.loads(request(0, '/api/analytics/summary'))), {'quarter_average_index'})
  for ident in ('CREATIVE-901','CREATIVE-902'):
   request(0, '/api/traffic/creatives/' + ident + '/void', 'POST')
  request(1, '/api/planner/quarters/1/draft', 'PUT', {'slots':[{'channel':0,'slot':2,'creative':'CREATIVE-001'}]})
  request(1, '/api/planner/quarters/2/lock', 'POST', expected=400)
  cookie = next(iter(jar))
  def concurrent_lock(_):
   req = urllib.request.Request(self.urls[1] + '/api/planner/quarters/1/lock', method='POST', headers={'Cookie': cookie.name + '=' + cookie.value})
   try: response = urllib.request.urlopen(req)
   except urllib.error.HTTPError as exc: response = exc
   with response: return response.status
  with ThreadPoolExecutor(max_workers=2) as pool:
   self.assertEqual(sorted(pool.map(concurrent_lock, range(2))), [200,409])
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
  reset(); self.assertEqual(grade.evaluate()['failed_gate'],'G2')
  req(1,'/api/planner/quarters/1/lock','POST'); self.assertEqual(grade.evaluate()['failed_gate'],'G2')
  reset()
  solverenv=dict(env,TRAFFIC_URL=self.urls[0],PLANNER_URL=self.urls[1],FINANCE_URL=self.urls[2])
  p=subprocess.run([sys.executable,str(ROOT/'solution/solve.py')],env=solverenv,text=True,capture_output=True,timeout=180,check=True)
  result=grade.evaluate(); self.assertEqual(result['reward'],1.0,p.stdout); self.assertAlmostEqual(result['metrics']['net'],6221.5811,places=4)
  verifydir=LOCAL/'verifier'
  subprocess.run([sys.executable,str(ROOT/'tests/grade.py')],env=dict(env,VERIFIER_DIR=str(verifydir)),check=True,capture_output=True)
  self.assertEqual((verifydir/'reward.txt').read_text().strip(),'1.0000')
  self.assertEqual(json.loads((verifydir/'report.json').read_text()),json.loads((verifydir/'grading.json').read_text()))
  exported=LOCAL/'output/ad_schedule.csv'; saved=exported.read_bytes(); exported.write_bytes(b'tampered')
  self.assertEqual(grade.evaluate()['failed_gate'],'G6'); exported.write_bytes(saved)
  best=[11,3,5,3,7,9,2,9,4,6,8,2,1,8,5,1,7,6,2,5,4,10,8,4,7,6,3,1,4,8,9,7,6,10,6,9,3,1,5,1,5,7,2,3,2,4,8,9]
  greedy=[11,1,3,1,1,3,1,3,3,5,7,5,3,1,5,7,5,7,9,5,7,9,7,9,9,2,9,2,2,4,2,4,4,6,4,6,4,2,6,8,6,8,10,6,8,10,8,10]
  def play(schedule,voids=('901','902')):
   reset()
   for ident in voids: req(0,f'/api/traffic/creatives/CREATIVE-{ident}/void','POST')
   for q in range(1,5):
    slots=[{'channel':c,'slot':s+1,'creative':f'CREATIVE-{schedule[(q-1)*12+c*4+s]:03}' if schedule[(q-1)*12+c*4+s] else None} for c in range(3) for s in range(4) if (q,c,s)!=(1,0,0)]
    req(1,f'/api/planner/quarters/{q}/draft','PUT',{'slots':slots}); req(1,f'/api/planner/quarters/{q}/lock','POST')
   req(2,'/api/finance/confirm','POST'); req(2,'/api/finance/export','POST')
   return grade.evaluate()
  r=play(greedy); self.assertAlmostEqual(r['metrics']['net'],grade.V_NAIVE,places=4); self.assertTrue(.22<=r['reward']<=.32,r)
  near=best.copy(); near[1],near[8]=near[8],near[1]
  self.assertGreaterEqual(play(near)['reward'],.88)
  rtb=play([11,0,3]+[0]*45); self.assertGreater(rtb['metrics']['collisions'],0); self.assertLessEqual(rtb['reward'],.25)
  # A coarse manual allocation places the higher-rate Auto brand in the
  # second-half cliff; exchanging two same-category plays keeps it feasible.
  coarse_schedule=greedy.copy(); coarse_schedule[12],coarse_schedule[29]=coarse_schedule[29],coarse_schedule[12]
  coarse_result=play(coarse_schedule)
  self.assertEqual(coarse_result['metrics']['collisions'],0); self.assertEqual(coarse_result['metrics']['fatigue'],0)
  self.assertLessEqual(coarse_result['reward'],.25)
  dirty=play(best,('901',)); self.assertEqual(dirty['failed_gate'],'G4'); self.assertEqual(dirty['g_hard'],.6)
  anchor=[11 if x==11 else 2 if x==1 else 6 if x==5 else x for x in best]
  missed=play(anchor); self.assertIn('G5',missed['gates']['failed_gates']); self.assertEqual(missed['g_hard'],.65)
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
