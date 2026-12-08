#!/bin/sh
set -eu

database=${CLINIC_DB:-/var/lib/clinic9/clinic9.db}
baseline=${CLINIC_CLEAN_DB:-/opt/clinic9/clean/clinic9.db}
output=${CLINIC_OUTPUT:-/workspace/output}
install -d -o agent -g clinicsvc -m 2770 "$output"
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
    chown clinicsvc:clinicsvc "$database"
    chmod 0600 "$database"
else
    install -o clinicsvc -g clinicsvc -m 0600 "$baseline" "$database"
fi
rm -f -- "$output/triage_schedule.csv" "$output/clinic_summary.json"
