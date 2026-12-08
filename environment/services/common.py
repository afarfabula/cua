"""Shared enrollment domain, audit journal, and COURSE5 adapter."""
import csv
import json
import os
import sqlite3
import subprocess
import tempfile
from collections import Counter
from contextlib import contextmanager
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
STUDENTS = ("S1", "S2", "S3")
LOCKED = "COURSE-REQ-01"
DAYS = ("Mon", "Tue", "Wed", "Thu", "Fri")
BUILDINGS = ("N-A", "N-B", "S-A", "S-B", "E-LAB")
CATEGORIES = ("REQ", "GEN", "LAB")
STYLES = ("lecture", "seminar", "studio")
POOLS = ("REGULAR", "HOT", "NICHE")
PUBLIC_FIELDS = (
    "section_id", "course_code", "title", "category", "eligible_students", "credits", "time_slot",
    "building", "reputation", "depth", "project_weight", "workload", "class_size", "style", "domain",
    "language_listed", "exam_listed", "heat", "pool_tag", "open_status", "capacity", "enrolled_count",
)
CSV_FIELDS = ("student_id", "section_id", "course_code", "title", "category", "credits",
              "time_slot", "building", "status", "round_added")

# Fictional scenario login published in /workspace/README.md.
SCENARIO_LOGIN = {"username": "advisor_lin", "password": "CampusEnroll!2026"}
PROFILES = {
    "S1": {"name": "陈驰", "track": "物理转计算机", "prior": ["高等数学", "线性代数", "大学物理"],
           "profile_training": ["Tue-S2"]},
    "S2": {"name": "林书瑶", "track": "金融转数据科学", "prior": ["微观经济学", "概率统计"]},
    "S3": {"name": "周明远", "track": "法学双学位人工智能", "prior": ["逻辑学", "Python入门"]},
}


class InfraError(RuntimeError):
    """A missing or invalid verifier dependency."""


class RuleError(ValueError):
    """An enrollment request that cannot be applied."""


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def load_catalog(path=None):
    path = path or ROOT / "seed" / "catalog.json"
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        catalog = {row["section_id"]: row for row in raw}
        if len(raw) != 46 or len(catalog) != 46 or LOCKED not in catalog:
            raise ValueError("catalog section count")
        for row in raw:
            for field in PUBLIC_FIELDS[:-3] + ("capacity", "prerequisites", "true_language", "true_exam", "round2_release"):
                if field not in row:
                    raise ValueError(f"missing catalog field {field}")
            if (row["category"] not in CATEGORIES or row["style"] not in STYLES
                    or row["pool_tag"] not in POOLS or row["building"] not in BUILDINGS
                    or not row["eligible_students"] or not set(row["eligible_students"]) <= set(STUDENTS)):
                raise ValueError(f"invalid section {row['section_id']}")
            day, period = row["time_slot"].split("-")
            if day not in DAYS or period not in {"S1", "S2", "S3", "S4"}:
                raise ValueError(f"invalid period {row['time_slot']}")
        if sum(row["round2_release"] for row in raw) != 3:
            raise ValueError("golden section count")
    except (OSError, ValueError, AttributeError, KeyError, TypeError) as error:
        raise InfraError(f"catalog: {error}") from error
    return catalog


def db_path(clean=False):
    if clean:
        return Path(os.environ.get("ENROLL_CLEAN_DB", "/opt/enroll/clean/enrollment.db"))
    return Path(os.environ.get("ENROLL_DB", "/var/lib/enroll/enrollment.db"))


@contextmanager
def database(path=None, *, write=False):
    path = path or db_path()
    if not path.is_file():
        raise InfraError(f"missing enrollment database: {path}")
    try:
        uri = path.resolve().as_uri() + ("?mode=rw" if write else "?mode=ro")
        with sqlite3.connect(uri, uri=True, timeout=10, isolation_level=None) as db:
            db.row_factory = sqlite3.Row
            db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            try:
                yield db
            except BaseException:
                db.rollback()
                raise
            else:
                db.commit()
    except sqlite3.Error as error:
        raise InfraError(f"enrollment database: {error}") from error
    finally:
        if "db" in locals():
            db.close()


def journal(db, kind, payload):
    db.execute("INSERT INTO events(kind, payload) VALUES (?, ?)", (kind, canonical(payload)))


def state(db):
    row = db.execute("SELECT stage, branch, probes FROM state WHERE id=1").fetchone()
    if row is None:
        raise InfraError("missing enrollment state")
    return dict(row)


def rows_from_db(db):
    return [dict(row) for row in db.execute(
        "SELECT student_id, section_id, status, round_added FROM enrollment ORDER BY student_id, section_id")]


def protected_rows():
    return [dict(student_id=u, section_id=LOCKED, status="LOCKED_REQUIRED", round_added=0) for u in STUDENTS]


def schedule(rows):
    return {u: sorted(row["section_id"] for row in rows if row["student_id"] == u) for u in STUDENTS}


def engine_call(data):
    path = Path(os.environ.get("ENROLL_ENGINE", "/opt/enroll/bin/course_engine"))
    if not path.is_file():
        raise InfraError(f"missing COURSE5 engine: {path}")
    try:
        result = subprocess.run([str(path.resolve())], input=data, text=True, encoding="ascii",
                                capture_output=True, timeout=8, check=True)
        return json.loads(result.stdout)
    except (OSError, subprocess.SubprocessError, ValueError) as error:
        raise InfraError(f"COURSE5 engine: {error}") from error


def evaluate(catalog, plan, probes=0, branch=None):
    ids = {sid: i for i, sid in enumerate(sorted(catalog))}
    data = ["SCORE", f"{probes} {30 if branch == 'SURGE_LOCKOUT' else 0}"]
    for u in STUDENTS:
        data.append(str(len(plan[u])))
        for sid in plan[u]:
            row = catalog[sid]
            day, period = row["time_slot"].split("-")
            values = (ids[sid], CATEGORIES.index(row["category"]), row["credits"],
                      DAYS.index(day) * 4 + int(period[1]) - 1, BUILDINGS.index(row["building"]),
                      row["reputation"], row["depth"], row["project_weight"], row["workload"],
                      STYLES.index(row["style"]), row["class_size"], int(row["domain"] == "law_ethics"),
                      int(bool(set(row["prerequisites"].get(u, ())) - set(PROFILES[u]["prior"]))),
                      int(row["true_language"] == "EN" and row["true_exam"] == "closed_book"),
                      int(sid == LOCKED))
            data.append(" ".join(map(str, values)))
    return engine_call("\n".join(data))


def lottery(catalog, picks):
    ids = sorted(catalog)
    data = ["LOTTERY"]
    for index, u in enumerate(STUDENTS):
        for sid in picks[u]:
            c = catalog[sid]
            data.append(f"{index} {ids.index(sid)} {c['heat']} {POOLS.index(c['pool_tag'])}")
    risks = sorted((sid for sid in ids if catalog[sid]["pool_tag"] == "NICHE"),
                   key=lambda sid: (-catalog[sid]["heat"], sid))[:2]
    if len(risks) != 2:
        raise InfraError("lottery risk pool requires two sections")
    data.append(" ".join(str(ids.index(sid)) for sid in risks))
    result = engine_call("\n".join(data))
    result["dropped"] = [[STUDENTS[u], ids[i]] for u, i in result["dropped"]]
    result["cancelled"] = [ids[i] for i in result["cancelled"]]
    result["release_status"] = "OPEN_R2" if result["branch"] == "CALM_DRAW" else "CLOSED_QUOTA"
    return result


def open_status(row, stage, outcome=None):
    sid = row["section_id"]
    if sid == LOCKED:
        return "LOCKED_REQUIRED"
    if outcome and sid in outcome["cancelled"]:
        return "CANCELLED"
    if row["round2_release"]:
        return "WAITLIST_R2" if not stage else outcome["release_status"]
    return "OPEN_R1" if not stage else "OPEN_R2"


def public_catalog(catalog, current, rows, outcome):
    counts = Counter(row["section_id"] for row in rows)
    return [
        {field: row[field] for field in PUBLIC_FIELDS if field in row} |
        {"open_status": open_status(row, current["stage"], outcome),
         "enrolled_count": counts[row["section_id"]]}
        for row in catalog.values()
    ]


def validate_plan_shape(plan, catalog, *, complete):
    if not isinstance(plan, dict) or set(plan) != set(STUDENTS):
        raise RuleError("请为三名学生分别提供课表")
    counts = Counter()
    for u, choices in plan.items():
        if (not isinstance(choices, list) or not all(isinstance(sid, str) for sid in choices)
                or len(choices) > 5 or (complete and len(choices) != 5) or len(set(choices)) != len(choices)):
            raise RuleError(f"{u} 须填写规定数量的不同班次")
        for sid in choices:
            if sid == LOCKED or sid not in catalog or u not in catalog[sid]["eligible_students"]:
                raise RuleError(f"{u} 不可选 {sid}")
        counts.update(choices)
    if any(counts[sid] > catalog[sid]["capacity"] for sid in counts):
        raise RuleError("班次容量不足")
    return {u: sorted(plan[u]) for u in STUDENTS}


def first_round(plan, catalog):
    picks = validate_plan_shape(plan, catalog, complete=True)
    if any(open_status(catalog[sid], 0) != "OPEN_R1" for ids in picks.values() for sid in ids):
        raise RuleError("一轮只能提交已开放班次")
    outcome = lottery(catalog, picks)
    rows = protected_rows()
    for u, choices in picks.items():
        for sid in choices:
            if [u, sid] not in outcome["dropped"] and sid not in outcome["cancelled"]:
                rows.append(dict(student_id=u, section_id=sid, status="LOCKED_R1", round_added=1))
    return picks, outcome, sorted(rows, key=lambda row: (row["student_id"], row["section_id"]))


def second_round(plan, catalog, prior_rows, outcome):
    picks = validate_plan_shape(plan, catalog, complete=True)
    rows = [dict(row) for row in prior_rows]
    for u, choices in picks.items():
        retained = {row["section_id"] for row in rows if row["student_id"] == u and row["status"] == "LOCKED_R1"}
        if not retained <= set(choices):
            raise RuleError(f"{u} 必须保留所有一轮锁定班次")
        for sid in sorted(set(choices) - retained):
            if open_status(catalog[sid], 1, outcome) != "OPEN_R2" or [u, sid] in outcome["dropped"]:
                raise RuleError(f"{u} 二轮不可选 {sid}")
            rows.append(dict(student_id=u, section_id=sid, status="ENROLLED_R2", round_added=2))
    return picks, sorted(rows, key=lambda row: (row["student_id"], row["section_id"]))


def replace_rows(db, rows):
    db.execute("DELETE FROM enrollment")
    db.executemany("INSERT INTO enrollment VALUES (:student_id, :section_id, :status, :round_added)", rows)


def last_outcome(db):
    row = db.execute("SELECT payload FROM events WHERE kind='round1' ORDER BY id DESC LIMIT 1").fetchone()
    return json.loads(row["payload"])["outcome"] if row else None


def csv_rows(catalog, rows):
    return [{field: row[field] if field in row else catalog[row["section_id"]][field]
             for field in CSV_FIELDS} for row in rows]


def audit_document(catalog, rows, current):
    plan = schedule(rows)
    return {"schema_version": "1.0", "round_committed": current["stage"],
            "lottery_branch": current["branch"], "schedule": plan,
            "metrics": evaluate(catalog, plan, current["probes"], current["branch"])}


def export_document(name, value):
    folder = Path(os.environ.get("ENROLL_OUTPUT", "/workspace/output"))
    path = folder / name
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", newline="", dir=folder,
                                         prefix=".enroll-", delete=False) as file:
            temporary = Path(file.name)
            if name.endswith(".csv"):
                writer = csv.DictWriter(file, fieldnames=CSV_FIELDS, lineterminator="\n")
                writer.writeheader()
                writer.writerows(value)
            else:
                json.dump(value, file, ensure_ascii=False, indent=2, allow_nan=False)
                file.write("\n")
        os.chmod(path.parent / temporary.name, 0o644)
        os.replace(temporary, path)
        os.chmod(path, 0o644)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
