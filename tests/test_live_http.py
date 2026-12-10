from concurrent.futures import ThreadPoolExecutor
import json
import os
import stat
import subprocess
import sys
import time
import unittest
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from support import ROOT, live_servers, scenario
from engine import replay
from model import rollout
from proxies import fitted_model, opening_state, scientific_modeler
from recsys10_store import KEYS, REGIMES


def get(base, route):
    with urlopen(base + route, timeout=5) as response:
        return json.load(response)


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
            result = subprocess.run(
                [sys.executable, "-X", "utf8", ROOT / "solution" / "solve.py",
                 "--console", console, "--plaza", plaza],
                capture_output=True, text=True, encoding="utf-8", timeout=10,
            )
            elapsed = time.perf_counter() - start
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertLess(elapsed, 2.0)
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
