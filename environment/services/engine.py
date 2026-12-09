"""Process boundary to the authoritative C99 implementation."""

import json
import os
from pathlib import Path
import subprocess


class InfraError(RuntimeError):
    """The task infrastructure cannot provide authoritative evidence."""


def run(*args):
    executable = "recsys10_engine.exe" if os.name == "nt" else "recsys10_engine"
    default = Path(__file__).resolve().parents[1] / "engine" / executable
    path = os.environ.get("RECSYS10_ENGINE", default)
    try:
        result = subprocess.run([str(path), *map(str, args)], capture_output=True,
                                check=True, timeout=10, encoding="utf-8")
        return json.loads(result.stdout)
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        raise InfraError(f"C99 engine failed ({args[0]}): {exc}") from exc


def replay(allocations):
    mode = "--replay" if len(allocations) == 4 else "--step"
    return run(mode, *(weight for action in allocations for weight in action))
