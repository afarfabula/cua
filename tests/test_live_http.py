from concurrent.futures import ThreadPoolExecutor
import json
import os
import stat
import subprocess
import sys
import time
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from support import ROOT, live_servers, scenario
from engine import replay
from model import rollout
from proxies import fitted_model, opening_state, scientific_modeler
from recsys10_store import KEYS, REGIMES, connect


REPORT_CHART = "/static/images/chart_report_peak.png"
COHORT_CHART = "/static/images/chart_cohort_interest.png"


def get(base, route):
    with urlopen(base + route, timeout=5) as response:
        return json.load(response)


def download(base, route):
    with urlopen(base + route, timeout=5) as response:
        return response.read()


def post(base, route, payload):
    req = Request(base + route, data=json.dumps(payload).encode("utf-8"),
                  headers={"Content-Type": "application/json"})
    try:
        with urlopen(req, timeout=5) as response:
            return response.status, json.load(response)
    except HTTPError as error:
        with error:
            return error.code, json.load(error)


class LiveHTTPTests(unittest.TestCase):
    def run_solver(self, console, plaza):
        result = subprocess.run(
            [sys.executable, "-X", "utf8", ROOT / "solution" / "solve.py",
             "--console", console, "--plaza", plaza],
            capture_output=True, text=True, encoding="utf-8", timeout=10,
        )
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_solve_via_live_http_and_grade_cli(self):
        with scenario() as task, live_servers(task) as (console, plaza):
            self.assertEqual(get(console, "/health")["service"], "console")
            self.assertEqual(get(plaza, "/health")["service"], "plaza")
            self.assertEqual(get(plaza, "/api/alerts")["alerts"], [])
            opening = get(console, "/api/overview")
            self.assertEqual(opening["current_day"], 1)
            self.assertEqual(opening["state"]["new_share"], 3500)
            self.assertEqual(opening["state"]["trust"], 8000)
            self.assertEqual(opening["state"]["fatigue"], [0]*5)
            self.assertEqual(opening["state"]["seed_pool"], 400)
            self.assertEqual([row["id"] for row in opening["history"]], [f"EXP-{i:02}" for i in range(1, 19)])
            for base, words in ((console, "推荐实验分流台"), (plaza, "社区治理广场")):
                with urlopen(base + "/", timeout=5) as response:
                    self.assertIn(words, response.read().decode("utf-8"))
            for chart in get(plaza, "/api/charts")["charts"]:
                self.assertEqual(set(chart), {"id", "title", "summary", "image"})
                with urlopen(plaza + chart["image"], timeout=5) as response:
                    self.assertEqual(response.headers.get_content_type(), "image/png")
                    self.assertTrue(response.read().startswith(b"\x89PNG"))

            start = time.perf_counter()
            self.run_solver(console, plaza)
            self.assertLess(time.perf_counter() - start, 2.0)
            final = get(console, "/api/overview")
            self.assertIsNone(final["current_day"])
            self.assertEqual(final["archive_status"], "archived")
            actual = [[row["allocation"][key] for key in KEYS] for row in final["published_reports"]]
            self.assertEqual(actual, scientific_modeler().tolist())
            events = get(plaza, "/api/alerts")["alerts"]
            self.assertEqual({event["day"] for event in events}, {2, 3, 4})
            self.assertEqual(get(plaza, "/api/posts")["live_posts"], events)
            for day in range(2, 5):
                observed = [(event["kind"], event["regime_tag"]) for event in events if event["day"] == day]
                self.assertCountEqual(observed, [(kind, REGIMES[day][0]) for kind in ("moderator", "feedback")])
            reward_file = task.db.parent / "verifier" / "reward.txt"
            grade = subprocess.run([sys.executable, ROOT / "tests" / "grade.py", "--reward-file", reward_file],
                                   capture_output=True, text=True, timeout=10, check=True)
            self.assertEqual(grade.stdout.strip(), "1.0000")
            self.assertEqual(reward_file.read_text(encoding="utf-8"), "1.0000\n")
            if os.name != "nt":
                for path in task.output.iterdir():
                    self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o644)
            self.assertEqual(post(console, "/api/export", {})[1]["receipt"], final["receipt"])

    def test_reading_skip_matrix(self):
        with self.subTest(run="full solver"), scenario() as task, live_servers(task) as (console, plaza):
            self.run_solver(console, plaza)
            result = task.grade()
            self.assertEqual(result["reward"], 1.0000)
            self.assertEqual(len(result["checkpoints"]), 12)
            self.assertTrue(all(result["checkpoints"].values()))

        schedule = scientific_modeler()
        both_charts = {REPORT_CHART, COHORT_CHART}
        all_mornings = {2, 3, 4}
        cases = (
            ("skip plaza", None, set(), set(), all_mornings, .9600, {"C1", "C2"}),
            ("posts only", 1, set(), all_mornings, all_mornings, .9800, {"C1"}),
            ("posts and one chart", 1, {REPORT_CHART}, all_mornings, all_mornings, .9800, {"C1"}),
            ("late baseline", 2, both_charts, all_mornings, all_mornings, .9800, {"C1"}),
            ("skip Day 3 alerts", 1, both_charts, {2, 4}, all_mornings, .9800, {"C2"}),
            ("skip Day 2 report", 1, both_charts, all_mornings, {3, 4}, .9800, {"C2"}),
        )
        for name, baseline_day, charts, alert_days, report_days, reward, failed in cases:
            with self.subTest(run=name), scenario() as task, live_servers(task) as (console, plaza):
                for day, action in enumerate(schedule, 1):
                    if day == baseline_day:
                        get(plaza, "/api/posts")
                        for chart in sorted(charts):
                            download(plaza, chart)
                    if day in report_days:
                        self.assertEqual(get(console, "/api/overview")["published_reports"][-1]["day"], day - 1)
                    if day in alert_days:
                        alerts = get(plaza, "/api/alerts")["alerts"]
                        self.assertEqual({alert["kind"] for alert in alerts if alert["day"] == day},
                                         {"moderator", "feedback"})
                    payload = {"day": day, "allocations": dict(zip(KEYS, map(int, action)))}
                    self.assertEqual(post(console, "/api/publish", payload)[0], 201)
                self.assertEqual(post(console, "/api/archive", {})[0], 200)
                result = task.grade()
                self.assertEqual(result["reward"], reward)
                self.assertEqual(len(result["checkpoints"]), 12)
                self.assertEqual({key for key, passed in result["checkpoints"].items() if not passed}, failed)

    def test_read_routes_and_health_with_frozen_clock(self):
        with scenario() as task, live_servers(task) as (console, plaza), patch("recsys10_store.time.time_ns", return_value=100):
            download(plaza, "/")
            get(plaza, "/api/posts")
            get(plaza, "/api/charts")
            download(console, REPORT_CHART)
            download(plaza, REPORT_CHART)
            download(plaza, COHORT_CHART)
            download(console, "/")
            for base in (console, plaza):
                self.assertEqual(get(base, "/health")["status"], "ok")
            payload = {"day": 1, "allocations": dict.fromkeys(KEYS, 18)}
            self.assertEqual(post(console, "/api/publish", payload)[0], 201)
            with ThreadPoolExecutor(max_workers=2) as pool:
                report = pool.submit(get, console, "/api/overview")
                alerts = pool.submit(get, plaza, "/api/alerts")
                self.assertEqual(report.result()["current_day"], 2)
                self.assertEqual({item["day"] for item in alerts.result()["alerts"]}, {2})
            self.assertEqual(post(console, "/api/publish", {**payload, "day": 2})[0], 201)
            with connect(task.db) as db:
                events = db.execute("SELECT kind, day, event_ns FROM journal ORDER BY event_id").fetchall()
                published = [row[0] for row in db.execute("SELECT published_ns FROM daily_runs ORDER BY day")]
            self.assertEqual([(row["kind"], row["day"]) for row in events[:8]], [
                ("plaza_posts_viewed", 0), ("plaza_alerts_viewed", 0),
                ("plaza_posts_viewed", 0), ("plaza_alerts_viewed", 0),
                ("chart_report_peak_viewed", 0), ("chart_cohort_interest_viewed", 0),
                ("daily_report_viewed", 0), ("published", 1),
            ])
            self.assertCountEqual([(row["kind"], row["day"]) for row in events[8:-1]],
                                  [("daily_report_viewed", 1), ("plaza_alerts_viewed", 1)])
            self.assertEqual((events[-1]["kind"], events[-1]["day"]), ("published", 2))
            journal_ns = [row["event_ns"] for row in events]
            self.assertEqual(journal_ns, sorted(journal_ns))
            self.assertEqual(sorted(journal_ns + published), list(range(100, 100 + len(events) + 2)))
            self.assertLess(events[6]["event_ns"], published[0])
            self.assertLess(published[0], events[7]["event_ns"])
            self.assertLess(events[-2]["event_ns"], published[1])
            self.assertLess(published[1], events[-1]["event_ns"])
            with connect(task.baseline) as db:
                self.assertEqual(db.execute("PRAGMA journal_mode").fetchone()[0], "delete")
                self.assertEqual(db.execute("PRAGMA busy_timeout").fetchone()[0], 12000)
                self.assertEqual(db.execute("SELECT count(*) FROM journal").fetchone()[0], 0)
            self.assertFalse(task.baseline.with_name("clean.sqlite3-wal").exists())

    def test_atomic_sequence_invalid_forms_and_feedback(self):
        with scenario() as task, live_servers(task) as (console, plaza):
            balanced = dict.fromkeys(KEYS, 18)
            self.assertEqual(post(console, "/api/archive", {})[0], 409)
            self.assertEqual(post(console, "/api/publish", {"day": 2, "allocations": balanced})[0], 409)
            self.assertEqual(post(console, "/api/publish", {"day": 1, "allocations": dict.fromkeys(KEYS, 17)})[0], 400)
            self.assertEqual(post(console, "/api/publish", {"day": 1, "allocations": {**balanced, KEYS[0]: 18.0}})[0], 400)
            self.assertEqual(post(console, "/api/publish", {"day": 1, "allocations": {**balanced, "CTRL-BASE": 11}})[0], 400)
            for endpoint in ("/api/probe", "/api/simulate"):
                self.assertEqual(post(console, endpoint, {})[0], 404)
            dangerous = dict.fromkeys(KEYS, 0)
            dangerous["STRAT-B"] = 90
            payload = {"day": 1, "allocations": dangerous}
            with ThreadPoolExecutor(max_workers=2) as pool:
                results = list(pool.map(lambda _: post(console, "/api/publish", payload)[0], range(2)))
            self.assertCountEqual(results, [201, 409])
            self.assertEqual(get(console, "/api/overview")["current_day"], 2)
            events = get(plaza, "/api/alerts")["alerts"]
            self.assertEqual(len(events), 2)
            self.assertIn("举报队列", next(event for event in events if event["kind"] == "feedback")["title"])
            self.assertNotIn("Day 3", json.dumps(events))

    def test_fitted_model_agrees_with_c99_for_unseen_actions(self):
        allocation = [(2, 19, 36, 12, 21), (24, 10, 28, 18, 10),
                      (42, 9, 8, 21, 10), (29, 0, 13, 18, 30)]
        projected = rollout(fitted_model(), opening_state(), [list_to_array(row) for row in allocation])
        authoritative = replay(allocation)
        for step, day in zip(projected, authoritative["days"], strict=True):
            self.assertEqual(int(step.t0_clicks), day["t0_clicks"])
            for field, value in day["t1_breakdown"].items():
                self.assertEqual(int(getattr(step, field)), value, field)
            after = day["state_after"]
            self.assertEqual(step.state.tolist(), [after["new_share"], after["trust"], *after["fatigue"],
                                                   after["seed_pool"], after["regime"]])


def list_to_array(row):
    import numpy as np

    return np.array(row, dtype=np.int64)
