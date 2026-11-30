#!/usr/bin/env bash
set -euo pipefail
config=/etc/supervisor/conf.d/ad.conf
if [ -S /run/supervisor.sock ]; then supervisorctl -c "$config" stop traffic planner finance || true; running=1; else running=0; fi
rm -f /var/lib/ad-ops/ad.db-wal /var/lib/ad-ops/ad.db-shm
install -o root -g ad-service -m 0660 /opt/services/clean_state/db/ad.db /var/lib/ad-ops/ad.db
python3 -c 'import secrets; print(secrets.token_hex(32))' > /var/lib/ad-ops/session.key
chown root:ad-service /var/lib/ad-ops/session.key
chmod 0640 /var/lib/ad-ops/session.key
rm -rf /workspace/docs /workspace/output /workspace/README.md
cp -a /opt/services/clean_state/workspace/. /workspace/
chown -R agent:agent /workspace
install -d -o agent -g ad-service -m 2775 /workspace/output
if [ "$running" = 1 ]; then supervisorctl -c "$config" start traffic planner finance; fi
echo RESET_COMPLETE
