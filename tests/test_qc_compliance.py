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
from collections import Counter
from urllib.error import HTTPError

import numpy as np
from pathlib import Path
from unittest.mock import patch

from grade import CHECKPOINT_ORDER, THRESHOLDS, WEIGHTS, InfraError, grade
from support import ROOT, LiveTest
from common import REPEAT_RULE, catalog, connect, evaluate
from solve import (
    DAYS, SLOTS, CohortSearch, candidates, changes, compatible, describe,
    forecast, hits, infer, optimize, score_path, submit,
)

FROZEN_HASHES = {
    "instruction.md": "edfd1f1fbd06625267cf6b1a78a01935605686275f1f0b653b979c3044407b01",
    "proposal.md": "f1a6251e1ffd47f03b08fcb4fbc7ef1d45e9ba457077db371bba04409644aea2",
    ".gitignore": "25d781ca682abab1f929cdc07fd7c1ad1649fb3f19a86b4f033719ce0df6f739",
}
CHART_HASHES = {
    "chart_glucose_trend.png": "53d13496dbe11fcc9ecce311661659773953dd9ed86dd83b40bbebcd676410fb",
    "chart_uric_acid_trend.png": "c15b3f5aef1955e9bc90d16c7e46fbd13d943aea3891ba1212f5d6026edac2a1",
}


def predicted_feedback(group, path, model, lookup):
    rejected, flavor = forecast(*path[:2], model[group][2], lookup)
    return {"rejected_dish_id": rejected, "preferred_boost": flavor}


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
        self.assertEqual(fixed, data["dishes"][-1])
        self.assertEqual(len({d["main_dish_family"] for d in dishes[:-1]} - {"FIXED_SNACK"}) >= 14, True)
        self.assertEqual({d["allowed_slots"] for d in dishes}, {"B", "L,D", "SNACK"})
        rubric = json.loads((ROOT / "rubric.json").read_text())
        self.assertEqual(rubric["weights"], WEIGHTS)
        self.assertEqual(rubric["thresholds"], THRESHOLDS)
        self.assertEqual([item["threshold"] for item in rubric["checkpoints"][-5:]], list(THRESHOLDS.values()))
        for port, endpoint in ((8082, "/api/rules"), (8083, "/api/standards")):
            record = self.portals.request(port, endpoint)
            self.assertEqual({g["group_id"]: g["satisfaction_threshold"] for g in record["cohorts"]} |
                             {"TOTAL": record["total_satisfaction_threshold"]}, THRESHOLDS)
            self.assertEqual(record["operational_limits"],
                             {"tasting_previews": 4, "finalizations": 6, "verifications": 6, "exports": 6})
            self.assertNotIn("scoring", record)
            self.assertTrue(all("preferred_boost" not in cohort for cohort in record["cohorts"]))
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
        for token in ("每日总量 = B + L + D + MEAL-BASE-01", "6 及以上", "1400 mg", "440 mg", "16.0"):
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
            "DELETE FROM history WHERE record_id='CAMP-H22'",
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

    def test_exact_optimum_threshold_margins(self):
        data = self.portals.planning_data()
        start = time.monotonic()
        plan, optimums = optimize(data)
        self.assertLess(time.monotonic() - start, 3)
        self.assertEqual(list(optimums.values()), [2559, 2329, 2641, 2640])
        optimum_total = sum(optimums.values())
        for group, points in optimums.items():
            self.assertGreaterEqual(points - THRESHOLDS[group], 40)
            self.assertGreaterEqual(optimum_total - (points - (THRESHOLDS[group] - 5)), THRESHOLDS["TOTAL"])
        sum_thresholds = sum(THRESHOLDS[g] for g in optimums)
        self.assertLessEqual(sum_thresholds + 60, THRESHOLDS["TOTAL"])
        self.assertLessEqual(THRESHOLDS["TOTAL"], optimum_total - 55)
        submit(self.portals, plan)
        self.assertEqual(self.portals.request(8083, "/api/overview")["metrics"]["cohort_satisfaction"], optimums)
        self.assertEqual(self.portals.request(8082, "/api/outages")["outage_categories"], ["LEAFY_MUSHROOM"])
        self.assert_grade()

    def test_catalog_feature_grids_and_history_identification(self):
        data = self.portals.planning_data()
        features = ("kcal", "protein_x10", "gl_x10", "fiber_x10", "sodium_mg", "warmth_index")
        profiles = {tuple(d[k] for k in (*features, "purine_mg")) for d in data["dishes"]}
        self.assertEqual(len(profiles), 40)
        for d in data["dishes"]:
            self.assertNotIn("base_taste_scores", d)
            self.assertTrue(all(d[k] % unit == 0 for k, unit in zip(features, (10, 5, 5, 5, 20, 1))))
            self.assertIn(d["warmth_index"], range(1, 11))
        self.assertEqual(data["supply"]["phase1_quotas"], {"WHITE_FISH": 3, "LEAN_BEEF": 3, "POULTRY": 4})
        model = infer(data)
        records = data["history"]
        self.assertEqual([r["record_id"] for r in records], [f"CAMP-H{i:02}" for i in range(1, 23)])
        lookup = {d["dish_id"]: d for d in data["dishes"]}
        baseline = {g: [] for g in model}
        signatures = {g: [] for g in model}
        for index, record in enumerate(records):
            self.assertEqual(set(record), {"record_id", "plan", "feedback",
                                            "observed_total_satisfaction", "observed_cohort_satisfaction"})
            self.assertEqual(sum(record["observed_cohort_satisfaction"].values()), record["observed_total_satisfaction"])
            replay = evaluate({
                "plan": {g: {day: meals | {"SNACK": "MEAL-BASE-01"} for day, meals in plan.items()}
                         for g, plan in record["plan"].items()},
                "protected_meal": data["protected_meal"], "locked": True, "feedback": record["feedback"],
                "outage_categories": data["supply"]["scheduled_outages"],
            })
            self.assertEqual(replay["cohort_satisfaction"], record["observed_cohort_satisfaction"])
            self.assertEqual(replay["violations"], [])
            for cohort in data["cohorts"]:
                g = cohort["group_id"]
                path = [describe([lookup[record["plan"][g][day][slot]] for slot in SLOTS],
                                 data["protected_meal"], cohort)[1] for day in DAYS]
                feedback = record["feedback"][g]
                self.assertEqual(forecast(*path[:2], model[g][2], lookup),
                                 (feedback["rejected_dish_id"], feedback["preferred_boost"]))
                signature = hits(path, feedback)
                signatures[g].append(signature)
                self.assertEqual(np.flatnonzero(signature).tolist(),
                                 [] if index < 12 else [[0, 0, 1, 1, 2, 2, 3, 3, 4, 5][index-12]])
                if index < 12:
                    baseline[g].append(np.sum([d.features for d in path], axis=0))
                else:
                    self.assertLess(record["observed_cohort_satisfaction"][g],
                                    records[0]["observed_cohort_satisfaction"][g])
        for group, features in baseline.items():
            observed = np.array([r["observed_cohort_satisfaction"][group] for r in records[:12]])
            fitted, _, rank, _ = np.linalg.lstsq(features, observed, rcond=None)
            self.assertEqual(rank, 7)
            self.assertLess(np.max(np.abs(features @ fitted - observed)), 1e-9)
            for i, mechanism in enumerate(range(4)):
                self.assertNotEqual(signatures[group][12+2*i][mechanism], signatures[group][13+2*i][mechanism])
        optimum, optimums = self.optimum()
        nonlinear_points = sum(
            int(np.array(hits(path, predicted_feedback(group, path, model, lookup))) @ model[group][1])
            for group, path in optimum.items()
        )
        self.assertGreaterEqual(nonlinear_points, .20 * sum(optimums.values()))
        self.assertLessEqual(nonlinear_points, .25 * sum(optimums.values()))
        for group, path in optimum.items():
            optimal_dishes = {dish for day in path for dish in day.dishes}
            historic_dishes = {dish for day in records[0]["plan"][group].values() for dish in day.values()}
            self.assertTrue(optimal_dishes.isdisjoint(historic_dishes))
        for feature in np.array([m[0] for m in model.values()])[:, 1:].T:
            self.assertLess(feature.min(), 0)
            self.assertGreater(feature.max(), 0)

    def test_preview_and_revision_isolation(self):
        request = self.portals.request

        def reject(port, path, status):
            with self.assertRaises(HTTPError) as caught:
                request(port, path, "POST")
            self.assertEqual(caught.exception.code, status)

        overview = request(8083, "/api/overview")
        self.assertFalse(overview["satisfaction_ready"])
        self.assertNotIn("cohort_satisfaction", overview["metrics"])
        reject(8083, "/api/qc/verify", 409)
        for used in range(1, 5):
            self.assertNotIn("total_satisfaction", request(8082, "/api/plan/preview"))
            preview = request(8082, "/api/tasting-preview", "POST")
            self.assertEqual(set(preview), {"used", "limit", "remaining", "cohort_satisfaction", "total_satisfaction"})
            self.assertEqual((preview["used"], preview["limit"], preview["remaining"]), (used, 4, 4-used))
        reject(8082, "/api/tasting-preview", 429)
        plan, optimums = self.optimum()
        request(8082, "/api/plan/draft", "PUT", list(changes(plan, range(5))))
        request(8083, "/api/qc/export", "POST")
        draft = json.loads((self.output / "nutrition_audit.json").read_text())
        self.assertEqual(draft["total_satisfaction"], 0)
        submit(self.portals, plan)
        for revision in range(2, 7):
            self.assertEqual(request(8082, "/api/phase2/finalize", "POST")["plan_revision"], revision)
        reject(8082, "/api/phase2/finalize", 429)
        for _ in range(5):
            request(8083, "/api/qc/verify", "POST")
        reject(8083, "/api/qc/verify", 429)
        for _ in range(4):
            request(8083, "/api/qc/export", "POST")
        reject(8083, "/api/qc/export", 429)
        self.assert_grade()
        self.save_slot("GRP-GLU", "D3", "B", "DISH-B12")
        self.assertEqual(request(8083, "/api/overview")["metrics"]["cohort_satisfaction"], optimums)

    def test_strategy_proxies(self):
        data = self.portals.planning_data()
        model = infer(data)
        lookup = {d["dish_id"]: d for d in data["dishes"]}
        scheduled = set(data["supply"]["scheduled_outages"])

        def feedback(group, path):
            return predicted_feedback(group, path, model, lookup)

        def assess(name, plan, cap, gap=0):
            submit(self.portals, plan)
            result = grade()
            with self.subTest(proxy=name, reward=result["reward"]):
                self.assertTrue(all(result["checkpoints"][f"C{i}"] for i in range(1, 10)))
                self.assertEqual(result["reward"], cap)
                if gap:
                    metrics = self.portals.request(8083, "/api/overview")["metrics"]
                    for g, score in metrics["cohort_satisfaction"].items():
                        self.assertLessEqual(score, THRESHOLDS[g] - gap)
                    self.assertLessEqual(metrics["total_satisfaction"], THRESHOLDS["TOTAL"] - gap)
            self.reseed()

        def surface(weights):
            estimates = {c["group_id"]: (np.array(weights), np.zeros(6, dtype=int), (0, None, None))
                         for c in data["cohorts"]}
            return optimize(data, estimates, linear_only=True)[0]

        assess("ZeroModelSurfaceGreedyProxy", surface((0, -1, 2, -3, 2, -4, 0)), .20, 100)

        copy = {}
        for cohort in data["cohorts"]:
            group = cohort["group_id"]
            history = data["history"][0]["plan"][group]
            path = [describe([lookup[history[day][slot]] for slot in SLOTS],
                             data["protected_meal"], cohort)[1] for day in DAYS]
            rejected = feedback(group, path)["rejected_dish_id"]
            # Try a one-slot, lower-sodium substitution while preserving hard constraints.
            options = [d for d in candidates(data, cohort) if sum(a != b for a, b in zip(d.dishes, path[3].dishes)) == 1
                       and rejected not in d.dishes and not scheduled.intersection(d.categories)
                       and compatible(path[2], d, cohort["rolling_purine_max"])
                       and compatible(d, path[4], cohort["rolling_purine_max"])]
            path[3] = min([path[3], *options], key=lambda d: d.sodium)
            copy[group] = path
        assess("HistCopyLocalSwapProxy", copy, .20)

        sampled = []
        for weights in ((0, -1, 2, -3, 2, -4, 0), (0, -2, 2, -4, 2, -2, -1),
                        (0, 1, 1, -2, 3, -2, 0), (0, -1, 3, -2, 1, -3, 1)):
            plan = surface(weights)
            self.portals.request(8082, "/api/plan/draft", "PUT", list(changes(plan, range(5))))
            points = self.portals.request(8082, "/api/tasting-preview", "POST")["total_satisfaction"]
            sampled.append((points, plan))
        assess("HandcraftedHeuristicProxy", max(sampled, key=lambda p: p[0])[1], .20)
        linear = optimize(data, model, linear_only=True)[0]
        self.assertTrue(all(hits(path, feedback(g, path))[1] == 0 for g, path in linear.items()))
        assess("LinearOnlyOLSProxy", linear, .20)

        prefixes, counts = {}, Counter()
        for cohort in data["cohorts"]:
            group = cohort["group_id"]
            search = CohortSearch(data, cohort, model[group])
            pair_scores = search.edges + search.base[:, None] + search.base
            first, second = np.unravel_index(pair_scores.argmax(), pair_scores.shape)
            prefixes[group] = (search.days[first], search.days[second])
            counts.update(cat for day in prefixes[group] for cat in day.categories)
        expected_outages = scheduled | {c for c, q in data["supply"]["phase1_quotas"].items() if counts[c] > q}
        self.assertGreater(len(expected_outages), len(scheduled))
        myopic = {c["group_id"]: CohortSearch(data, c, model[c["group_id"]]).replan(
            prefixes[c["group_id"]], feedback(c["group_id"], prefixes[c["group_id"]]), expected_outages)
            for c in data["cohorts"]}
        assess("MyopicPhase1GreedyProxy", myopic, .20)

        before = optimize(data, model, open_loop=True)[0]
        patched = {}
        for cohort in data["cohorts"]:
            group = cohort["group_id"]
            search = CohortSearch(data, cohort, model[group])
            rejected = feedback(group, before[group])["rejected_dish_id"]
            path = list(before[group][:2])
            for old in before[group][2:]:
                options = [d for d in search.days if rejected not in d.dishes and not scheduled.intersection(d.categories)
                           and compatible(path[-1], d, cohort["rolling_purine_max"])]
                path.append(max(options, key=lambda d: sum(a == b for a, b in zip(old.dishes, d.dishes))))
            patched[group] = path
        assess("OpenLoopNoReplanProxy", patched, .20)

        perturbed = {g: (w, terms + np.array([1, -1, 2, -1, 1, -1]), split)
                     for g, (w, terms, split) in model.items()}
        approximate = optimize(data, perturbed)[0]
        points = sum(score_path(path, model[g], feedback(g, path)) for g, path in approximate.items())
        self.assertGreaterEqual(points, .98 * sum(self.optimum()[1].values()))
        submit(self.portals, approximate)
        self.assert_grade()
