import contextlib, http.cookiejar, json, os, pathlib, socket, subprocess, sys, tempfile, time, urllib.request
ROOT = pathlib.Path(__file__).resolve().parents[1]
ENGINE = ROOT / '.local' / ('grid_duel_engine.exe' if os.name == 'nt' else 'grid_duel_engine')

def compile_engine():
    ENGINE.parent.mkdir(exist_ok=True)
    subprocess.run(['gcc', '-std=c99', '-O2', str(ROOT/'environment/engine/grid_duel_engine.c'), '-o', str(ENGINE), '-lm'], check=True)

def port():
    with socket.socket() as s:
        s.bind(('127.0.0.1', 0)); return s.getsockname()[1]

class Stack:
    def __enter__(self):
        self.tmp = tempfile.TemporaryDirectory(); self.path = pathlib.Path(self.tmp.name)
        self.db = self.path/'delivery.db'; self.output = self.path/'output'; self.output.mkdir()
        self.bases = ['http://127.0.0.1:'+str(port()) for _ in range(3)]
        self.env = os.environ.copy(); self.env.update(DELIVERY_DB=str(self.db), DELIVERY_OUTPUT=str(self.output), DUEL_ENGINE=str(ENGINE), DELIVERY_BASES=','.join(self.bases), VERIFIER_DIR=str(self.path/'verifier'))
        self.procs=[]
        for base, module in zip(self.bases, ['grid_analytics','bidding_hall','settlement_desk']):
            p=subprocess.Popen([sys.executable,'-m','uvicorn',module+':app','--host','127.0.0.1','--port',base.rsplit(':',1)[1]],cwd=ROOT/'environment/services',env=self.env,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL); self.procs.append(p)
            for _ in range(100):
                if p.poll() is not None: raise RuntimeError('Uvicorn failed to start')
                try:
                    with urllib.request.urlopen(base+'/openapi.json',timeout=1): break
                except OSError: time.sleep(.1)
            else: raise RuntimeError('Uvicorn startup timed out')
        self.opener=urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
        for i in range(3): self.request(i,'/api/login',{'username':'grid_ops','password':'Delivery!2026'})
        return self
    def request(self, i, path, data=None, raw=False):
        req=urllib.request.Request(self.bases[i]+path,data=None if data is None else json.dumps(data).encode(),headers={'Content-Type':'application/json'})
        with self.opener.open(req, timeout=120) as r: body=r.read()
        return body if raw else json.loads(body)
    def solver(self):
        subprocess.run([sys.executable,str(ROOT/'solution/solve.py')],env=self.env,check=True,timeout=180)
    def grade(self):
        subprocess.run([sys.executable,str(ROOT/'tests/grade.py')],env=self.env,check=True,stdout=subprocess.DEVNULL)
        return json.loads((self.path/'verifier/report.json').read_text(encoding='utf-8'))
    def __exit__(self,*args):
        for p in self.procs: p.terminate()
        for p in self.procs: p.wait(timeout=10)
        self.tmp.cleanup()
