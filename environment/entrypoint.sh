#!/usr/bin/env bash
set -euo pipefail
mkdir -p /var/log/supervisor /var/lib/ad-ops /workspace/output
if [ ! -f /var/lib/ad-ops/session.key ]; then /usr/local/bin/reset.sh; fi
if [ ! -f /var/run/ad_services_booted ]; then
 /usr/bin/supervisord -c /etc/supervisor/conf.d/ad.conf
 for port in 8081 8082 8083; do
  ready=0
  for _ in $(seq 1 30); do if curl -fsS "http://127.0.0.1:$port/health" >/dev/null; then ready=1; break; fi; sleep .5; done
  [ "$ready" = 1 ] || exit 1
 done
 touch /var/run/ad_services_booted
fi
exec "$@"
