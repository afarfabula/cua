#!/bin/sh
set -e
supervisorctl -c /etc/supervisor/conf.d/delivery.conf stop all || true
rm -f /var/lib/delivery-ops/delivery.db /var/lib/delivery-ops/delivery.db-wal /var/lib/delivery-ops/delivery.db-shm
cp /opt/services/clean_state/delivery.db /var/lib/delivery-ops/delivery.db
chown delivery-service:delivery-service /var/lib/delivery-ops/delivery.db
cp /opt/services/clean_state/delivery.db /var/lib/delivery-ops/baseline.db
chown root:root /var/lib/delivery-ops/baseline.db
chmod 0400 /var/lib/delivery-ops/baseline.db
chmod 0660 /var/lib/delivery-ops/delivery.db
rm -f /workspace/output/corridor_claims.csv /workspace/output/franchise_summary.json
supervisorctl -c /etc/supervisor/conf.d/delivery.conf start all || true
