#!/usr/bin/env bash
set -euo pipefail
if [[ -d /logs/agent/browser ]]; then
  find /logs/agent/browser -type f \( -iname '*.png' -o -iname '*.jpg' -o -iname '*.jpeg' \) -delete
fi
here="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
exec python3 "$here/grade.py" "$@"
