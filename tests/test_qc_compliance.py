import os, sqlite3, subprocess, sys, tempfile, unittest
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
class CoreTests(unittest.TestCase):
 def test_engine_compiles(self):
  with tempfile.TemporaryDirectory() as tmp:
   exe=Path(tmp)/'engine.exe'
   subprocess.run(['gcc','-std=c99','-O2','-Wall','-Wextra','-Werror','-s',str(ROOT/'environment/engine/ad_engine.c'),'-o',str(exe),'-lm'],check=True)
   p=subprocess.run([str(exe),'evaluate'],input=' '.join(['0']*48),text=True,capture_output=True,check=True)
   self.assertIn('"collisions":0',p.stdout)
 def test_immutable_slots_and_audit(self):
  with tempfile.TemporaryDirectory() as tmp:
   env=dict(os.environ,AD_DB_PATH=str(Path(tmp)/'test.db'))
   subprocess.run([sys.executable,str(ROOT/'environment/seed/init_db.py')],env=env,check=True)
   c=sqlite3.connect(env['AD_DB_PATH']); self.assertEqual(c.execute('select count(*) from slots').fetchone()[0],48)
   with self.assertRaises(sqlite3.IntegrityError): c.execute("update slots set creative=NULL where protected=1")
   with self.assertRaises(sqlite3.IntegrityError): c.execute("insert or replace into slots(q,channel,slot,creative) values(1,0,1,NULL)")
   with self.assertRaises(sqlite3.IntegrityError): c.execute('update quarters set locked=1 where q=2')
   c.execute('update quarters set locked=1 where q=1')
   with self.assertRaises(sqlite3.IntegrityError): c.execute('update slots set creative=NULL where q=1 and protected=0')
   with self.assertRaises(sqlite3.IntegrityError): c.execute("insert or replace into quarters(q,locked) values(1,0)")
   c.execute("insert into audit(event,payload) values('LOCK','{}')")
   with self.assertRaises(sqlite3.IntegrityError): c.execute('delete from audit')
   with self.assertRaises(sqlite3.IntegrityError): c.execute("insert or replace into audit(id,event,payload) values(1,'FAKE','{}')")
   c.execute("insert into settlement(id,snapshot,metrics) values(1,'{}','{}')")
   with self.assertRaises(sqlite3.IntegrityError): c.execute("insert or replace into settlement(id,snapshot,metrics) values(1,'{}','{}')")
   c.close()
 def test_d11_links_and_line_endings(self):
  import re
  text=(ROOT/'verifier-checkpoints.md').read_text(encoding='utf-8')
  rows=[line for line in text.splitlines() if line.startswith('|')]
  self.assertTrue(all(len(row.strip('|').split('|'))==8 for row in rows))
  links=re.findall(r'\[tests/grade\.py#L(\d+)-L(\d+)\]\(tests/grade\.py#L(\d+)-L(\d+)\)',text)
  self.assertEqual(len(links),7)
  lines=(ROOT/'tests/grade.py').read_text(encoding='utf-8').splitlines()
  for a,b,c,d in links:
   self.assertEqual((a,b),(c,d)); self.assertTrue(1<=int(a)<=int(b)<=len(lines))
   self.assertTrue(any(line.strip() for line in lines[int(a)-1:int(b)]))
  self.assertEqual(text.count('客观'),8); self.assertEqual(text.count('已覆盖：'),7)
  for path in list(ROOT.rglob('*.sh'))+[ROOT/'environment/Dockerfile']:
   if '.local' not in path.parts: self.assertNotIn(b'\r\n',path.read_bytes(),str(path))
 def test_reference_allocation_and_dependencies(self):
  import ast
  sys.path.insert(0,str(ROOT/'solution'))
  from solve import optimize, valid, read_chart
  from PIL import Image
  factors=[[1,.94,.81,.96],[.99,.46,.88,1.03],[.76,.43,.90,1.06],[1.12,1.05,.85,1.23]]
  audience=[round(base*factors[q][slot],4) for q in range(4) for base in (1.4,1.05,.82) for slot in range(4)]
  self.assertEqual(read_chart(Image.open(ROOT/'environment/services/audience_heatmap.png').convert('RGB')),audience)
  rates=[145,132,142,128,139,125,136,124,133,122]
  minimums=[3,0,0,0,3,0,0,0,0,0]
  schedule,value=optimize(audience,rates,minimums)
  self.assertTrue(valid(schedule,audience,minimums)); self.assertAlmostEqual(value,6221.5811,places=4)
  for i in range(1,48):
   for j in range(i+1,48):
    candidate=schedule.copy(); candidate[i],candidate[j]=candidate[j],candidate[i]
    if valid(candidate,audience,minimums):
     self.assertLessEqual(sum(audience[k]*rates[candidate[k]-1] for k in range(1,48)),value+1e-8)
  for folder in ('solution','environment','tests'):
   for path in (ROOT/folder).rglob('*.py'):
    tree=ast.parse(path.read_text(encoding='utf-8-sig'))
    for node in ast.walk(tree):
     names=([x.name for x in node.names] if isinstance(node,ast.Import) else [node.module or ''] if isinstance(node,ast.ImportFrom) else [])
     self.assertFalse(any(name.split('.')[0] in ('numpy','scipy') for name in names),str(path))
 def test_instruction_and_proposal_and_no_spoilers(self):
  import re
  instruction=(ROOT/'instruction.md').read_text(encoding='utf-8').strip()
  proposal=(ROOT/'proposal.md').read_text(encoding='utf-8').strip()
  self.assertLessEqual(len(instruction),230)
  self.assertEqual(len(proposal.splitlines()),1)
  for marker in ('\u4e1a\u52a1\u573a\u666f\uff1a','\u4ec0\u4e48\u5c97\u4f4d\uff1a','\u76ee\u7684\u548c\u610f\u4e49\uff1a','\u4ea4\u4ed8\u7ed9\u8c01\uff1a','\u5bf9\u65b9\u62ff\u5230\u540e\uff1a'):
   self.assertIn(marker,proposal)
  paths=[ROOT/'instruction.md',ROOT/'proposal.md',ROOT/'README.md',ROOT/'environment/services/app.py',ROOT/'environment/services/index.html']
  paths+=list((ROOT/'environment/workspace_init').rglob('*.md'))
  for path in paths:
   text=path.read_text(encoding='utf-8').lower()
   self.assertNotRegex(text,r'(?m)^\s*\d+[.\u3001]\s*',str(path))
   for banned in ('\u53ea\u80fd\u7528 ui','\u7981\u6b62 api','\u4e0d\u80fd dom','cdp','6221.5811','6122.1064','v_star','v_naive','g_hard'):
    self.assertNotIn(banned,text,str(path))
 def test_solver_never_invokes_engine(self):
  src=(ROOT/'solution/solve.py').read_text(encoding='utf-8-sig')
  self.assertNotIn('subprocess',src); self.assertNotIn('ad_engine',src)
if __name__=='__main__': unittest.main()
