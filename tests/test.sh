#!/usr/bin/env bash
set -euo pipefail
find /logs/agent/browser -type f \( -iname '*.png' -o -iname '*.jpg' -o -iname '*.jpeg' \) -delete 2>/dev/null || true
exec python3 /tests/grade.py
