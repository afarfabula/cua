#!/usr/bin/env bash
set -euo pipefail
if [[ -d /logs/agent/browser ]]; then
  find /logs/agent/browser -type f \( -iname '*.png' -o -iname '*.jpg' -o -iname '*.jpeg' \) -delete
fi
here="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
root="$(dirname -- "$here")"
if [[ -d "$root/environment/seed" ]]; then
  export PYTHONPATH="$root${PYTHONPATH:+:$PYTHONPATH}"
else
  export PYTHONPATH="/opt/fraud${PYTHONPATH:+:$PYTHONPATH}"
fi
exec python3 "$here/grade.py" "$@"
