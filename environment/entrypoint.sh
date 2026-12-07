#!/usr/bin/env bash
set -euo pipefail

if [[ -z "${FRAUD_SESSION_SECRET:-}" ]]; then
  FRAUD_SESSION_SECRET="$(python3 -c 'import secrets; print(secrets.token_hex(32))')"
fi
export FRAUD_SESSION_SECRET

SERVICE_ROLE=vault PORT=8081 setpriv --reuid=fraudsvc --regid=fraudsvc --init-groups \
  python3 -m environment.services.app &
vault_pid=$!
SERVICE_ROLE=decision PORT=8082 setpriv --reuid=fraudsvc --regid=fraudsvc --init-groups \
  python3 -m environment.services.app &
decision_pid=$!
SERVICE_ROLE=monitor PORT=8083 setpriv --reuid=fraudsvc --regid=fraudsvc --init-groups \
  python3 -m environment.services.app &
monitor_pid=$!

cleanup() {
  kill "$vault_pid" "$decision_pid" "$monitor_pid" 2>/dev/null || true
}
trap cleanup EXIT
for port in 8081 8082 8083; do
  ready=0
  for attempt in {1..60}; do
    kill -0 "$vault_pid" "$decision_pid" "$monitor_pid"
    if curl --noproxy '*' --fail --silent --max-time 1 "http://127.0.0.1:$port/health" >/dev/null; then
      ready=1
      break
    fi
    sleep .2
  done
  if [[ "$ready" != 1 ]]; then
    echo "Portal on port $port failed to start" >&2
    exit 1
  fi
done
trap - EXIT
exec "$@"
