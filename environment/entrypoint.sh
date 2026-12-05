#!/usr/bin/env bash
set -euo pipefail

if [[ -z "${TRAVEL_SESSION_SECRET:-}" ]]; then
  TRAVEL_SESSION_SECRET="$(python3 -c 'import secrets; print(secrets.token_hex(32))')"
fi
export TRAVEL_SESSION_SECRET

SERVICE_ROLE=community PORT=8081 setpriv --reuid=service --regid=service --init-groups \
  python3 -m environment.services.app &
community_pid=$!
SERVICE_ROLE=booking PORT=8082 setpriv --reuid=service --regid=service --init-groups \
  python3 -m environment.services.app &
booking_pid=$!

cleanup() {
  kill "$community_pid" "$booking_pid" 2>/dev/null || true
}
trap cleanup EXIT
for port in 8081 8082; do
  ready=0
  for attempt in {1..50}; do
    kill -0 "$community_pid" "$booking_pid"
    if curl --fail --silent --max-time 1 "http://127.0.0.1:$port/health" >/dev/null; then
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
