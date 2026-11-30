import concurrent.futures, contextlib, json, re, sqlite3, unittest, urllib.error
from test_support import ROOT, Stack, compile_engine

def setUpModule(): compile_engine()

class QC(unittest.TestCase):
    def test_http_conflicts_map_history_and_schema(self):
        with Stack() as s:
            before=s.request(0,'/api/grid/order_heatmap.png',raw=True)
            history=s.request(1,'/api/bidding/history'); self.assertEqual([h['quarter'] for h in history],['M-5','M-4','M-3','M-2','M-1'])
            state=s.request(1,'/api/bidding/state'); self.assertNotIn('valuation',json.dumps(state).lower()); self.assertNotIn('deposit_cny',json.dumps(state)); self.assertNotIn('125',json.dumps(state))
            schema=s.request(1,'/openapi.json'); self.assertNotIn('769',json.dumps(schema)); self.assertNotIn('valuation',json.dumps(schema).lower())
            def claim():
                try: s.request(1,'/api/bidding/claim',{'corridor_id':'H_0_0'}); return 200
                except urllib.error.HTTPError as e: return e.code
            with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool: results=list(pool.map(lambda _:claim(),range(2)))
            self.assertEqual(sorted(results),[200,409]); self.assertEqual(before,s.request(0,'/api/grid/order_heatmap.png',raw=True))
            self.assertEqual(s.grade()['reward'],0)
    def test_gates_and_artifacts(self):
        with Stack() as s:
            initial=s.grade();self.assertFalse(initial['gates']['G2']);self.assertEqual(initial['reward'],0)
            with contextlib.closing(sqlite3.connect(s.db)) as c, c: c.execute("UPDATE corridors SET owner='OPEN' WHERE id=4")
            result=s.grade();self.assertFalse(result['gates']['G1']);self.assertEqual(result['reward'],0)
        with Stack() as s:
            s.solver(); original=s.grade(); self.assertEqual(original['reward'],1)
            self.assertEqual((s.path/'verifier/reward.txt').read_text().strip(),'1.0000')
            self.assertEqual(json.loads((s.path/'verifier/report.json').read_text(encoding='utf-8')),json.loads((s.path/'verifier/grading.json').read_text(encoding='utf-8')))
            with contextlib.closing(sqlite3.connect(s.db)) as c, c: c.execute('UPDATE settlement SET revision=revision-1')
            r=s.grade();self.assertFalse(r['gates']['G3']);self.assertEqual(r['reward'],.25)
            with contextlib.closing(sqlite3.connect(s.db)) as c, c: c.execute('UPDATE settlement SET revision=revision+1')
            (s.output/'corridor_claims.csv').write_text('invalid',encoding='utf-8');r=s.grade();self.assertFalse(r['gates']['G4']);self.assertTrue(r['gates']['G6'])
            (s.output/'franchise_summary.json').write_text('{}',encoding='utf-8');r=s.grade();self.assertFalse(r['gates']['G6'])
    def test_checkpoints(self):
        text=(ROOT/'verifier-checkpoints.md').read_text(encoding='utf-8-sig');lines=(ROOT/'tests/grade.py').read_text(encoding='utf-8').splitlines()
        expected={'G1':('15','28','g1='),'G2':('21','29','g2='),'G3':('30','30','g3='),'G4':('31','35','g4='),'G6':('36','40','g6='),'S':('6','8','def score')}
        for line in text.splitlines():
            if not line.startswith('| '):continue
            cells=line.strip().strip('|').split('|');self.assertEqual(len(cells),8)
            key=cells[0].strip()
            if key in expected:
                a,b,marker=expected.pop(key); self.assertIn(f'tests/grade.py#L{a}-L{b}',line);self.assertIn(marker,'\n'.join(lines[int(a)-1:int(b)]))
        self.assertFalse(expected)
    def test_copy(self):
        forbidden=['dots and boxes','点格棋','双交弃子','三边残局','chess','checkmate']
        paths=list((ROOT/'environment/workspace_init').rglob('*.md'))+[ROOT/'environment/services/common.py']
        for path in paths:
            text=path.read_text(encoding='utf-8-sig').lower()
            for term in forbidden: self.assertNotIn(term,text, str(path))
