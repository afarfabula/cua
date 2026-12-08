#!/bin/sh
set -eu

if [ ! -f "${CLINIC_DB:-/var/lib/clinic9/clinic9.db}" ]; then
    /usr/local/bin/reset.sh
fi

start() {
    runuser -u clinicsvc -- python -m uvicorn "$1:app" --app-dir /opt/clinic9/services \
        --host 0.0.0.0 --port "$2" &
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

start desk_app 8081
desk_pid=$service_pid
start his_app 8082
his_pid=$service_pid
start audit_app 8083
audit_pid=$service_pid

wait_for_health 8081 "$desk_pid"
wait_for_health 8082 "$his_pid"
wait_for_health 8083 "$audit_pid"
exec "$@"
