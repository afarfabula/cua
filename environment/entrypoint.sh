#!/bin/sh
set -eu
umask 022
install -d -o agent -g delivery-service -m 2775 /workspace/output
if [ ! -f /var/lib/delivery-ops/delivery.db ] || [ ! -f /var/lib/delivery-ops/baseline.db ]; then
    /usr/local/bin/reset.sh
fi
/usr/bin/supervisord -c /etc/supervisor/conf.d/delivery.conf
for url in http://127.0.0.1:8081/health http://127.0.0.1:8082/health http://127.0.0.1:8083/health http://127.0.0.1:9222/json/version; do
    ready=0
    for unused in $(seq 1 60); do
        if curl -fsS --max-time 2 "$url" >/dev/null 2>&1; then ready=1; break; fi
        sleep 0.5
    done
    if [ "$ready" -ne 1 ]; then echo "Service failed to start: $url" >&2; exit 1; fi
done
exec "$@"
