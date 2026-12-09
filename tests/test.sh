#!/bin/sh
set -eu
rm -f -- /logs/agent/browser/*.png /logs/agent/browser/*.jpg /logs/agent/browser/*.jpeg
exec python3 /tests/grade.py
