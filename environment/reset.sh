#!/bin/sh
set -eu

db=${SMT_DB:-/var/lib/smt-ops/smt.db}
output=${SMT_OUTPUT:-/workspace/output}
supervisor=/run/smt-supervisor.sock
if [ -S "$supervisor" ]; then
    supervisorctl -c /etc/supervisord.conf stop bom_workbench procurement_hall settlement_desk
fi
rm -f "$db-wal" "$db-shm" "$output/purchase_plan.json" "$output/cost_summary.json"
install -m 0660 -o smt-service -g smt-service /opt/services/clean_state/baseline.db "$db.new"
mv -f "$db.new" "$db"
if [ -S "$supervisor" ]; then
    supervisorctl -c /etc/supervisord.conf start bom_workbench procurement_hall settlement_desk
fi
