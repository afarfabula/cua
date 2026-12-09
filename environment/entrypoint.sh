#!/bin/sh
set -eu

if [ ! -f "${RECSYS10_DB:-/var/lib/recsys10/live.sqlite3}" ]; then
    /usr/local/bin/reset.sh
fi

start() {
    runuser -u recsys -- python "/opt/recsys10/services/$1.py" &
    service_pid=$!
}

wait_for_health() {
    port=$1
    pid=$2
    count=0
    until curl --silent --fail --max-time 1 "http://127.0.0.1:$port/health" >/dev/null; do
        if ! kill -0 "$pid" 2>/dev/null || [ "$count" -ge 100 ]; then
            printf 'Service on port %s did not become healthy\n' "$port" >&2
            exit 1
        fi
        count=$((count + 1))
        sleep 0.2
    done
}

start plaza_app
plaza_pid=$service_pid
start console_app
console_pid=$service_pid

wait_for_health 8081 "$plaza_pid"
wait_for_health 8082 "$console_pid"
exec "$@"
