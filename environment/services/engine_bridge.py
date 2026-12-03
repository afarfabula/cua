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
        fields = action_fields(value) if command == "evaluate" else (value,)
        payload.append(encode((*market_fields(m), *fields)))
    rows = execute(command, payload, engine)
    if command == "optimize":
        if len(rows) != len(jobs) or any(len(row) != 10 for row in rows):
            raise ValueError("Invalid optimization response")
        return [(row[0], decode_plan(row[1:])) for row in rows]
    return split_rows(rows, [len(plan) for _, plan in jobs])


def evaluate_hotel(markets, plans, engine=None):
    plans = tuple(plans)
    payload = ["1"]
    for m, actions in zip(markets, plans, strict=True):
        payload.append(encode((*market_fields(m), *action_fields(actions))))
    return split_rows(execute("evaluate_hotel", payload, engine), [len(plan) for plan in plans])


def optimize_hotel(markets, mode=0, fixed=(None, None, None), engine=None):
    payload = ["1", str(mode)]
    for m, action in zip(markets, fixed, strict=True):
        payload.append(encode((*market_fields(m), int(action is not None), *(action or ()))))
    rows = execute("optimize_hotel", payload, engine)
    if len(rows) != 1 or len(rows[0]) != 28:
        raise ValueError("Invalid hotel optimization response")
    row = rows[0]
    return row[0], tuple(decode_plan(row[i:i + 9]) for i in (1, 10, 19))
