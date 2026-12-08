#!/usr/bin/env bash
set -euo pipefail

if [[ -z "${ENROLL_SESSION_SECRET:-}" ]]; then
  ENROLL_SESSION_SECRET="$(python3 -c 'import secrets; print(secrets.token_hex(32))')"
fi
export ENROLL_SESSION_SECRET
pids=()
for service in forum:8081 portal:8082 audit:8083; do
  SERVICE_ROLE="${service%:*}" PORT="${service#*:}" \
    setpriv --reuid=enrollsvc --regid=enrollsvc --init-groups \
    python3 -m environment.services.app &
  pids+=("$!")
done
cleanup() { kill "${pids[@]}" 2>/dev/null || true; }
trap cleanup EXIT
for port in 8081 8082 8083; do
  ready=0
  for attempt in {1..60}; do
    kill -0 "${pids[@]}"
    if curl --noproxy '*' --fail --silent --max-time 1 "http://127.0.0.1:$port/health" >/dev/null; then
      ready=1
      break
    fi
    sleep .2
  done
  if [[ "$ready" != 1 ]]; then
    echo "Enrollment service on port $port failed to start" >&2
    exit 1
  fi
done
trap - EXIT
exec "$@"
