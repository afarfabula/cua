"""Build the baseline and grading anchors for a fresh factory session."""

import argparse
import json
from pathlib import Path

from environment.seed.history import build_history
from environment.seed.instance import BASE_BOM, CURVES, ECO, FINANCE, MAX_PILOTS, QUOTES, RULES, TARGETS, effective
from environment.services.store import initialize


def build():
    bom, curves = effective(BASE_BOM, CURVES)
    return {"quotes": QUOTES, "targets": TARGETS, "bom": bom, "curves": curves,
            "eco": ECO, "finance": FINANCE, "rules": RULES, "max_pilots": MAX_PILOTS,
            "history": build_history()}


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("db", type=Path)
    parser.add_argument("truth", type=Path)
    args = parser.parse_args()
    anchors = json.loads(Path(__file__).with_name("anchors.json").read_text(encoding="utf-8"))
    initialize(args.db, build())
    args.truth.write_text(json.dumps(anchors, indent=2) + "\n", encoding="utf-8", newline="\n")
