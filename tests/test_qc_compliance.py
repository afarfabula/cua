import ast
import hashlib
import json
import os
import re
import sqlite3
import stat
import subprocess
import sys
import time
from pathlib import Path
from unittest.mock import patch

from grade import CHECKPOINT_ORDER, THRESHOLDS, WEIGHTS, InfraError, grade
from support import ROOT, LiveTest
from common import REPEAT_RULE, catalog, connect
from solve import greedy_baseline, optimize, submit

FROZEN_HASHES = {
    "instruction.md": "edfd1f1fbd06625267cf6b1a78a01935605686275f1f0b653b979c3044407b01",
    "proposal.md": "f1a6251e1ffd47f03b08fcb4fbc7ef1d45e9ba457077db371bba04409644aea2",
    ".gitignore": "25d781ca682abab1f929cdc07fd7c1ad1649fb3f19a86b4f033719ce0df6f739",
}
CHART_HASHES = {
    "chart_glucose_trend.png": "53d13496dbe11fcc9ecce311661659773953dd9ed86dd83b40bbebcd676410fb",
    "chart_uric_acid_trend.png": "c15b3f5aef1955e9bc90d16c7e46fbd13d943aea3891ba1212f5d6026edac2a1",
}


class QCCompliance(LiveTest):
    def test_verifier_ast_and_exact_line_links(self):
        path = ROOT / "tests/grade.py"
        source = path.read_text()
        tree = ast.parse(source)
        self.assertGreaterEqual(sum(isinstance(n, ast.Assert) for n in ast.walk(tree)), 20)
        self.assertFalse(any(isinstance(n, ast.Pow) for n in ast.walk(tree)))
        self.assertFalse(any(isinstance(n, ast.Call) and isinstance(n.func, ast.Name)
                             and n.func.id in {"min", "max", "pow"} for n in ast.walk(tree)))
        self.assertTrue(all(n.type is not None and not any(isinstance(i, ast.Return) for i in ast.walk(n))
                            for n in ast.walk(tree) if isinstance(n, ast.ExceptHandler)))
        self.assertIn("reward = round(sum(WEIGHTS[k] * int(bool(results[k])) for k in CHECKPOINT_ORDER), 4)", source)
        matches = {}
        for node in ast.walk(tree):
            if isinstance(node, ast.Assign) and isinstance(target := node.targets[0], ast.Subscript):
                if isinstance(target.value, ast.Name) and target.value.id == "results":
                    matches[target.slice.value] = node.lineno
        self.assertEqual(tuple(matches), CHECKPOINT_ORDER)
        table = (ROOT / "verifier-checkpoints.md").read_text()
        rows = [line for line in table.splitlines() if re.match(r"\| C\d+ \|", line)]
        rubric = json.loads((ROOT / "rubric.json").read_text())
        self.assertEqual(len(rows), 14)
        for row, key, item in zip(rows, CHECKPOINT_ORDER, rubric["checkpoints"]):
            self.assertEqual(len(row.strip("|").split("|")), 11)
            self.assertEqual(row.split("|")[1].strip(), key)
            self.assertIn(f"| {WEIGHTS[key]:.2f} |", row)
            self.assertIn(item["name"], row)
            self.assertIn(f"](tests/grade.py#L{matches[key]})", row)
            self.assertIn(re.search("“(.+?)”", row)[1], (ROOT / "instruction.md").read_text())

    def test_frozen_files_docker_scripts_and_secrets(self):
        for name, expected in FROZEN_HASHES.items():
            self.assertEqual(hashlib.sha256((ROOT / name).read_bytes()).hexdigest(), expected)
        self.assertIn(".local/\n", (ROOT / ".gitignore").read_text())
        docker = (ROOT / "environment/Dockerfile").read_text()
        for option in ("DEBIAN_MIRROR=http://mirrors.tuna.tsinghua.edu.cn",
                       "PIP_INDEX_URL=https://pypi.tuna.tsinghua.edu.cn/simple",
                       "PLAYWRIGHT_DOWNLOAD_HOST=https://cdn.npmmirror.com/binaries/playwright"):
            self.assertIn(f"ARG {option}", docker)
        self.assertEqual(docker.count("FROM python:3.11.11-slim-bookworm"), 2)
        self.assertIn('--index-url "$PIP_INDEX_URL"', docker)
        self.assertIn("COPY engine/meal_engine.c /build/meal_engine.c", docker)
        self.assertIn("--baseline /opt/services/baseline.db", docker)
        self.assertNotIn("COPY environment/", docker)
        self.assertNotIn("COPY tests/", docker)
        self.assertNotIn("COPY solution/", docker)
        self.assertIn("chown root:service /opt/services/engine/meal_engine && chmod 0750", docker)
        self.assertIn('ENTRYPOINT ["/opt/services/entrypoint.sh"]', docker)
        self.assertIn('CMD ["sleep", "infinity"]', docker)
        for folder, dirs, files in os.walk(ROOT):
            dirs[:] = [d for d in dirs if not d.startswith(".") and d != "__pycache__"]
            for name in files:
                path = Path(folder) / name
                if path.suffix == ".sh":
                    self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o755, path)
                    self.assertNotIn(b"\r", path.read_bytes(), path)
                    subprocess.run(["sh", "-n", str(path)], check=True)
                if path.suffix in {".py", ".c", ".sh", ".json", ".toml", ".conf"} or name == "Dockerfile":
                    self.assertIsNone(re.search(r"(?im)^\s*(?:ENV\s+|ARG\s+|const\s+|#define\s+)?"
                                                r"[A-Z0-9_]*(?:PASSWORD|SECRET|API_KEY)[A-Z0-9_]*\s*=",
                                                path.read_text()), path)

    def test_chart_bytes_metadata_and_activation(self):
        from PIL import Image
        for name, expected in CHART_HASHES.items():
            data = self.portals.request(8081, f"/static/{name}")
            self.assertEqual(hashlib.sha256(data).hexdigest(), expected)
            chart = ROOT / "environment/services/static" / name
            self.assertEqual(chart.read_bytes(), data)
            with Image.open(chart) as image:
                self.assertEqual(image.size, (1100, 640))
                self.assertEqual(image.getpixel((0, 0)), (255, 255, 255))
        charts = self.portals.request(8081, "/api/charts")["charts"]
        glucose, uric = charts
        high_slots = {(g, slot) for g, slots in glucose["series_x10"].items() for slot, vals in slots.items()
                      if sum(vals) > 14 * glucose["warning_line_x10"]}
        high_uric = {g for g, vals in uric["series_umol_l"].items() if max(vals) > uric["warning_line_umol_l"]}
        rules = self.portals.request(8082, "/api/rules")
        self.assertEqual(high_slots, {(g["group_id"], "D") for g in rules["cohorts"] if g["slot_d_gl_max_x10"]})
        self.assertEqual(high_uric, {g["group_id"] for g in rules["cohorts"] if g["rolling_purine_max"]})

    def test_catalog_and_public_thresholds_across_artifacts(self):
        data = catalog()
        with connect() as db:
            dishes = [json.loads(row[0]) for row in db.execute("SELECT data FROM dishes")]
            cohorts = [json.loads(row[0]) for row in db.execute("SELECT data FROM cohorts")]
            fixed = json.loads(db.execute("SELECT data FROM baseline_protected").fetchone()[0])
            self.assertEqual(db.execute("PRAGMA journal_mode").fetchone()[0], "wal")
        self.assertEqual(dishes, data["dishes"])
        self.assertEqual(cohorts, data["cohorts"])
        self.assertEqual(fixed, dict(data["dishes"][-1], slot_satisfaction=0))
        self.assertEqual(len({d["main_dish_family"] for d in dishes[:-1]} - {"FIXED_SNACK"}) >= 12, True)
        self.assertEqual({d["allowed_slots"] for d in dishes}, {"B", "L,D", "SNACK"})
        rubric = json.loads((ROOT / "rubric.json").read_text())
        self.assertEqual(rubric["weights"], WEIGHTS)
        self.assertEqual(rubric["thresholds"], THRESHOLDS)
        self.assertEqual([item["threshold"] for item in rubric["checkpoints"][-5:]], list(THRESHOLDS.values()))
        for port, endpoint in ((8082, "/api/rules"), (8083, "/api/standards")):
            record = self.portals.request(port, endpoint)
            self.assertEqual({g["group_id"]: g["satisfaction_threshold"] for g in record["cohorts"]} |
                             {"TOTAL": record["total_satisfaction_threshold"]}, THRESHOLDS)
            self.assertEqual(record["scoring"], data["scoring"])
            html = self.portals.request(port, "/").decode()
            for threshold in THRESHOLDS.values():
                self.assertIn(f"&gt;= {threshold}", html)
        root = ROOT / "environment/workspace_init"
        for path in (root / "README.md", root / "nutrition-rules.md", ROOT / "verifier-checkpoints.md"):
            source = path.read_text()
            for threshold in THRESHOLDS.values():
                self.assertIn(f">= {threshold}", source, path)
        rules = (root / "nutrition-rules.md").read_text()
        self.assertIn(REPEAT_RULE, rules)
        for token in ("每日总量 = B + L + D + MEAL-BASE-01", "+10", "+8", "+6", "440 mg", "16.0"):
            self.assertIn(token, rules)

    def test_missing_schema_baseline_and_engine_are_infra_errors(self):
        with patch.dict(os.environ, {"HEALTH_CAMP_DB_PATH": str(self.db) + ".missing"}):
            with self.assertRaises(InfraError):
                grade()
            process = subprocess.run([sys.executable, str(ROOT / "tests/grade.py")], capture_output=True, text=True)
            self.assertNotEqual(process.returncode, 0)
            self.assertIn("InfraError", process.stderr)
            self.assertFalse(self.reward.exists())
        with patch.dict(os.environ, {"HEALTH_CAMP_BASELINE_DB_PATH": str(self.db) + ".missing"}):
            with self.assertRaises(InfraError):
                grade()
        for sql in (
            "ALTER TABLE audit_events ADD COLUMN unexpected INTEGER",
            "DELETE FROM dishes WHERE dish_id='DISH-M28'",
            "UPDATE cohorts SET data='{}' WHERE group_id='GRP-GLU'",
            "UPDATE baseline_protected SET data='{}'",
        ):
            with self.subTest(sql=sql):
                self.reseed()
                with sqlite3.connect(self.db) as db:
                    db.execute(sql)
                with self.assertRaises(InfraError):
                    grade()
        self.reseed()
        for engine in ("/bin/false", str(self.engine) + ".missing", "/bin/echo"):
            with self.subTest(engine=engine), patch.dict(os.environ, {"HEALTH_CAMP_ENGINE_BIN": engine}):
                with self.assertRaises(InfraError):
                    grade()
        self.assert_full_nop()

    def test_exact_upper_bound_and_myopic_cold_chain_loss(self):
        data = self.portals.planning_data()
        start = time.monotonic()
        plan, optimums = optimize(data)
        self.assertLess(time.monotonic() - start, 2)
        optimum_total = sum(optimums.values())
        self.assertEqual(optimum_total, 7232)
        for group, points in optimums.items():
            self.assertTrue(35 <= points - THRESHOLDS[group] <= 45)
            self.assertGreaterEqual(optimum_total - (points - (THRESHOLDS[group] - 5)), THRESHOLDS["TOTAL"])
        sum_thresholds = sum(THRESHOLDS[g] for g in optimums)
        self.assertLessEqual(sum_thresholds + 70, THRESHOLDS["TOTAL"])
        self.assertLessEqual(THRESHOLDS["TOTAL"], optimum_total - 50)
        self.assertLess(sum_thresholds + 40, THRESHOLDS["TOTAL"])
        submit(self.portals, plan)
        self.assertEqual(self.portals.request(8082, "/api/plan/preview")["cohort_satisfaction"], optimums)
        self.assertEqual(self.portals.request(8082, "/api/outages")["outage_categories"], ["LEAFY_MUSHROOM"])
        self.assert_grade()

        self.reseed()
        greedy, counts, outages, ceiling = greedy_baseline(data)
        self.assertEqual(counts["WHITE_FISH"], 6)
        self.assertEqual(counts["LEAN_BEEF"], 5)
        self.assertEqual(counts["POULTRY"], data["supply"]["phase1_quotas"]["POULTRY"])
        submit(self.portals, greedy)
        actual = self.portals.request(8082, "/api/plan/preview")
        observed = self.portals.request(8082, "/api/outages")["outage_categories"]
        self.assertEqual(sorted(observed), outages)
        self.assertEqual(actual["violations"], [])
        self.assertEqual(actual["total_satisfaction"], 7180)
        self.assertLessEqual(actual["total_satisfaction"], ceiling)
        self.assertLess(ceiling, optimum_total)
