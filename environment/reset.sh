#!/usr/bin/env bash
set -euo pipefail

# Enroll services open a fresh connection per request. Replace data in one SQLite transaction.
python3 - <<'PY'
import os
from pathlib import Path

from environment.services.common import database, db_path, replace_rows, rows_from_db

with database(db_path(clean=True)) as clean:
    baseline = rows_from_db(clean)

with database(write=True) as db:
    db.execute("DELETE FROM events")
    replace_rows(db, baseline)
    db.execute("UPDATE state SET stage = 0, branch = NULL, probes = 0 WHERE id = 1")
    output = Path(os.environ.get("ENROLL_OUTPUT", "/workspace/output"))
    for name in ("course_enrollment.csv", "credit_audit.json"):
        (output / name).unlink(missing_ok=True)
PY
