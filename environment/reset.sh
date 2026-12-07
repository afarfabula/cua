#!/usr/bin/env bash
set -euo pipefail
umask 077
exec python -m environment.seed.init_db --reset "$@"
