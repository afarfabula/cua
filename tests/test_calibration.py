import importlib.util, subprocess, unittest
from test_support import ROOT, ENGINE, Stack, compile_engine
spec=importlib.util.spec_from_file_location('grade',ROOT/'tests/grade.py'); grade=importlib.util.module_from_spec(spec);spec.loader.exec_module(grade)
spec=importlib.util.spec_from_file_location('solve',ROOT/'solution/solve.py'); solve=importlib.util.module_from_spec(spec);spec.loader.exec_module(solve)
INIT=153330640
BOX=[(1<<(r*4+c))|(1<<((r+1)*4+c))|(1<<(16+r*5+c))|(1<<(17+r*5+c)) for r in range(3) for c in range(4)]

def setUpModule(): compile_engine()
def gain(m,e,values): return sum(values[b] for b,x in enumerate(BOX) if m&x!=x and (m|1<<e)&x==x)
def call(mode,m): return list(map(int,subprocess.check_output([str(ENGINE),mode,str(m)],text=True).split()))
def play(stack,policy):
    values,deposits=solve.read_map(stack.request(0,'/api/grid/order_heatmap.png',raw=True))
    while True:
        s=stack.request(1,'/api/bidding/state')
        if s['turn']=='FINISHED': break
        corridors=s['corridors'];m=sum(1<<i for i,c in enumerate(corridors) if c['status']!='OPEN'); opens=[i for i in range(31) if not m>>i&1]
        if policy=='blunder' and m==INIT: e=1
        elif policy=='near' and m==1031254993: e=3
        elif policy in ('blunder','near'): e=call('best',m)[0]
        else:
            takes=[e for e in opens if gain(m,e,values)];safe=[e for e in opens if all(((m|1<<e)&b).bit_count()!=3 for b in BOX if m&b!=b)]
            e=max(takes,key=lambda e:gain(m,e,values)-deposits[e]) if takes else min(safe or opens,key=lambda e:deposits[e])
        stack.request(1,'/api/bidding/claim',{'corridor_id':corridors[e]['corridor_id']})
    stack.request(2,'/api/finance/settlement/confirm',{}); stack.request(2,'/api/finance/settlement/export',{})

class Calibration(unittest.TestCase):
    def test_oracle(self):
        with Stack() as s:
            s.solver(); r=s.grade(); self.assertEqual(r['net_profit_cny'],769); self.assertEqual(r['reward'],1.0); self.assertTrue(all(r['gates'].values()))
    def test_baselines(self):
        for policy,lower,upper in [('near',.90,1),('greedy',.22,.32),('blunder',0,.15)]:
            with self.subTest(policy=policy), Stack() as s:
                play(s,policy); r=s.grade(); self.assertGreaterEqual(r['reward'],lower); self.assertLessEqual(r['reward'],upper)
    def test_nop(self):
        with Stack() as s: self.assertEqual(s.grade()['reward'],0)
