"""Fit on 8082 history and replan each morning using only live public HTTP."""

import argparse
import json
import os
from types import SimpleNamespace
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import numpy as np

from model import BUCKETS, MarkovModel, plan, state_vector


def request(base, route, payload=None, *, binary=False):
    data = None if payload is None else json.dumps(payload).encode("utf-8")
    req = Request(base.rstrip("/") + route, data=data,
                  headers={"Content-Type": "application/json"} if data is not None else {})
    try:
        with urlopen(req, timeout=5) as response:
            return response.read() if binary else json.load(response)
    except HTTPError as exc:
        raise RuntimeError(f"{route} rejected the request: {exc.read().decode('utf-8')}") from exc


def previous_steps(reports):
    return [SimpleNamespace(**row["t1_breakdown"]) for row in reports]


def solve(console, plaza):
    request(plaza, "/api/posts")
    charts = request(plaza, "/api/charts")["charts"]
    if {row["id"] for row in charts} != {"report_peak", "cohort_interest"}:
        raise RuntimeError("The public moderation chart catalog is incomplete")
    for chart in charts:
        if not request(plaza, chart["image"], binary=True).startswith(b"\x89PNG\r\n\x1a\n"):
            raise RuntimeError(f"The moderation chart {chart['id']} is not a PNG")
    snapshot = request(console, "/api/overview")
    model = MarkovModel.fit(snapshot["history"])
    warm_start = None
    alerts = request(plaza, "/api/alerts")["alerts"]
    while (day := snapshot["current_day"]) is not None:
        morning = snapshot["state"]
        if day > 1 and not any(row["day"] == day and row["kind"] == "moderator"
                               and row["regime_tag"] == morning["regime_tag"] for row in alerts):
            raise RuntimeError(f"The Day {day} moderator alert and console regime disagree")
        state = state_vector(morning)
        schedule = plan(model, state, 5-day, previous=previous_steps(snapshot["published_reports"]),
                        initial=warm_start)
        action = schedule[0]
        expected = model.step(state, action)
        result = request(console, "/api/publish", {
            "day": day, "ctrl_base": snapshot["ctrl_base"],
            "allocations": dict(zip(BUCKETS, map(int, action))),
        })["report"]
        if (not np.array_equal(expected.state, state_vector(result["state_after"]))
                or any(int(getattr(expected, key)) != value for key, value in result["t1_breakdown"].items())
                or int(expected.t0_clicks) != result["t0_clicks"]):
            raise RuntimeError(f"The fitted model disagrees with the Day {day} settlement")
        print(f"Day {day}: {action.tolist()} → {result['t1_breakdown']['net_value']}", flush=True)
        warm_start = schedule[1:]
        snapshot = request(console, "/api/overview")
        alerts = request(plaza, "/api/alerts")["alerts"]
    archived = request(console, "/api/archive", {})
    print(json.dumps(archived["receipt"], ensure_ascii=False, sort_keys=True))
    return archived["receipt"]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--console", default=os.environ.get("RECSYS10_CONSOLE_URL", "http://localhost:8082"))
    parser.add_argument("--plaza", default=os.environ.get("RECSYS10_PLAZA_URL", "http://localhost:8081"))
    args = parser.parse_args()
    solve(args.console, args.plaza)


if __name__ == "__main__":
    main()
