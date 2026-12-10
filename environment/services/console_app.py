"""Port 8082, the four-day sequential live allocation console."""

import os

from recsys10_store import RequestError, archive, connect, overview, paths, publish, record_view
from web import PortalHandler, page, serve


BODY = """
<nav aria-label="实验台导航" class="jump">
  <a href="#allocation-panel">在线分流</a><a href="#daily-panel">生态日报</a>
  <a href="#targets-panel">生态考核目标线</a>
  <a href="#history-panel">历史实验</a><a href="#buckets-panel">策略说明</a>
</nav>
<div id="timeline" class="timeline" aria-label="四日发布进度"></div>
<div class="console-grid">
  <section class="panel" aria-labelledby="state-heading">
    <h2 id="state-heading">当前状态</h2><div id="state"></div>
  </section>
  <section class="panel allocation" id="allocation-panel" aria-labelledby="allocation-heading">
    <h2 id="allocation-heading">在线分流</h2><div id="allocation"></div>
  </section>
</div>
<section class="panel" id="daily-panel"><h2>生态日报</h2><div id="reports"></div></section>
<section class="panel" id="targets-panel"><h2>生态考核目标线</h2><div id="targets"></div></section>
<section class="panel" id="history-panel">
  <h2>历史实验</h2><div id="history"></div>
</section>
<section class="panel" id="buckets-panel"><h2>策略说明与社区健康红线</h2><div id="buckets"></div></section>
"""


class Console(PortalHandler):
    def route(self, method, url):
        db, _, output = paths()
        if method == "GET" and url == "/":
            record_view(db, "daily_report_viewed")
            alternate = os.environ.get("RECSYS10_PLAZA_URL", "http://localhost:8081")
            self.respond(page("推荐实验分流台", "console", "社区治理广场", alternate, BODY).encode("utf-8"),
                         "text/html; charset=utf-8")
        elif method == "GET" and url == "/health":
            with connect(db) as connection:
                connection.execute("SELECT count(*) FROM daily_runs").fetchone()
            self.json({"status": "ok", "service": "console"})
        elif method == "GET" and url == "/api/overview":
            record_view(db, "daily_report_viewed")
            self.json(overview(db))
        elif method == "POST" and url == "/api/publish":
            self.json(publish(db, self.request_json()), 201)
        elif method == "POST" and url in {"/api/archive", "/api/export"}:
            self.request_json()
            self.json({"receipt": archive(db, output),
                       "files": ["traffic_allocation.csv", "experiment_report.json"]})
        else:
            raise RequestError("页面不存在。", 404)


if __name__ == "__main__":
    serve(Console, 8082)
