#!/usr/bin/env bash
set -euo pipefail
umask 077
if [[ "$(id -u)" != 0 ]]; then
  echo "Run this script as root inside the travel task container" >&2
  exit 1
fi

exec python3 - <<'PY'
from environment.seed.init_db import AUDIT_TRIGGERS, read_catalog
from environment.services import common as data

catalog = read_catalog()
with data.database(data.CLEAN_DB) as clean:
    baseline = data.read_baseline(clean, catalog)
    if data.snapshot(clean) != baseline:
        raise data.InfraError("Clean baseline database contains unexpected state")

with data.database(write=True) as db:
    data.read_baseline(db, catalog)
    db.execute("DROP TRIGGER IF EXISTS audit_no_update")
    db.execute("DROP TRIGGER IF EXISTS audit_no_delete")
    for table in data.READ_TABLES:
        db.execute(f"DELETE FROM {table}")
    db.execute("DELETE FROM sqlite_sequence WHERE name IN ('audit', 'confirmations')")
    db.execute("UPDATE booking_state SET session_started=:session_started, wind_alert=:wind_alert",
               baseline["state"])
    db.execute("UPDATE meta SET polls_used=0 WHERE singleton=1")
    data.store_rival(db, "pending", [0, 0, 0])
    db.executemany("""INSERT INTO protected_bookings
                      (booking_id, status, day, slot, zone, party_size)
                      VALUES (:booking_id, :status, :day, :slot, :zone, :party_size)""",
                   baseline["protected_bookings"])
    for trigger in AUDIT_TRIGGERS:
        db.execute(trigger)
    if data.OUTPUT_DIR.is_symlink():
        raise OSError("Output directory must not be a symlink")
    for name in (data.CSV_NAME, data.GUEST_NAME):
        (data.OUTPUT_DIR / name).unlink(missing_ok=True)
PY
