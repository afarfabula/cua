#!/usr/bin/env bash
set -euo pipefail
if [[ -d /logs/agent/browser ]]; then
  find /logs/agent/browser -type f \( -iname '*.png' -o -iname '*.jpg' -o -iname '*.jpeg' \) -delete
fi
exec python3 /tests/grade.py
