#!/bin/sh
set -eu
supervisord -c /opt/services/supervisord.conf
python3 - <<'PY'
import time
from urllib.error import URLError
from urllib.request import urlopen

end = time.monotonic() + 45
for port, endpoint in [(8081, "/health"), (8082, "/health"), (8083, "/health"), (9222, "/json/version")]:
    while True:
        try:
            with urlopen(f"http://127.0.0.1:{port}{endpoint}", timeout=1) as response:
                if response.status == 200:
                    break
        except (OSError, URLError):
            if time.monotonic() >= end:
                raise SystemExit(f"Service at {port}{endpoint} did not become ready")
            time.sleep(0.15)
PY
exec "$@"
