#!/usr/bin/env bash
set -euo pipefail
umask 022

config=/etc/supervisor/conf.d/grid.conf
clean=/opt/services/clean_state
grid_db=/var/lib/grid-ops/grid.db
baseline=/var/lib/grid-ops/baseline.db
key=/var/lib/grid-ops/session.key

running=0
if [ -S /run/supervisor.sock ]; then
    supervisorctl -c "$config" stop ems exchange finance || true
    running=1
fi

rm -f -- "$grid_db-journal" "$grid_db-wal" "$grid_db-shm"
install -o grid-service -g grid-service -m 0660 "$clean/db/grid.db" "$grid_db.new"
mv -f -- "$grid_db.new" "$grid_db"
install -o root -g root -m 0400 "$clean/db/baseline.db" "$baseline.new"
mv -f -- "$baseline.new" "$baseline"
install -o root -g grid-service -m 0640 /dev/null "$key.new"
python3 -c 'import secrets; print(secrets.token_hex(32))' > "$key.new"
mv -f -- "$key.new" "$key"

install -d -o agent -g agent -m 0755 /workspace
rm -rf -- /workspace/docs /workspace/output /workspace/README.md
cp -a "$clean/workspace/." /workspace/
chown -R agent:agent /workspace
chmod 0755 /workspace
install -d -o agent -g grid-service -m 2775 /workspace/output

if [ "$running" -eq 1 ]; then
    supervisorctl -c "$config" start ems exchange finance
    for url in \
        http://127.0.0.1:8081/health \
        http://127.0.0.1:8082/health \
        http://127.0.0.1:8083/health
    do
        for _ in $(seq 1 30); do
            curl -fsS --max-time 2 "$url" >/dev/null 2>&1 && break
            sleep 0.5
        done
    done
fi
echo "RESET_COMPLETE"
