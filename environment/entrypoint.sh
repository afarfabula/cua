#!/bin/sh
set -eu

install -d -m 2775 -o smt-service -g agent "${SMT_OUTPUT:-/workspace/output}"
if [ ! -f "${SMT_DB:-/var/lib/smt-ops/smt.db}" ]; then
    /usr/local/bin/reset.sh
fi
SMT_CHROMIUM=$(python -c 'from playwright.sync_api import sync_playwright; p = sync_playwright().start(); print(p.chromium.executable_path); p.stop()')
export SMT_CHROMIUM
/usr/bin/supervisord -c /etc/supervisord.conf

wait_for() {
    url=$1
    tries=0
    until curl --silent --fail --max-time 1 "$url" >/dev/null; do
        tries=$((tries + 1))
        if [ "$tries" -ge 50 ]; then
            echo "$url did not become ready" >&2
            supervisorctl -c /etc/supervisord.conf shutdown >/dev/null 2>&1 || true
            exit 1
        fi
        sleep 0.2
    done
}

for port in 8081 8082 8083; do
    wait_for "http://127.0.0.1:$port/health"
done
wait_for "http://127.0.0.1:9222/json/version"

exec "$@"
