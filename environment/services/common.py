"""Shared persistence, deterministic engine integration, and export formatting."""
import csv
import hashlib
import io
import json
import os
import sqlite3
import subprocess
import tempfile
import time
from contextlib import contextmanager
from functools import lru_cache
from pathlib import Path

from fastapi import FastAPI, HTTPException

ROOT = Path(__file__).resolve().parents[1]
DAYS = ("D1", "D2", "D3", "D4", "D5")
SLOTS = ("B", "L", "D", "SNACK")
GROUPS = ("GRP-GLU", "GRP-GOUT", "GRP-SLIM", "GRP-PREG")
FIXED = "MEAL-BASE-01"
REPEAT_RULE = "同一学员组，相邻两天（含 D2→D3）的午餐/晚餐不得出现相同的 `main_dish_family`（即 `families(D_t, {L,D}) ∩ families(D_{t+1}, {L,D}) = ∅`）。"
CSV_FIELDS = (
    "group_id", "group_name", "day", "phase", "meal_slot", "dish_id", "dish_name",
    "ingredient_category", "main_dish_family", "flavor_tag", "allergen_tags",
    "kcal", "protein_g", "gl", "purine_mg", "is_protected",
)
VIOLATION_FIELDS = (
    "allergy_violations", "nutrition_bound_violations", "consecutive_repeat_violations",
    "outage_violations", "rejection_violations",
)
JSON_FIELDS = (
    "schema_version", "audit_report_id", "phase1_lock_id", "plan_revision",
    "protected_meal", "violation_counts", "daily_totals", "cohort_satisfaction",
    "total_satisfaction", "slot_counts",
)
MESSAGES = {
    "GRP-GLU": "乳糖不耐，避开所有带 DAIRY 标签的菜品。",
    "GRP-GOUT": "海鲜过敏（SEAFOOD）。补充：忌老火浓汤及高浓缩汤底（OLD_BROTH）。",
    "GRP-SLIM": "拒吃油炸高脂菜品（DEEP_FRIED）。",
    "GRP-PREG": "忌生冷（RAW_COLD）及高咖啡因（HIGH_CAFFEINE）。",
}


def database_path():
    return Path(os.getenv("HEALTH_CAMP_DB_PATH", "/var/lib/health-camp/health_camp.db"))


def engine_path():
    return os.getenv("HEALTH_CAMP_ENGINE_BIN", str(ROOT / "engine/meal_engine"))


def docs_path():
    return Path(os.getenv("HEALTH_CAMP_WORKSPACE", str(ROOT / "workspace_init")))


def output_path():
    return Path(os.getenv("HEALTH_CAMP_OUTPUT_DIR", "/workspace/output"))


def encode(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def digest(value):
    return hashlib.sha256(encode(value).encode()).hexdigest()


@contextmanager
def connect(path=None, *, write=False):
    uri = (path or database_path()).resolve().as_uri() + ("?mode=rw" if write else "?mode=ro")
    db = sqlite3.connect(uri, uri=True, timeout=10)
    db.row_factory = sqlite3.Row
    try:
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
        yield db
        if write:
            db.commit()
    finally:
        db.close()


def meta(db, key):
    return json.loads(db.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()[0])


def set_meta(db, key, value):
    db.execute("UPDATE meta SET value=? WHERE key=?", (encode(value), key))


def lock_for(db, phase):
    return db.execute(
        "SELECT * FROM phase_locks WHERE phase=? ORDER BY plan_revision DESC LIMIT 1", (phase,)
    ).fetchone()


def audit(db, event_type, resource_key, channel="api"):
    previous = db.execute("SELECT COALESCE(MAX(ts_ns),0) FROM audit_events").fetchone()[0]
    ts = max(time.time_ns(), previous + 1)
    db.execute("INSERT INTO audit_events VALUES (?,?,?,?,?)",
               (event_type, resource_key, channel, ts, meta(db, "plan_revision")))
    return ts


def channel(request):
    return "ui" if request.headers.get("sec-fetch-mode") else "api"


@lru_cache
def load_catalog(binary):
    return json.loads(subprocess.check_output([binary, "--catalog"], timeout=5))


def catalog():
    return load_catalog(engine_path())


def snapshot(db):
    plan = {group: {day: {} for day in DAYS} for group in GROUPS}
    for group, day, slot, dish in db.execute("SELECT group_id,day,meal_slot,dish_id FROM plan_slots"):
        plan[group][day][slot] = dish
    fixed = db.execute("SELECT data FROM protected_meal WHERE dish_id=?", (FIXED,)).fetchone()
    return {
        "plan": plan,
        "protected_meal": json.loads(fixed[0]) if fixed else {},
        "locked": lock_for(db, "PHASE1") is not None,
        "feedback": meta(db, "feedback"),
        "outage_categories": meta(db, "outage_categories"),
    }


def phase1_snapshot(state):
    return {
        "plan": {g: {d: state["plan"][g][d] for d in DAYS[:2]} for g in GROUPS},
        "protected_meal": state["protected_meal"],
    }


def evaluate(state):
    result = subprocess.run([engine_path()], input=encode(state), text=True,
                            capture_output=True, check=True, timeout=5)
    return json.loads(result.stdout)


LIMITS = {"tasting_previews": 4, "finalizations": 6, "verifications": 6, "exports": 6}
SCORE_FIELDS = ("cohort_satisfaction", "total_satisfaction")


def safety_metrics(metrics):
    fields = ("protected_intact", "protected_slots_count", "filled_editable_slots",
              "filled_by_cohort", *VIOLATION_FIELDS, "violations", "daily_totals")
    return {key: metrics[key] for key in fields}


def taste_feedback(plan, dishes):
    lookup = {dish["dish_id"]: dish for dish in dishes}
    feedback = {}
    for group, days in plan.items():
        mains = (lookup[days[day][slot]] for day in ("D2", "D1") for slot in ("D", "L"))
        rejected = max(mains, key=lambda dish: dish["sodium_mg"])
        warmth = sum(lookup[days[day][slot]]["warmth_index"] for day in DAYS[:2] for slot in SLOTS[:3])
        if warmth >= 34:
            flavor = "STEAMED_LIGHT"
        else:
            flavor = "WARM_BROTH" if group in ("GRP-GOUT", "GRP-PREG") else "ROAST_SAVORY"
        feedback[group] = {"rejected_dish_id": rejected["dish_id"], "preferred_boost": flavor}
    return feedback


def latest_verification(db, revision, snapshot_digest=None):
    query = "SELECT * FROM qc_verifications WHERE plan_revision=?"
    parameters = [revision]
    if snapshot_digest is not None:
        query += " AND snapshot_digest=?"
        parameters.append(snapshot_digest)
    return db.execute(query + " ORDER BY ts_ns DESC LIMIT 1", parameters).fetchone()


def rows_for(state, data):
    dishes = {d["dish_id"]: d for d in data["dishes"]}
    names = {g["group_id"]: g["group_name"] for g in data["cohorts"]}
    for group in GROUPS:
        for day in DAYS:
            for slot in SLOTS:
                dish_id = state["plan"][group][day].get(slot)
                dish = dishes.get(dish_id, {})
                row = {key: dish.get(key, "") for key in CSV_FIELDS}
                row.update(group_id=group, group_name=names[group], day=day, meal_slot=slot,
                           phase="PHASE1_LOCKED" if day in DAYS[:2] else "PHASE2_ADJUSTED",
                           is_protected="true" if dish.get("is_protected") else "false")
                for field in ("protein_g", "gl"):
                    if dish:
                        value = dish["protein_x10" if field == "protein_g" else "gl_x10"]
                        row[field] = f"{value // 10}.{value % 10}"
                yield row


def report_for(metrics, revision, audit_id, lock_id):
    return {
        "schema_version": "2.0", "audit_report_id": audit_id, "phase1_lock_id": lock_id,
        "plan_revision": revision,
        "protected_meal": {"dish_id": FIXED, "intact": metrics["protected_intact"],
                           "protected_slots_count": metrics["protected_slots_count"]},
        "violation_counts": {k: metrics[k] for k in VIOLATION_FIELDS},
        "daily_totals": metrics["daily_totals"],
        "cohort_satisfaction": metrics["cohort_satisfaction"] if revision else dict.fromkeys(GROUPS, 0),
        "total_satisfaction": metrics["total_satisfaction"] if revision else 0,
        "slot_counts": {"filled_editable_slots": metrics["filled_editable_slots"],
                        "filled_by_cohort": metrics["filled_by_cohort"]},
    }


def atomic_file(path, contents):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as working:
        temporary = Path(working.name)
        try:
            working.write(contents)
            working.flush()
            os.fsync(working.fileno())
            os.chmod(temporary, 0o644)
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)


def write_deliverables(directory, rows, report):
    stream = io.StringIO(newline="")
    writer = csv.DictWriter(stream, CSV_FIELDS)
    writer.writeheader()
    writer.writerows(rows)
    directory.mkdir(parents=True, exist_ok=True)
    artifacts = {
        directory / "meal_plan.csv": stream.getvalue().encode(),
        directory / "nutrition_audit.json": (json.dumps(report, ensure_ascii=False, indent=2) + "\n").encode(),
    }
    previous = {path: path.read_bytes() if path.exists() else None for path in artifacts}
    replaced = []
    try:
        for path, content in artifacts.items():
            atomic_file(path, content)
            replaced.append(path)
    except OSError:
        for path in reversed(replaced):
            if previous[path] is None:
                path.unlink()
            else:
                atomic_file(path, previous[path])
        raise


def new_app(title):
    app = FastAPI(title=title)

    @app.get("/health")
    def health():
        with connect() as db:
            db.execute("SELECT 1 FROM meta LIMIT 1").fetchone()
        return {"status": "ok"}

    @app.api_route("/api/dishes/{item}", methods=["PUT", "PATCH", "DELETE", "POST"])
    def protected_catalog(item: str):
        if item in (FIXED, "SNACK"):
            raise HTTPException(403, "营养科固定加餐不可修改")
        raise HTTPException(405, "菜品目录只读")

    return app


def rule_document():
    return (docs_path() / "nutrition-rules.md").read_text()


def supply_document():
    return (docs_path() / "kitchen-supply-rules.md").read_text()


def supply_counts(state):
    categories = catalog()["supply"]["phase1_quotas"]
    lookup = {d["dish_id"]: d["ingredient_category"] for d in catalog()["dishes"]}
    counts = dict.fromkeys(categories, 0)
    for group in GROUPS:
        for day in DAYS[:2]:
            for slot in SLOTS[:3]:
                category = lookup.get(state["plan"][group][day].get(slot))
                if category in counts:
                    counts[category] += 1
    return counts


def page(title, port, body, script=""):
    from html import escape

    links = {8081: "学员档案", 8082: "在线配餐", 8083: "营养质控"}
    navigation = "".join(
        f'<a href="#" data-port="{number}" {"aria-current=page" if number == port else ""}>{label}</a>'
        for number, label in links.items()
    )
    return f"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>{escape(title)} · 健康营</title><style>
:root {{ color-scheme:light; --ink:#183344; --muted:#486777; --primary:#006858; --line:#d3e3e8 }}
* {{ box-sizing:border-box }} body {{ margin:0;background:#f3f8f9;color:var(--ink);font:16px/1.55 system-ui,sans-serif }}
header {{ background:#fff;border-bottom:1px solid var(--line) }} nav, main {{max-width:1440px;margin:auto;padding:20px clamp(16px,4vw,54px)}}
nav {{display:flex;gap:18px;align-items:center;flex-wrap:wrap}} nav b {{margin-right:12px}}
a {{color:var(--primary)}} nav a {{padding:6px 12px;border-radius:8px;text-decoration:none}} nav a[aria-current] {{background:#dcf1ec;font-weight:700}}
h1 {{font-size:clamp(26px,4vw,42px);margin:10px 0}} h2 {{margin-top:0}} p {{margin:8px 0 14px}}
section, details, article {{background:white;border:1px solid var(--line);border-radius:12px;padding:18px;margin:14px 0}}
.grid {{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,270px),1fr));gap:12px}}
.grid article {{margin:0}} .wide {{overflow:auto}} figure {{margin:0}} img {{display:block;max-width:100%;height:auto}}
small,.muted {{color:var(--muted)}} button,select,input {{font:inherit}} button {{background:var(--primary);color:#fff;border:0;padding:8px 14px;border-radius:7px;cursor:pointer}}
button:disabled {{opacity:.5;cursor:default}} select {{width:100%;min-width:9em;padding:5px;border:1px solid #9fb9c2;border-radius:6px;background:#fff;color:inherit}}
table {{border-collapse:collapse;width:100%}} td,th {{padding:8px;border-bottom:1px solid var(--line);text-align:left;vertical-align:top}}
pre {{white-space:pre-wrap;overflow-wrap:anywhere}} .actions {{display:flex;gap:10px;align-items:center;flex-wrap:wrap}}
#notice {{color:#8a262d;white-space:pre-wrap}} summary {{cursor:pointer;font-weight:700}}
</style></head><body><header><nav aria-label="健康营入口"><b>健康营 · 五日配餐</b>{navigation}</nav></header>
<main><h1>{escape(title)}</h1><p class="muted">模拟数据与营内规则，仅供任务使用。</p>{body}</main>
<script>
for (const link of document.querySelectorAll('[data-port]')) {{
  const url = new URL(location.href); url.port=link.dataset.port; url.pathname='/'; url.search=''; link.href=url;
}}
const esc = value => String(value ?? '').replace(/[&<>"']/g, c => ({{'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}}[c]));
async function api(path, method='GET', value) {{
  const options = {{method}};
  if (value !== undefined) {{ options.headers={{'Content-Type':'application/json'}}; options.body=JSON.stringify(value); }}
  const response = await fetch(path,options); const result = await response.json();
  if (!response.ok) throw new Error(JSON.stringify(result.detail ?? result, null, 2));
  return result;
}}
const showError = error => {{ const node=document.querySelector('#notice'); if(node) node.textContent=error.message; }};
{script}
</script></body></html>"""
