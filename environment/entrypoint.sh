#!/usr/bin/env bash
set -euo pipefail

install -d -o agent -g hotel-service -m 2775 /workspace/output
if [[ ! -f "$HOTEL_DB" || ! -f /var/lib/hotel-ops/baseline.db ]]; then
    /usr/local/bin/reset.sh
fi
/usr/bin/supervisord -c /etc/supervisor/conf.d/hotel.conf
for url in http://127.0.0.1:8081/health http://127.0.0.1:8082/health http://127.0.0.1:8083/health http://127.0.0.1:9222/json/version; do
    ready=0
    for _ in {1..60}; do
        if curl -fsS --max-time 2 "$url" >/dev/null 2>&1; then
            ready=1
            break
        fi
        sleep 0.5
    done
    if [[ "$ready" == 0 ]]; then
        echo "Service failed to start: $url" >&2
        exit 1
    fi
done
exec "$@"
