import http.cookiejar
import json
import os
import pathlib
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request

ROOT = pathlib.Path(__file__).resolve().parents[1]
SERVICE_PATH = ROOT / "environment/services"
ENGINE = ROOT / ".local" / ("grid_duel_engine.exe" if os.name == "nt" else "grid_duel_engine")
CREDENTIALS = {"username": "grid_ops", "password": "Delivery!2026"}
sys.path[:0] = [str(SERVICE_PATH), str(ROOT / "solution")]


def compile_engine():
    ENGINE.parent.mkdir(exist_ok=True)
    subprocess.run(["gcc", "-std=c99", "-O2", "-Wall", "-Wextra", "-Werror",
                    str(ROOT / "environment/engine/grid_duel_engine.c"), "-o", str(ENGINE)], check=True)


def available_ports(count):
    sockets = [socket.socket() for _ in range(count)]
    try:
        for sock in sockets:
            sock.bind(("127.0.0.1", 0))
        return [sock.getsockname()[1] for sock in sockets]
    finally:
        for sock in sockets:
            sock.close()


class Stack:
    def __init__(self, *, auto_login=True, ports=None, **settings):
        self.auto_login = auto_login
        self.settings = settings
        self.ports = ports

    def __enter__(self):
        self.tmp = tempfile.TemporaryDirectory(dir=ENGINE.parent)
        self.path = pathlib.Path(self.tmp.name)
        self.db = self.path / "delivery.db"
        self.output = self.path / "output"
        self.output.mkdir()
        self.bases = ["http://127.0.0.1:" + str(port) for port in (self.ports or available_ports(3))]
        self.env = os.environ.copy()
        self.env.update(DELIVERY_DB=str(self.db), DELIVERY_OUTPUT=str(self.output), DUEL_ENGINE=str(ENGINE),
                        DELIVERY_BASES=",".join(self.bases), VERIFIER_DIR=str(self.path / "verifier"))
        self.env.update(self.settings)
        self.procs = []
        self.opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
        self.log = (self.path / "uvicorn.log").open("w+")
        try:
            for base, module in zip(self.bases, ("grid_analytics", "bidding_hall", "settlement_desk")):
                process = subprocess.Popen([sys.executable, "-m", "uvicorn", module + ":app", "--host", "127.0.0.1",
                                            "--port", base.rsplit(":", 1)[1]], cwd=SERVICE_PATH, env=self.env,
                                           stdout=self.log, stderr=self.log)
                self.procs.append(process)
                for _ in range(100):
                    if process.poll() is not None:
                        raise RuntimeError(f"{module} failed to start")
                    try:
                        with urllib.request.urlopen(base + "/health", timeout=1):
                            break
                    except OSError:
                        time.sleep(.05)
                else:
                    raise RuntimeError(f"{module} startup timed out")
            if self.auto_login:
                self.login()
        except BaseException:
            details = (self.path / "uvicorn.log").read_text(encoding="utf-8", errors="replace")
            self.__exit__()
            print(details, file=sys.stderr)
            raise
        return self

    def login(self, port=0):
        return self.request(port, "/api/login", CREDENTIALS)

    def request(self, i, path, data=None, raw=False):
        req = urllib.request.Request(self.bases[i] + path,
                                     data=None if data is None else json.dumps(data).encode(),
                                     headers={"Content-Type": "application/json"})
        with self.opener.open(req, timeout=15) as response:
            body = response.read()
        return body if raw else json.loads(body)

    def solver(self):
        start = time.perf_counter()
        subprocess.run([sys.executable, str(ROOT / "solution/solve.py")], env=self.env, check=True, timeout=20)
        return time.perf_counter() - start

    def grade(self):
        subprocess.run([sys.executable, str(ROOT / "tests/grade.py")], env=self.env, check=True, stdout=subprocess.DEVNULL)
        return json.loads((self.path / "verifier/report.json").read_text(encoding="utf-8"))

    def __exit__(self, *args):
        for process in self.procs:
            if process.poll() is None:
                process.terminate()
        for process in self.procs:
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=10)
        self.log.close()
        self.tmp.cleanup()
