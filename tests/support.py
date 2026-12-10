"""Independent disposable task state and live HTTP servers for Windows and Linux."""

from contextlib import ExitStack, contextmanager
from http.server import ThreadingHTTPServer
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from threading import Thread
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "environment" / "services"), str(ROOT / "solution")]

from catalog import KEYS
from console_app import Console
from grade import grade
from plaza_app import Plaza
from recsys10_store import archive, initialize, publish, record_view


class Scenario:
    def __init__(self, root):
        self.db = root / "live.sqlite3"
        self.baseline = root / "clean.sqlite3"
        self.output = root / "output"
        initialize(self.baseline, self.db)

    def settle(self, schedule, *,
               baseline_views=("plaza_posts_viewed", "chart_report_peak_viewed", "chart_cohort_interest_viewed"),
               interday_views=True):
        if baseline_views:
            record_view(self.db, *baseline_views)
        for day, weights in enumerate(schedule, 1):
            if day > 1 and interday_views:
                record_view(self.db, "daily_report_viewed", "plaza_alerts_viewed")
            publish(self.db, {"day": day, "allocations": dict(zip(KEYS, map(int, weights)))})
        if len(schedule) == 4:
            archive(self.db, self.output)
        return self.grade()

    def grade(self):
        return grade(self.db, self.baseline, self.output)


@contextmanager
def scenario():
    temp_root = ROOT / ".local"
    temp_root.mkdir(exist_ok=True)
    with TemporaryDirectory(dir=temp_root) as temp:
        yield Scenario(Path(temp))


@contextmanager
def live_servers(task):
    environment = {"RECSYS10_DB": str(task.db), "RECSYS10_CLEAN_DB": str(task.baseline),
                   "RECSYS10_OUTPUT": str(task.output)}

    class QuietConsole(Console):
        def log_request(self, *args):
            pass

    class QuietPlaza(Plaza):
        def log_request(self, *args):
            pass

    with patch.dict(os.environ, environment), ExitStack() as stack:
        urls = []
        for handler in (QuietConsole, QuietPlaza):
            server = stack.enter_context(ThreadingHTTPServer(("127.0.0.1", 0), handler))
            thread = Thread(target=server.serve_forever, kwargs={"poll_interval": .025}, daemon=True)
            thread.start()
            stack.callback(thread.join, 2)
            stack.callback(server.shutdown)
            urls.append(f"http://127.0.0.1:{server.server_port}")
        yield urls
