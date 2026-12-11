#!/bin/sh
# Harbor starts the agent once the container is running; the entrypoint's service
# boot loop may still be in progress, so wait for all three desks before solving.
i=0
until curl -fsS http://127.0.0.1:8081/health >/dev/null 2>&1 \
   && curl -fsS http://127.0.0.1:8082/health >/dev/null 2>&1 \
   && curl -fsS http://127.0.0.1:8083/health >/dev/null 2>&1; do
  i=$((i + 1))
  [ "$i" -gt 60 ] && break
  sleep 1
done
exec python3 "$(dirname "$0")/solve.py" "$@"
