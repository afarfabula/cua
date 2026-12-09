#!/bin/sh
set -eu

database=${RECSYS10_DB:-/var/lib/recsys10/live.sqlite3}
baseline=${RECSYS10_CLEAN_DB:-/opt/recsys10/clean/clean.sqlite3}
output=${RECSYS10_OUTPUT:-/workspace/output}
install -d -o agent -g recsys -m 2770 "$output"
if [ -f "$database" ]; then
    python3 - "$baseline" "$database" <<'PY'
import sqlite3
import sys
from contextlib import closing
from pathlib import Path

with closing(sqlite3.connect(Path(sys.argv[1]).as_uri() + "?mode=ro", uri=True)) as source:
    with closing(sqlite3.connect(sys.argv[2], timeout=10)) as destination:
        source.backup(destination)
PY
    chown recsys:recsys "$database"
    chmod 0600 "$database"
else
    install -o recsys -g recsys -m 0600 "$baseline" "$database"
fi
rm -f -- "$output/traffic_allocation.csv" "$output/experiment_report.json"
