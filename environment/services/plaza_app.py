"""Port 8081, the creator community moderation plaza."""

import os

from catalog import CHARTS, POSTS
from recsys10_store import RequestError, alerts, connect, paths
from web import PortalHandler, page, serve


BODY = """
<div class="plaza-grid">
  <section class="panel feed"><h2>往届高赞反馈</h2><div id="posts"></div></section>
  <aside class="panel live"><h2>今日值班动态</h2><div id="alerts"></div></aside>
</div>
<section aria-labelledby="chart-heading" class="figures">
  <h2 id="chart-heading">版主监测图册</h2><div id="charts"></div>
</section>
"""


class Plaza(PortalHandler):
    def route(self, method, url):
        if method != "GET":
            raise RequestError("此页面只提供读取。", 405)
        db, _, _ = paths()
        if url == "/":
            alternate = os.environ.get("RECSYS10_CONSOLE_URL", "http://localhost:8082")
            self.respond(page("社区治理广场", "plaza", "推荐实验分流台", alternate, BODY).encode("utf-8"),
                         "text/html; charset=utf-8")
        elif url == "/health":
            with connect(db) as connection:
                connection.execute("SELECT count(*) FROM alerts").fetchone()
            self.json({"status": "ok", "service": "plaza"})
        elif url == "/api/posts":
            self.json({"posts": POSTS, "live_posts": alerts(db)})
        elif url == "/api/charts":
            self.json({"charts": CHARTS})
        elif url == "/api/alerts":
            self.json({"alerts": alerts(db)})
        else:
            raise RequestError("页面不存在。", 404)


if __name__ == "__main__":
    serve(Plaza, 8081)
