#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
TARGET=/usr/local/bin/ap-healthcheck

cp "$SCRIPT_DIR/scripts/healthcheck.py" "$TARGET"
chmod +x "$TARGET"
echo "已安装: $TARGET"
