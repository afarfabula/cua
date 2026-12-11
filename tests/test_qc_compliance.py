"""v0.4.0 engine, fixture integrity, and package compliance checks."""
import ast
import html
import json, os, shutil, sqlite3, subprocess, sys, tempfile, unittest
import math
import re
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
CHECKPOINT_IDS = [f'C{i}' for i in range(1, 13)]


class CoreTests(unittest.TestCase):
 def test_engine_compiles(self):
  with tempfile.TemporaryDirectory() as tmp:
   exe=Path(tmp)/'engine.exe'
   subprocess.run(['gcc','-std=c99','-O2','-Wall','-Wextra','-Werror','-s',str(ROOT/'environment/engine/ad_engine.c'),'-o',str(exe),'-lm'],check=True)
   p=subprocess.run([str(exe),'evaluate'],input=' '.join(['0']*48),text=True,capture_output=True,check=True)
   self.assertIn('"collisions":0',p.stdout)
   p=subprocess.run([str(exe),'backfill'],input=' '.join(['0']*48),text=True,capture_output=True,check=True)
   self.assertEqual(list(map(int,p.stdout.split())),[102+2*((c+s)%5) for c in range(3) for s in range(4)]*4)
   # The same MAIN lane in consecutive quarters gives the RTB winner repeat fatigue.
   codes=[0]*48
   codes[1]=codes[13]=104
   p=subprocess.run([str(exe),'evaluate'],input=' '.join(map(str,codes)),text=True,capture_output=True,check=True)
   m=json.loads(p.stdout)
   self.assertAlmostEqual(m['exposure'][3],1.36+.48*.85,places=6)
   self.assertAlmostEqual(m['gross'],(1.36+.48*.85)*128*1.18*.55,places=6)
   self.assertEqual((m['fatigue'],m['collisions'],m['penalty']),(1,0,65))
   # Five CH-4K airings reach exactly 5.0. Only the following CH-APP airing exceeds it.
   codes=[0]*48
   for i in (4,5,7,28,30,44):
    codes[i]=1
   p=subprocess.run([str(exe),'tape'],input=' '.join(map(str,codes)),text=True,capture_output=True,check=True)
   tape=json.loads(p.stdout)
   self.assertEqual([x['deduction_cny'] for x in tape['airings']],[0,140,0,0,0,110])
   self.assertEqual(tape['airings'][-2]['effective_exposure'],1.15)
   self.assertEqual(tape['airings'][-1]['effective_exposure'],.72)
 def test_immutable_slots_and_audit(self):
  with tempfile.TemporaryDirectory() as tmp:
   services=Path(tmp)/'services'
   shutil.copytree(ROOT/'environment/services',services,ignore=shutil.ignore_patterns('__pycache__'))
   shutil.copy2(ROOT/'environment/seed/init_db.py',services/'init_db.py')
   exe=services/'engine'/('ad_engine.exe' if os.name=='nt' else 'ad_engine')
   exe.parent.mkdir()
   subprocess.run(['gcc','-std=c99','-O2','-Wall','-Wextra','-Werror','-s',str(ROOT/'environment/engine/ad_engine.c'),'-o',str(exe),'-lm'],check=True)
   env=dict(os.environ,AD_DB_PATH=str(Path(tmp)/'test.db'),AD_ENGINE_BIN=str(exe))
   subprocess.run([sys.executable,str(services/'init_db.py')],env=env,check=True)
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
   self.assertEqual(c.execute('select count(*) from historical_broadcasts').fetchone()[0],7)
   for sql in ("INSERT INTO historical_broadcasts VALUES('D-0','{}')",
               "UPDATE historical_broadcasts SET tape='{}'",'DELETE FROM historical_broadcasts'):
    with self.assertRaises(sqlite3.IntegrityError): c.execute(sql)
   c.close()
 def test_versions_and_rubric(self):
  task=(ROOT/'task.toml').read_text(encoding='utf-8')
  self.assertRegex(task, r'(?m)^version = "0\.4\.0"$')
  for path in (ROOT/'README.md',ROOT/'solution/OPTIMALITY.md',ROOT/'verifier-checkpoints.md'):
   self.assertIn('v0.4.0',path.read_text(encoding='utf-8').splitlines()[0],str(path))
  rubric=json.loads((ROOT/'rubric.json').read_text(encoding='utf-8'))
  self.assertEqual((rubric['version'], rubric['task_version']), ('0.4.0', '0.4.0'))
  self.assertEqual(rubric['task_id'], 'media-adops/live-sports-ad-scheduling')
  self.assertEqual(rubric['formula'], 'Reward = round(sum(w_i * pass_i), 4)')
  self.assertEqual(rubric['subjective_weight'], 0.0)
  self.assertEqual(rubric['anchors'], {'V_star':7373.024940, 'V_naive':4629.242399})
  self.assertEqual(rubric['net_thresholds_cny'], {'C9':6200.0, 'C10':6800.0, 'C11':7100.0, 'C12':7350.0})
  weights = rubric['weights']
  checkpoints = rubric['checkpoints']
  self.assertIsInstance(weights, dict)
  self.assertEqual(list(weights), CHECKPOINT_IDS)
  self.assertEqual([cp['id'] for cp in checkpoints], CHECKPOINT_IDS)
  self.assertEqual(weights, {cp['id']: cp['weight'] for cp in checkpoints})
  self.assertTrue(all(cp['type'] == 'objective' and cp['criterion'] for cp in checkpoints))
  self.assertEqual(math.fsum(weights.values()), rubric['total_weight'])
  self.assertEqual(rubric['total_weight'], 1.0)
  self.assertLessEqual(max(weights.values()), .30)
  self.assertEqual(max(weights.values()), rubric['max_single_weight'])
  self.assertEqual(rubric['calibration_targets'], {
   'NOP':0.0, 'ORACLE':1.0, 'NEAR_OPTIMAL':.90, 'IMPERFECT_OPUS':.42, 'AFFINITY_SWAP':.20,
   'QWEN4_R10':.14, 'LUCKY_QWEN4':.14, 'NOMINAL_MILP':.14, 'PARTIAL_QWEN_STYLE':.14,
   'QUARTER_AVG_ONLY':.14, 'RTB_BLUNDER':.12,
  })

 def test_d11_links_and_line_endings(self):
  text=(ROOT/'verifier-checkpoints.md').read_text(encoding='utf-8')
  self.assertEqual(text.splitlines()[0], '# D11 客观验证检查点 v0.4.0')
  rows=[line for line in text.splitlines() if line.startswith('|')]
  self.assertEqual(rows[0], '| 编号 | 要求 | 类型 | 证据 | 判定标准 | 实现方式 | 评分方式 | 覆盖状态 |')
  cells=[[cell.strip() for cell in row.strip('|').split('|')] for row in rows]
  self.assertTrue(all(len(row) == 8 for row in cells))
  self.assertEqual([row[0] for row in cells[2:]], CHECKPOINT_IDS)
  source=(ROOT/'tests/grade.py').read_text(encoding='utf-8')
  functions={node.name: node for node in ast.parse(source).body if isinstance(node, ast.FunctionDef)}
  names = (
   'check_integrity', 'check_locked_schedule', 'check_problem_creatives', 'check_vip_exposure',
   'check_settlement', 'check_deliverables', 'check_collisions', 'check_fatigue',
   'check_net_6200', 'check_net_6800', 'check_net_7100', 'check_net_7350',
  )
  for row, name in zip(cells[2:], names):
   with self.subTest(checkpoint=row[0]):
    self.assertEqual(row[2], '客观')
    fn = functions[name]
    ref = f'tests/grade.py#L{fn.lineno}-L{fn.end_lineno}'
    self.assertEqual(row[5], f'[{ref}]({ref})')
    self.assertTrue(any(isinstance(node, ast.Assert) for node in ast.walk(fn)))
  paths=[ROOT/'environment/Dockerfile']
  for folder in ('tests','solution','environment'):
   paths.extend((ROOT/folder).rglob('*.sh'))
  for path in paths:
   self.assertNotIn(b'\r\n',path.read_bytes(),str(path))

 def test_verifier_ast_compliance(self):
  src=(ROOT/'tests/grade.py').read_text(encoding='utf-8')
  nodes=list(ast.walk(ast.parse(src)))
  self.assertGreaterEqual(sum(isinstance(node, ast.Assert) for node in nodes), 20)
  for handler in (node for node in nodes if isinstance(node, ast.ExceptHandler)):
   self.assertFalse(any(isinstance(node, ast.Return) for node in ast.walk(handler)), handler.lineno)
  self.assertFalse(any(isinstance(node, ast.Pow) for node in nodes))
  for banned in ('g_hard', 'zero(', 'S_ops', 'S_opt', 'u *='):
   self.assertNotIn(banned, src)
  self.assertNotRegex(src, r'\bfactor\b')

 def test_reference_allocation_and_dependencies(self):
  sys.path.insert(0,str(ROOT/'solution'))
  from solve import read_chart
  from PIL import Image
  audience=[
   1.44,1.36,1.22,1.42,1.02,1.13,.91,1.08,.88,.79,.93,.86,
   1.45,.48,1.20,1.48,1.17,1.02,1.16,1.18,.91,1.33,.85,1.03,
   1.26,1.15,1.27,1.56,1.11,.34,1.15,1.23,.87,1.12,.94,.91,
   1.60,1.53,1.35,1.78,1.27,1.21,1.11,1.60,1.00,.96,1.18,1.08,
  ]
  with Image.open(ROOT/'environment/services/audience_heatmap.png') as img:
   self.assertEqual(img.size,(1280,720))
   self.assertEqual(read_chart(img.convert('RGB')),audience)
  for folder in ('solution','environment','tests'):
   for path in (ROOT/folder).rglob('*.py'):
    tree=ast.parse(path.read_text(encoding='utf-8-sig'))
    for node in ast.walk(tree):
     names=([x.name for x in node.names] if isinstance(node,ast.Import) else [node.module or ''] if isinstance(node,ast.ImportFrom) else [])
     self.assertFalse(any(name.split('.')[0] in ('numpy','scipy') for name in names),str(path))
 def test_instruction_and_proposal_and_no_spoilers(self):
  instruction=(ROOT/'instruction.md').read_text(encoding='utf-8').strip()
  proposal=(ROOT/'proposal.md').read_text(encoding='utf-8').strip()
  self.assertLessEqual(len(instruction),230)
  self.assertEqual(len(instruction.splitlines()),1)
  for term in ('相邻赛节', '同频道', '同品牌', '跨频道同片位'):
   self.assertIn(term, instruction)
  self.assertEqual(len(proposal.splitlines()),1)
  for marker in ('\u4e1a\u52a1\u573a\u666f\uff1a','\u4ec0\u4e48\u5c97\u4f4d\uff1a','\u76ee\u7684\u548c\u610f\u4e49\uff1a','\u4ea4\u4ed8\u7ed9\u8c01\uff1a','\u5bf9\u65b9\u62ff\u5230\u540e\uff1a'):
   self.assertIn(marker,proposal)
  paths=[ROOT/'instruction.md',ROOT/'proposal.md',ROOT/'README.md',ROOT/'environment/services/app.py',ROOT/'environment/services/index.html']
  paths+=list((ROOT/'environment/workspace_init').rglob('*.md'))
  for path in paths:
   text=path.read_text(encoding='utf-8').lower()
   self.assertNotRegex(text,r'(?m)^\s*\d+[.\u3001]\s*',str(path))
   for banned in ('\u53ea\u80fd\u7528 ui','\u7981\u6b62 api','\u4e0d\u80fd dom','cdp','7373.02494','4629.242399','v_star','v_naive','g_hard','2.2'):
    self.assertNotIn(banned,text,str(path))
 def test_public_scoring_disclosures(self):
  for name in ('workspace_init/README.md', 'workspace_init/docs/ad_rules.md', 'services/index.html'):
   with self.subTest(path=name):
    content=html.unescape((ROOT/'environment'/name).read_text(encoding='utf-8'))
    for tier in (6200, 6800, 7100, 7350):
     self.assertIn(f'>= {tier} CNY', content)
    for term in ('collisions == 0', '跨频道同片位', '跨赛节衔接', 'AUTO-RTB',
                 'fatigue == 0', '<= 5.0', '相邻赛节同频道同品牌'):
     self.assertIn(term, content)
  page=(ROOT/'environment/services/index.html').read_text(encoding='utf-8')
  self.assertNotIn('>??<', page)
  self.assertIn('>作废<', page)

 def test_solver_never_invokes_engine(self):
  src=(ROOT/'solution/solve.py').read_text(encoding='utf-8-sig')
  self.assertNotIn('subprocess',src); self.assertNotIn('ad_engine',src)
if __name__=='__main__': unittest.main()
