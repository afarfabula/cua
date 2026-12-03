"""Batch protocol for the native replay and optimization executable."""

import os
import subprocess
from dataclasses import astuple
from pathlib import Path


def executable():
    return Path(os.environ.get("HOTEL_ENGINE", "/opt/services/engine/hotel_revpar_engine"))


def market_fields(m):
    return (*m.prices, *m.capacity, *m.demand, m.long_share, *m.cancellation, m.no_show,
            m.initial_rival, m.threshold, m.fixed_booked, m.static_rival, *m.mix, *m.conversion, *astuple(m.terms))


def action_fields(actions):
    return (len(actions), *(number for action in actions for number in action))


def execute(command, payload, engine):
    result = subprocess.run([str(engine or executable()), command], input="\n".join(payload) + "\n",
                            capture_output=True, text=True, check=True, timeout=30)
    return [tuple(map(int, row.split())) for row in result.stdout.splitlines()]


def encode(fields):
    return " ".join(map(str, fields))


def split_rows(rows, lengths):
    if len(rows) != sum(lengths) or any(len(row) != 11 for row in rows):
        raise ValueError("Invalid evaluation response")
    results, offset = [], 0
    for length in lengths:
        results.append(rows[offset:offset + length])
        offset += length
    return results


def decode_plan(row):
    return tuple(row[i:i + 3] for i in range(0, len(row), 3))


def run(command, jobs, engine=None):
    jobs = list(jobs)
    if not jobs:
        return []
    payload = [str(len(jobs))]
    for m, value in jobs:
        if command == "evaluate":
            fields = action_fields(value)
        elif command == "optimize_fixed":
            mode, action = value
            fields = (mode, int(action is not None), *(action or ()))
        else:
            fields = (value,)
        payload.append(encode((*market_fields(m), *fields)))
    rows = execute(command, payload, engine)
    if command != "evaluate":
        if len(rows) != len(jobs) or any(len(row) != 10 for row in rows):
            raise ValueError("Invalid optimization response")
        return [(row[0], decode_plan(row[1:])) for row in rows]
    return split_rows(rows, [len(plan) for _, plan in jobs])


def evaluate_hotel(markets, plans, engine=None):
    return run("evaluate", zip(markets, plans, strict=True), engine)


def optimize_hotel(markets, mode=0, fixed=None, engine=None):
    if fixed is None:
        solved = run("optimize", ((m, mode) for m in markets), engine)
    else:
        solved = run("optimize_fixed", ((m, (mode, action)) for m, action in zip(markets, fixed, strict=True)), engine)
    return sum(value for value, _ in solved), tuple(plan for _, plan in solved)
