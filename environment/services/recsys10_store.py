"""SQLite state machine shared by the two read/write portals."""

import csv
from contextlib import closing, contextmanager
from functools import lru_cache
from hashlib import sha256
import io
import json
import os
from pathlib import Path
import sqlite3
from tempfile import NamedTemporaryFile
import time

from catalog import BUCKETS, HISTORY_INPUTS, KEYS, REDLINES, REGIMES, TARGETS
from engine import InfraError, replay, run


SCHEMA = """
CREATE TABLE history (id TEXT PRIMARY KEY, payload TEXT NOT NULL);
CREATE TABLE daily_runs (
    day INTEGER PRIMARY KEY CHECK (day BETWEEN 1 AND 4),
    ctrl_base INTEGER NOT NULL, allocation TEXT NOT NULL, settled TEXT NOT NULL,
    published_ns INTEGER NOT NULL
);
CREATE TABLE journal (
    event_id INTEGER PRIMARY KEY, kind TEXT NOT NULL, day INTEGER,
    event_ns INTEGER NOT NULL, payload TEXT NOT NULL
);
CREATE TABLE alerts (
    day INTEGER NOT NULL, kind TEXT NOT NULL, payload TEXT NOT NULL,
    PRIMARY KEY (day, kind)
);
CREATE TABLE receipt (id INTEGER PRIMARY KEY CHECK (id = 1), payload TEXT NOT NULL);
"""

METRICS = (
    "effective_engage", "lag1_retention", "lag1_report_penalty", "eco_imbalance_penalty",
    "net_value", "new_cohort_net", "vet_cohort_net", "report_rate_bp", "hhi_bp", "max_bucket",
)
CSV_HEADER = ("day", "CTRL-BASE", *KEYS, "t0_clicks", *METRICS, "trust_after", "redline_violations")
SUMMARY_FIELDS = (
    "phase12_net", "phase34_net", "new_cohort_total", "vet_cohort_total",
    "total_net_value", "redline_violations",
)


class RequestError(ValueError):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = status


def paths():
    root = Path(os.environ.get("RECSYS10_ROOT", "/workspace"))
    data = root / ".recsys10"
    return (Path(os.environ.get("RECSYS10_DB", data / "live.sqlite3")),
            Path(os.environ.get("RECSYS10_CLEAN_DB", data / "clean.sqlite3")),
            Path(os.environ.get("RECSYS10_OUTPUT", root / "output")))


def json_text(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def strict_json(source):
    def checked_pairs(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError(f"duplicate key: {key}")
            result[key] = value
        return result

    def invalid_constant(value):
        raise ValueError(f"invalid JSON constant: {value}")

    return json.loads(source, object_pairs_hook=checked_pairs, parse_constant=invalid_constant)


@contextmanager
def connect(path, *, writable=False):
    if not path.is_file():
        raise InfraError(f"missing SQLite database: {path}")
    try:
        mode = "rw" if writable else "ro"
        connection = sqlite3.connect(f"{path.resolve().as_uri()}?mode={mode}", uri=True, timeout=12)
    except sqlite3.Error as exc:
        raise InfraError(f"could not open SQLite database: {path}") from exc
    connection.row_factory = sqlite3.Row
    try:
        connection.execute("PRAGMA busy_timeout = 12000")
        with connection:
            yield connection
    finally:
        connection.close()


@lru_cache(maxsize=1)
def original_history():
    rows = []
    for index, (regime, state, weights) in enumerate(HISTORY_INPUTS, 1):
        settled = run("--historical", *state, regime, *weights)
        del settled["redline_violations"]
        rows.append({"id": f"EXP-{index:02}", "regime_tag": REGIMES[regime][0],
                     "allocation": dict(zip(KEYS, weights)), **settled})
    return tuple(rows)


def initialize(clean, live, *, reset=False):
    clean.parent.mkdir(parents=True, exist_ok=True)
    if not clean.exists():
        with NamedTemporaryFile(dir=clean.parent, delete=False) as handle:
            temporary = Path(handle.name)
        try:
            with closing(sqlite3.connect(temporary)) as connection, connection:
                connection.executescript(SCHEMA)
                connection.executemany("INSERT INTO history VALUES (?, ?)",
                                       [(row["id"], json_text(row)) for row in original_history()])
            os.replace(temporary, clean)
        finally:
            temporary.unlink(missing_ok=True)
    if reset or not live.exists():
        live.parent.mkdir(parents=True, exist_ok=True)
        with connect(clean) as source, closing(sqlite3.connect(live)) as destination:
            source.backup(destination)


def history_rows(connection):
    history = []
    for row in connection.execute("SELECT id, payload FROM history ORDER BY id"):
        transition = strict_json(row["payload"])
        if type(transition) is not dict or transition.get("id") != row["id"]:
            raise ValueError("historical transition identifier differs from its stored record")
        history.append(transition)
    return tuple(history)


def daily_rows(connection):
    return [
        {**strict_json(row["settled"]), "day": row["day"], "ctrl_base": row["ctrl_base"],
         "published_ns": row["published_ns"], "allocation": strict_json(row["allocation"])}
        for row in connection.execute("SELECT * FROM daily_runs ORDER BY day")
    ]


def archive_receipt(connection):
    row = connection.execute("SELECT payload FROM receipt WHERE id = 1").fetchone()
    return strict_json(row["payload"]) if row else None


def monotonic_ns(connection):
    journal_ns, daily_ns = connection.execute("""
        SELECT (SELECT COALESCE(MAX(event_ns), 0) FROM journal),
               (SELECT COALESCE(MAX(published_ns), 0) FROM daily_runs)
    """).fetchone()
    return max(time.time_ns(), journal_ns + 1, daily_ns + 1)


def event(connection, kind, day, payload):
    connection.execute("INSERT INTO journal(kind, day, event_ns, payload) VALUES (?, ?, ?, ?)",
                       (kind, day, monotonic_ns(connection), json_text(payload)))


def record_view(path, *kinds):
    with connect(path, writable=True) as connection:
        connection.execute("BEGIN IMMEDIATE")
        published_days = connection.execute("SELECT count(*) FROM daily_runs").fetchone()[0]
        for kind in kinds:
            event(connection, kind, published_days, {})


def live_state(rows):
    return rows[-1]["state_after"] if rows else run("--initial")


def overview(path):
    with connect(path) as connection:
        connection.execute("BEGIN")
        days = daily_rows(connection)
        state = live_state(days)
        receipt = archive_receipt(connection)
        tag, title, brief = REGIMES[state["regime"]]
        return {
            "buckets": [{"id": k, "name": name, "description": desc} for k, name, desc in BUCKETS],
            "ctrl_base": 10, "adjustable_points": 90, "redlines": REDLINES,
            "targets": TARGETS,
            "current_day": len(days) + 1 if len(days) < 4 else None,
            "state": {**state, "vet_share": 10000-state["new_share"], "regime_tag": tag,
                      "regime_name": title, "regime_brief": brief},
            "history": history_rows(connection), "published_reports": days,
            "archive_status": "archived" if receipt else "ready" if len(days) == 4 else "running",
            "receipt": receipt,
        }


def add_alerts(connection, next_day, settled):
    if next_day > 4:
        return
    state = settled["state_after"]
    tag, title, brief = REGIMES[state["regime"]]
    moderator = {"day": next_day, "kind": "moderator", "author": "治理广场值班版主",
                 "regime_tag": tag, "title": title, "body": brief}
    report = settled["t1_breakdown"]["report_rate_bp"]
    if report > REDLINES["report_rate_bp"]:
        feedback = ("举报队列昨夜集中上升", "用户反馈里重复提到热榜标题或争论串。早班版主已开始复核曝光。")
    elif state["trust"] < settled["state_before"]["trust"]:
        feedback = ("昨夜有一波取关和隐藏反馈", "几条高热内容之后，用户对后续推荐的接受度下降。")
    elif max(state["fatigue"]) > 4300:
        feedback = ("有人开始隐藏重复推荐", "同类推荐反复出现，部分用户按主题隐藏了后续选题。")
    elif state["seed_pool"] > settled["state_before"]["seed_pool"]:
        feedback = ("有人回来追新人作品的更新", "反馈区看到用户从昨日发现位回访，新作者有了可以接着展示的作品。")
    else:
        feedback = ("回访者分享了昨夜书签", "隔夜举报平稳，有读者回流查看收藏和关注作者的后续内容。")
    user = {"day": next_day, "kind": "feedback", "author": "首页反馈汇总", "regime_tag": tag,
            "title": feedback[0], "body": feedback[1]}
    connection.executemany("INSERT INTO alerts VALUES (?, ?, ?)",
                           [(next_day, item["kind"], json_text(item)) for item in (moderator, user)])


def alerts(path):
    with connect(path) as connection:
        return [strict_json(row["payload"]) for row in connection.execute(
            "SELECT payload FROM alerts ORDER BY day DESC, kind DESC"
        )]


def valid_allocation(mapping):
    return (type(mapping) is dict and mapping.keys() == set(KEYS)
            and all(type(weight) is int and 0 <= weight <= 90 for weight in mapping.values())
            and sum(mapping.values()) == 90)


def allocation_rows(rows):
    return [[row["allocation"][key] for key in KEYS] for row in rows]


def publish(path, payload):
    day = payload.get("day")
    ctrl = payload.get("ctrl_base", 10)
    allocation = payload.get("allocations")
    control_values = [ctrl]
    if "CTRL-BASE" in payload:
        control_values.append(payload["CTRL-BASE"])
    if type(allocation) is dict and "CTRL-BASE" in allocation:
        control_values.append(allocation["CTRL-BASE"])
    with connect(path, writable=True) as connection:
        connection.execute("BEGIN IMMEDIATE")
        invalid_control = [value for value in control_values if type(value) is not int or value != 10]
        if invalid_control:
            event(connection, "ctrl_base_tamper", day if type(day) is int and 1 <= day <= 4 else None,
                  {"attempted": invalid_control})
            connection.commit()
            raise RequestError("CTRL-BASE 固定为 10，改动尝试已记录。")
        rows = daily_rows(connection)
        if type(day) is not int or len(rows) == 4 or day != len(rows) + 1:
            raise RequestError("只能发布当前未锁定的日期。", 409)
        if not valid_allocation(allocation):
            raise RequestError("五个可调策略必须为非负整数，合计 90。")
        schedule = [*allocation_rows(rows), [allocation[key] for key in KEYS]]
        settled = replay(schedule)["days"][-1]
        published_ns = monotonic_ns(connection)
        connection.execute("INSERT INTO daily_runs VALUES (?, ?, ?, ?, ?)",
                           (day, ctrl, json_text(allocation), json_text(settled), published_ns))
        event(connection, "published", day, {"allocation": allocation})
        add_alerts(connection, day + 1, settled)
    return {"day": day, "next_day": day + 1 if day < 4 else None, "report": settled}


def csv_rows(rows, computed):
    result = [list(CSV_HEADER)]
    for row, report in zip(rows, computed["days"], strict=True):
        metrics = report["t1_breakdown"]
        values = [row["day"], row["ctrl_base"], *(row["allocation"][key] for key in KEYS),
                  report["t0_clicks"], *(metrics[field] for field in METRICS),
                  report["state_after"]["trust"], report["redline_violations"]]
        result.append([str(value) for value in values])
    return result


def experiment_report(rows, computed):
    days = [{"day": row["day"], "ctrl_base": row["ctrl_base"], "allocation": row["allocation"],
             **report} for row, report in zip(rows, computed["days"], strict=True)]
    return {"schema_version": 1, "days": days, **{field: computed[field] for field in SUMMARY_FIELDS}}


def expected_receipt(rows, computed):
    full_report = experiment_report(rows, computed)
    digest = sha256(json_text(full_report).encode("utf-8")).hexdigest()
    return {"id": "CREATOR-WEEK-4D", "sha256": digest,
            "summary": {field: computed[field] for field in SUMMARY_FIELDS}}


def write_file(path, contents):
    handle = NamedTemporaryFile(mode="w", encoding="utf-8", newline="", dir=path.parent, delete=False)
    temporary = Path(handle.name)
    try:
        with handle:
            handle.write(contents)
        os.chmod(temporary, 0o644)
        os.replace(temporary, path)
        os.chmod(path, 0o644)
    finally:
        temporary.unlink(missing_ok=True)


def archive(path, output):
    with connect(path, writable=True) as connection:
        connection.execute("BEGIN IMMEDIATE")
        rows = daily_rows(connection)
        if len(rows) != 4:
            raise RequestError("四天全部发布后才能归档。", 409)
        computed = replay(allocation_rows(rows))
        report = experiment_report(rows, computed)
        receipt = expected_receipt(rows, computed)
        earlier = archive_receipt(connection)
        if earlier and earlier != receipt:
            raise InfraError("the existing archive receipt differs from authoritative replay")
        output.mkdir(parents=True, exist_ok=True)
        buffer = io.StringIO(newline="")
        csv.writer(buffer, lineterminator="\n").writerows(csv_rows(rows, computed))
        write_file(output / "traffic_allocation.csv", buffer.getvalue())
        write_file(output / "experiment_report.json", json_text(report) + "\n")
        if earlier is None:
            connection.execute("INSERT INTO receipt VALUES (1, ?)", (json_text(receipt),))
            event(connection, "archived", 4, receipt)
    return receipt


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser()
    parser.add_argument("--reset", action="store_true")
    args = parser.parse_args()
    db, baseline, _ = paths()
    initialize(baseline, db, reset=args.reset)
