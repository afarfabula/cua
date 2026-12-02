"""Batch protocol for the native replay and optimization executable."""

import os
import subprocess
from dataclasses import astuple
from pathlib import Path


def executable():
    return Path(os.environ.get("HOTEL_ENGINE", "/opt/services/engine/hotel_revpar_engine"))


def run(command, jobs, engine=None):
    jobs = list(jobs)
    if not jobs:
        return []
    payload = [str(len(jobs))]
    lengths = []
    for m, value in jobs:
        fields = (*m.prices, *m.capacity, *m.demand, m.long_share, *m.cancellation, m.no_show,
                  m.initial_rival, m.threshold, m.fixed_booked, m.static_rival, *m.mix, *m.conversion, *astuple(m.terms))
        if command == "evaluate":
            lengths.append(len(value))
            fields += (len(value), *(number for action in value for number in action))
        else:
            fields += (value,)
        payload.append(" ".join(map(str, fields)))
    result = subprocess.run([str(engine or executable()), command], input="\n".join(payload) + "\n",
                            capture_output=True, text=True, check=True, timeout=30)
    rows = [tuple(map(int, row.split())) for row in result.stdout.splitlines()]
    if command == "optimize":
        if len(rows) != len(jobs) or any(len(row) != 10 for row in rows):
            raise ValueError("Invalid optimization response")
        return [(row[0], tuple(row[i:i + 3] for i in (1, 4, 7))) for row in rows]
    if len(rows) != sum(lengths) or any(len(row) != 11 for row in rows):
        raise ValueError("Invalid evaluation response")
    results, offset = [], 0
    for length in lengths:
        results.append(rows[offset:offset + length])
        offset += length
    return results
