#!/bin/sh
set -eu
for image in /logs/agent/browser/*.png /logs/agent/browser/*.jpg /logs/agent/browser/*.jpeg; do
    [ ! -f "$image" ] || rm -f -- "$image"
done
exec python3 /tests/grade.py
