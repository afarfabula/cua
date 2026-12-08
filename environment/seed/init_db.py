"""Initialize the clean, unplayed enrollment database."""
import argparse
import os
import sqlite3
from contextlib import closing
from pathlib import Path

SCHEMA = """
CREATE TABLE state (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    stage INTEGER NOT NULL CHECK (stage BETWEEN 0 AND 2),
    branch TEXT CHECK (branch IN ('CALM_DRAW', 'SURGE_LOCKOUT')),
    probes INTEGER NOT NULL CHECK (probes BETWEEN 0 AND 4)
);
CREATE TABLE enrollment (
    student_id TEXT NOT NULL,
    section_id TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('LOCKED_REQUIRED', 'LOCKED_R1', 'ENROLLED_R2')),
    round_added INTEGER NOT NULL,
    PRIMARY KEY (student_id, section_id)
);
CREATE TABLE events (
    id INTEGER PRIMARY KEY,
    kind TEXT NOT NULL,
    payload TEXT NOT NULL
);
INSERT INTO state VALUES (1, 0, NULL, 0);
"""


def initialize(destination):
    path = Path(destination)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("xb"):
        pass
    try:
        with closing(sqlite3.connect(path)) as db, db:
            db.execute("PRAGMA journal_mode=WAL")
            db.executescript(SCHEMA)
            db.executemany("INSERT INTO enrollment VALUES (?, 'COURSE-REQ-01', 'LOCKED_REQUIRED', 0)",
                           [(student,) for student in ("S1", "S2", "S3")])
    except BaseException:
        path.unlink()
        raise
    os.chmod(path, 0o600)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("destination")
    initialize(parser.parse_args().destination)
