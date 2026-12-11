"""Create a clean FRAUD4 database or reset a running task transactionally."""
import argparse
from pathlib import Path

from environment.services import common as data

SCHEMA = (
    "CREATE TABLE identity(id INTEGER PRIMARY KEY CHECK(id=1), schema TEXT NOT NULL, "
    "catalog_sha256 TEXT NOT NULL)",
    "CREATE TABLE live(id INTEGER PRIMARY KEY CHECK(id=1), stage INTEGER NOT NULL, "
    "regime INTEGER NOT NULL, probes_used INTEGER NOT NULL, vip_violated INTEGER NOT NULL, "
    "revision INTEGER NOT NULL, draft TEXT NOT NULL, vip TEXT NOT NULL)",
    "CREATE TABLE stages(seq INTEGER PRIMARY KEY, stage INTEGER NOT NULL UNIQUE, "
    "regime INTEGER NOT NULL, policy TEXT NOT NULL, metrics TEXT NOT NULL)",
    "CREATE TABLE audit(id INTEGER PRIMARY KEY, kind TEXT NOT NULL, stage INTEGER NOT NULL, "
    "channel TEXT, payload TEXT NOT NULL)",
    "CREATE TABLE views(id INTEGER PRIMARY KEY, ts_ns INTEGER NOT NULL, stage INTEGER NOT NULL, "
    "after_audit_id INTEGER NOT NULL, portal TEXT NOT NULL, resource TEXT NOT NULL)",
    "CREATE TABLE signoffs(id INTEGER PRIMARY KEY, snapshot TEXT NOT NULL)",
)
APPEND_ONLY_TRIGGERS = tuple(
    f"CREATE TRIGGER {table}_no_{verb} BEFORE {verb.upper()} ON {table} "
    f"BEGIN SELECT RAISE(ABORT, '{table} is append-only'); END"
    for table in ("audit", "views")
    for verb in ("update", "delete")
)


def initial_live(catalog):
    return {"stage": 0, "regime": 0, "probes_used": 0, "vip_violated": 0,
            "revision": 0, "draft": catalog["draft"], "vip": catalog["vip"]}


def insert_live(db, catalog):
    baseline = initial_live(catalog)
    db.execute("INSERT INTO live VALUES(1,0,0,0,0,0,?,?)",
               (data.canonical(baseline["draft"]), data.canonical(baseline["vip"])))


def initialize(path, catalog=None):
    catalog = catalog if catalog is not None else data.load_catalog()
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with data.database(path, write=True, create=True) as db:
        for stmt in (*SCHEMA, *APPEND_ONLY_TRIGGERS):
            db.execute(stmt)
        db.execute("INSERT INTO identity VALUES(1,:schema,:catalog_sha256)", data.identity(catalog))
        insert_live(db, catalog)


def check_clean(db, catalog):
    data.check_identity(db, catalog)
    if (data.state(db) != initial_live(catalog) or data.stages(db)
            or data.audit_rows(db) or data.view_rows(db) or data.signoffs(db)):
        raise data.InfraError("Clean database baseline mismatch")


def reset(path, clean, output):
    catalog = data.load_catalog()
    with data.database(clean) as db:
        check_clean(db, catalog)
    with data.database(path, write=True) as db:
        data.check_identity(db, catalog)
        if output.is_symlink() or not output.is_dir():
            raise ValueError("Output must be a regular workspace directory")
        for name in (data.JSON_NAME, data.CSV_NAME):
            (output / name).unlink(missing_ok=True)
        for table in ("audit", "views"):
            for verb in ("update", "delete"):
                db.execute(f"DROP TRIGGER {table}_no_{verb}")
        for table in ("live", "stages", "audit", "views", "signoffs"):
            db.execute(f"DELETE FROM {table}")
        insert_live(db, catalog)
        for stmt in APPEND_ONLY_TRIGGERS:
            db.execute(stmt)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("path", nargs="?", type=Path, default=data.DB_PATH)
    parser.add_argument("--reset", action="store_true")
    parser.add_argument("--clean", type=Path, default=data.CLEAN_DB)
    parser.add_argument("--output", type=Path, default=data.OUTPUT_DIR)
    args = parser.parse_args()
    if args.reset:
        reset(args.path, args.clean, args.output)
    else:
        initialize(args.path)


if __name__ == "__main__":
    main()
