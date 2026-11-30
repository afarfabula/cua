#!/usr/bin/env bash
set -euo pipefail
umask 022

mkdir -p /var/log/supervisor /var/lib/grid-ops /workspace/output
chown root:grid-service /var/lib/grid-ops
chmod 0770 /var/lib/grid-ops
chown -R agent:agent /workspace
install -d -o agent -g grid-service -m 2775 /workspace/output

if [ ! -f "$GRID_DB_PATH" ] || [ ! -f "$BASELINE_DB_PATH" ] || [ ! -f /var/lib/grid-ops/session.key ]; then
    /usr/local/bin/reset.sh
fi

wait_for_http() {
    local url=$1
    for _ in $(seq 1 30); do
        if curl -fsS --max-time 2 "$url" >/dev/null 2>&1; then
            return 0
        fi
        sleep 0.5
    done
    printf 'Service did not become ready: %s\n' "$url" >&2
    return 1
}

if [ ! -f /var/run/grid_services_booted ]; then
    /usr/bin/supervisord -c /etc/supervisor/conf.d/grid.conf
    for url in \
        http://127.0.0.1:8081/health \
        http://127.0.0.1:8082/health \
        http://127.0.0.1:8083/health \
        http://127.0.0.1:9222/json/version
    do
        wait_for_http "$url"
    done
    touch /var/run/grid_services_booted
fi

exec "$@"
