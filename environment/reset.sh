#!/usr/bin/env bash
set -euo pipefail

supervisor=(supervisorctl -c /etc/supervisor/conf.d/hotel.conf)
running=0
if [[ -S /var/run/supervisor.sock ]]; then
    "${supervisor[@]}" stop inventory pricing finance
    running=1
fi
rm -f -- "$HOTEL_DB" "${HOTEL_DB}-wal" "${HOTEL_DB}-shm" "${HOTEL_DB}-journal"
install -o hotel-service -g hotel-service -m 0660 /opt/hotel-clean/hotel.db "$HOTEL_DB"
install -m 0400 /opt/hotel-clean/hotel.db /var/lib/hotel-ops/baseline.db
rm -f -- /workspace/output/rate_allotment_plan.csv /workspace/output/revpar_summary.json
if [[ "$running" == 1 ]]; then
    "${supervisor[@]}" start inventory pricing finance
fi
