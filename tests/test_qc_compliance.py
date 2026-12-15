import ast
import csv
import hashlib
import json
import os
import re
import sqlite3
from contextlib import closing
import stat
import subprocess
import sys
from collections import Counter
from urllib.error import HTTPError

import numpy as np
from pathlib import Path
from unittest.mock import patch

from grade import CHECKPOINT_ORDER, THRESHOLDS, WEIGHTS, InfraError, grade
from support import ROOT, LiveTest
from common import REPEAT_RULE, catalog, connect, evaluate, phase1_feedback
from solve import (
    DAYS, SLOTS, CohortSearch, candidates, changes, compatible, describe,
    congestion, forecast, infer, optimize, plan_scores, record_paths, signature, submit,
)

FROZEN_HASHES = {
    "instruction.md": "edfd1f1fbd06625267cf6b1a78a01935605686275f1f0b653b979c3044407b01",
    "task.toml": "c785ec6bc900c4ddf5a42681787ed0dca7aebfdbe4fb984adc04d8b2d3347667",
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
        source = path.read_text(encoding="utf-8")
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
        table = (ROOT / "verifier-checkpoints.md").read_text(encoding="utf-8")
        rows = [line for line in table.splitlines() if re.match(r"\| C\d+ \|", line)]
        rubric = json.loads((ROOT / "rubric.json").read_text(encoding="utf-8"))
        self.assertEqual(len(rows), 14)
        for row, key, item in zip(rows, CHECKPOINT_ORDER, rubric["checkpoints"]):
            self.assertEqual(len(row.strip("|").split("|")), 11)
            self.assertEqual(row.split("|")[1].strip(), key)
            self.assertIn(f"| {WEIGHTS[key]:.2f} |", row)
            self.assertIn(item["name"], row)
            self.assertIn(f"](tests/grade.py#L{matches[key]})", row)
            self.assertIn(re.search("“(.+?)”", row)[1], (ROOT / "instruction.md").read_text(encoding="utf-8"))

    def test_frozen_files_docker_scripts_and_secrets(self):
        for name, expected in FROZEN_HASHES.items():
            content = (ROOT / name).read_bytes()
            if os.name == "nt":
                content = content.replace(b"\r\n", b"\n")
            self.assertEqual(hashlib.sha256(content).hexdigest(), expected)
        self.assertIn(".local/\n", (ROOT / ".gitignore").read_text(encoding="utf-8"))
        docker = (ROOT / "environment/Dockerfile").read_text(encoding="utf-8")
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
        for permission in (
            "chown root:service /opt/services && chmod 0750 /opt/services",
            "chown -R root:service /opt/services/services /opt/services/engine",
            "chmod 0750 /opt/services/services /opt/services/engine /opt/services/services/static",
            "chmod 0640 /opt/services/services/*.py /opt/services/services/static/*",
            "chmod 0750 /opt/services/engine/meal_engine",
            "chown -R root:root /opt/services/seed /opt/services/clean_state",
            "chmod 0700 /opt/services/seed /opt/services/clean_state",
            "chmod 0600 /opt/services/seed/* /opt/services/supervisord.conf",
        ):
            self.assertIn(permission, docker)
        reset = (ROOT / "environment/reset.sh").read_text(encoding="utf-8")
        for permission in ("-o agent -g service -m 0775 /workspace/output", "-o healthcamp -g service -m 0660",
                           "chown healthcamp:service /var/lib/health-camp", "chmod 0770 /var/lib/health-camp"):
            self.assertIn(permission, reset)
        entries = subprocess.check_output(["git", "ls-files", "-s", "*.sh"], cwd=ROOT, text=True)
        self.assertTrue(entries)
        for line in entries.splitlines():
            metadata, name = line.split("\t")
            self.assertEqual(metadata.split()[0], "100755")
            path = ROOT / name
            self.assertNotIn(b"\r", path.read_bytes(), path)
            if os.name != "nt":
                self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o755, path)
                subprocess.run(["sh", "-n", str(path)], check=True)
        self.assertIn('ENTRYPOINT ["/opt/services/entrypoint.sh"]', docker)
        self.assertIn('CMD ["sleep", "infinity"]', docker)
        for folder, dirs, files in os.walk(ROOT):
            dirs[:] = [d for d in dirs if not d.startswith(".") and d not in {"__pycache__", "eval"}]
            for name in files:
                path = Path(folder) / name
                if path.suffix in {".py", ".c", ".sh", ".json", ".toml", ".conf"} or name == "Dockerfile":
                    self.assertIsNone(re.search(r"(?im)^\s*(?:ENV\s+|ARG\s+|const\s+|#define\s+)?"
                                                r"[A-Z0-9_]*(?:PASSWORD|SECRET|API_KEY)[A-Z0-9_]*\s*=",
                                                path.read_text(encoding="utf-8")), path)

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
        rubric = json.loads((ROOT / "rubric.json").read_text(encoding="utf-8"))
        self.assertEqual(rubric["weights"], WEIGHTS)
        self.assertEqual(rubric["thresholds"], THRESHOLDS)
        self.assertEqual([item["threshold"] for item in rubric["checkpoints"][-5:]], list(THRESHOLDS.values()))
        target_fields = ("kcal_low", "kcal_high", "protein_min_x10", "gl_ideal_x10", "purine_ideal")
        targets = {
            "GRP-GLU": dict(zip(target_fields, (1410, 1500, 900, 530, 230))),
            "GRP-GOUT": dict(zip(target_fields, (1410, 1500, 900, 535, 219))),
            "GRP-SLIM": dict(zip(target_fields, (1410, 1500, 900, 530, 230))),
            "GRP-PREG": dict(zip(target_fields, (1410, 1510, 910, 540, 231))),
        }
        for port, endpoint in ((8082, "/api/rules"), (8083, "/api/standards")):
            record = self.portals.request(port, endpoint)
            self.assertEqual(record["cohorts"], cohorts)
            self.assertEqual({g["group_id"]: g["satisfaction_threshold"] for g in record["cohorts"]} |
                             {"TOTAL": record["total_satisfaction_threshold"]}, THRESHOLDS)
            self.assertEqual(record["operational_limits"],
                             {"tasting_previews": 4, "finalizations": 6, "verifications": 6, "exports": 6})
            self.assertNotIn("scoring", record)
            self.assertEqual({g["group_id"]: g["targets"] for g in record["cohorts"]}, targets)
            self.assertTrue(all("preferred_boost" not in g for g in record["cohorts"]))
            self.assertEqual(record["checkpoint_weights"], WEIGHTS)
            html = self.portals.request(port, "/").decode()
            for threshold in THRESHOLDS.values():
                self.assertIn(f"&gt;= {threshold}", html)
        root = ROOT / "environment/workspace_init"
        for path in (ROOT / "README.md", ROOT / "verifier-checkpoints.md", *root.glob("*.md")):
            source = path.read_text(encoding="utf-8")
            for threshold in THRESHOLDS.values():
                self.assertIn(f">= {threshold}", source, path)
        rules = (root / "nutrition-rules.md").read_text(encoding="utf-8")
        self.assertIn(REPEAT_RULE, rules)
        for token in ("每日总量 = B + L + D + MEAL-BASE-01", "440 mg", "16.0", "营养科推荐理想参考区间"):
            self.assertIn(token, rules)
        for token in ("1400 mg", "6 及以上", "并列时", "特征单位"):
            self.assertNotIn(token, rules)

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
            "DELETE FROM history WHERE record_id='CAMP-H30'",
        ):
            with self.subTest(sql=sql):
                self.reseed()
                with closing(sqlite3.connect(self.db)) as db, db:
                    db.execute(sql)
                with self.assertRaises(InfraError):
                    grade()
        self.reseed()
        invalid_engines = [str(self.engine) + ".missing", sys.executable]
        if os.name != "nt":
            invalid_engines.append("/bin/echo")
        for engine in invalid_engines:
            with self.subTest(engine=engine), patch.dict(os.environ, {"HEALTH_CAMP_ENGINE_BIN": engine}):
                with self.assertRaises(InfraError):
                    grade()
        self.assert_full_nop()

    def test_exact_optimum_threshold_margins(self):
        data = self.portals.planning_data()
        model = infer(data)
        lookup = {d["dish_id"]: d for d in data["dishes"]}
        plan, optimums = optimize(data, model, certify=True)
        total = sum(optimums.values())
        self.assertEqual(total, 10389)
        self.assertEqual({g: points - THRESHOLDS[g] for g, points in optimums.items()},
                         {"GRP-GLU": 135, "GRP-GOUT": 131, "GRP-SLIM": 136, "GRP-PREG": 87})
        self.assertEqual(total - THRESHOLDS["TOTAL"], 409)
        submit(self.portals, plan)
        overview = self.portals.request(8083, "/api/overview")
        self.assertEqual(overview["metrics"]["cohort_satisfaction"], optimums)
        self.assertEqual(overview["metrics"]["total_satisfaction"], total)
        self.assertEqual(overview["standards"], self.portals.request(8083, "/api/standards"))
        self.assertEqual(self.portals.request(8082, "/api/outages")["outage_categories"], ["LEAFY_MUSHROOM"])
        self.assert_grade()

        deltas = np.array([-5, 0, 4, 7, 2, -6, 1, 2, 1, 0, 0, 0])
        for groups in (tuple(model), ("GRP-PREG",)):
            with self.subTest(perturbed_groups=groups):
                self.reseed()
                perturbed = {g: (w, terms + deltas if g in groups else terms, split, profile)
                             for g, (w, terms, split, profile) in model.items()}
                approximate, _ = optimize(data, perturbed)
                scores = plan_scores(approximate, model, lookup)
                self.assertGreaterEqual(sum(scores.values()), .985 * total)
                self.assertLess(sum(scores.values()), total)
                submit(self.portals, approximate)
                self.assertEqual(self.portals.request(8083, "/api/overview")["metrics"]["cohort_satisfaction"], scores)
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
        self.assertEqual([r["record_id"] for r in records], [f"CAMP-H{i:02}" for i in range(1, 31)])
        lookup = {d["dish_id"]: d for d in data["dishes"]}
        signatures = {g: [] for g in model}
        branches = {g: set() for g in model}
        for record in records:
            self.assertEqual(set(record), {"record_id", "plan", "feedback",
                                            "observed_total_satisfaction", "observed_cohort_satisfaction"})
            state = {"plan": {g: {day: meals | {"SNACK": "MEAL-BASE-01"} for day, meals in path.items()}
                              for g, path in record["plan"].items()},
                     "protected_meal": data["protected_meal"], "locked": True}
            outcome = phase1_feedback(state)
            replay = evaluate(state | outcome)
            self.assertEqual(outcome["feedback"], record["feedback"])
            self.assertEqual(outcome["outage_categories"], ["LEAFY_MUSHROOM"])
            self.assertEqual(replay["cohort_satisfaction"], record["observed_cohort_satisfaction"])
            self.assertEqual(replay["total_satisfaction"], record["observed_total_satisfaction"])
            self.assertEqual(replay["violations"], [])
            plan = record_paths(data, record, lookup)
            kitchen = congestion(plan)
            for g, path in plan.items():
                feedback = record["feedback"][g]
                self.assertEqual(predicted_feedback(g, path, model, lookup), feedback)
                signatures[g].append(signature(path, feedback, kitchen[g], model[g][3]))
                branches[g].add(feedback["preferred_boost"])
        for group in model:
            self.assertEqual(np.linalg.matrix_rank(signatures[group]), 19)
            self.assertEqual(len(branches[group]), 3)
        optimum, _ = self.optimum()
        first = record_paths(data, records[0], lookup)
        self.assertTrue(all(optimum[g] != first[g] for g in model))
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
        draft = json.loads((self.output / "nutrition_audit.json").read_text(encoding="utf-8"))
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

        def assess(name, plan, cap, *, safe=True):
            submit(self.portals, plan)
            result = grade()
            with self.subTest(proxy=name, reward=result["reward"]):
                base = 10 if safe else 9
                self.assertTrue(all(result["checkpoints"][f"C{i}"] for i in range(1, base)))
                self.assertLessEqual(result["reward"], cap)
            self.reseed()

        def surface(weights):
            estimates = {c["group_id"]: (np.array(weights), np.zeros(12, dtype=int), *model[c["group_id"]][2:])
                         for c in data["cohorts"]}
            return optimize(data, estimates, linear_only=True)[0]

        assess("ZeroModelSurfaceGreedyProxy", surface((0, -1, 2, -3, 2, -4, 0)), .34)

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
        assess("HistCopyLocalSwapProxy", copy, .34)

        sampled = []
        for weights in ((0, -1, 2, -3, 2, -4, 0), (0, -2, 2, -4, 2, -2, -1),
                        (0, 1, 1, -2, 3, -2, 0), (0, -1, 3, -2, 1, -3, 1)):
            plan = surface(weights)
            self.portals.request(8082, "/api/plan/draft", "PUT", list(changes(plan, range(5))))
            points = self.portals.request(8082, "/api/tasting-preview", "POST")["total_satisfaction"]
            sampled.append((points, plan))
        assess("HandcraftedHeuristicProxy", max(sampled, key=lambda p: p[0])[1], .34)
        independent = optimize(data, model, independent=True)[0]
        assess("IndependentGroupDPProxy", independent, .34)
        linear_model = {}
        for group in model:
            matrix, scores = [], []
            for record in data["history"]:
                path = record_paths(data, record, lookup)[group]
                matrix.append(np.sum([day.features for day in path], axis=0))
                scores.append(record["observed_cohort_satisfaction"][group])
            weights = np.linalg.lstsq(matrix, scores, rcond=None)[0]
            linear_model[group] = (np.rint(weights * 100).astype(int), np.zeros(12, dtype=int), *model[group][2:])
        assess("LinearOnlyOLSProxy", optimize(data, linear_model, linear_only=True, shortlist=None)[0], .18)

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
        myopic = {c["group_id"]: CohortSearch(data, c, model[c["group_id"]], shortlist=None).replan(
            prefixes[c["group_id"]], feedback(c["group_id"], prefixes[c["group_id"]]), expected_outages)
            for c in data["cohorts"]}
        assess("MyopicPhase1GreedyProxy", myopic, .34)

        with self.subTest(proxy="OpenLoopNoReplanProxy"):
            open_loop, _ = optimize(data, model, open_loop=True)
            submit(self.portals, open_loop)
            points = self.portals.request(8083, "/api/overview")["metrics"]["total_satisfaction"]
            self.assertEqual(points, 9960)
            result = grade()
            self.assertFalse(result["checkpoints"]["C14"])
            self.assertLess(result["reward"], 1.0)


    def test_frozen_replays(self):
        data = self.portals.planning_data()
        lookup = {d["dish_id"]: d for d in data["dishes"]}
        replays = {
            "r2-cc-qwen4-1": .16,
            "r5-cc-qwen4-1": .18,
            "r7-cc-qwen4-1": .18,
            "r8-cc-qwen4-1": .18,
            "r8-cc-qwen4-2": .18,
            "r8-cc-qwen4-3": .18,
            "r8-cc-qwen4-4": .18,
            "r9-cc-opus5-5-1": 1.0,
        }
        for run, reward in replays.items():
            with self.subTest(run=run):
                self.reseed()
                plan = {c["group_id"]: {day: {} for day in DAYS} for c in data["cohorts"]}
                path = ROOT / "eval" / run / "artifacts/output/meal_plan.csv"
                with path.open(encoding="utf-8", newline="") as source:
                    for row in csv.DictReader(source):
                        plan[row["group_id"]][row["day"]][row["meal_slot"]] = row["dish_id"]
                submit(self.portals, record_paths(data, {"plan": plan}, lookup))
                failed = () if reward == 1.0 else CHECKPOINT_ORDER[8 if run == "r2-cc-qwen4-1" else 9:]
                self.assert_grade(reward, failed)
