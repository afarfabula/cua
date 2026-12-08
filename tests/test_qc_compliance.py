import ast
import hashlib
import json
import os
import re
import stat
import sys
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

import numpy as np

import grade
from support import (
    CALIBRATION, CATALOG, FORUM, PUBLIC, ROOT, STUDENTS, compile_engine, fixture, live_services, materialize,
)
from environment.services.common import (
    LOCKED, SCENARIO_LOGIN, InfraError, database, evaluate, export_document, journal, load_catalog,
)
from solution.solve import Model, dot, infer_weights, records

FROZEN = {
    "instruction.md": "b1581257880defdc40e3363d8ee4b948632426d3e94936fd8cdb0f5091414713",
    "proposal.md": "c9eef93e11f857f2132073c66637dfcbcb667d24f3e0c72f6f854870e3249691",
    "task.toml": "aee822a3399fc3e56464a96f24ece7f2e6b45a415651d5fcafd7c53a5573372e",
    "environment/services/static/maps/map_01.png": "9602ab01366c2ac9508abe6fa40f05e93823f8066e57fb68c77fcbeb012dd5d4",
    "environment/services/static/maps/map_02.png": "3fe4739209cacfd81542e3de965911d38601c0123f968dc7be1f25f0626b8c4f",
    "environment/services/static/maps/map_03.png": "eb1a0050a158ba872f12a02e4bdd1d3117969965438cf21196fa32629ebda5d6",
}
HEADER = "| ID | 要求（题面原句） | 类型 | Checkpoint | Weight | Evidence | Passing condition | Verifier | Reward delta if failed | Independence | 覆盖状态 |"


class QCCompliance(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(temp.cleanup)
        cls.engine = compile_engine(temp.name)
        cls.plans = json.loads(CALIBRATION.read_text(encoding="utf-8"))
        cls.baseline = cls.plans["top10"][0]
        cls.source = Path(grade.__file__).read_text(encoding="utf-8")
        cls.ast = ast.parse(cls.source)

    def test_frozen_files_and_maps(self):
        for relative, digest in FROZEN.items():
            with self.subTest(relative=relative):
                self.assertEqual(hashlib.sha256((ROOT / relative).read_bytes()).hexdigest(), digest)

    def test_shell_lf_and_launch_contracts(self):
        paths = list((ROOT / "environment").rglob("*.sh")) + list((ROOT / "solution").glob("*.sh"))
        paths += list((ROOT / "tests").glob("*.sh")) + [ROOT / "environment" / "Dockerfile"]
        for script in paths:
            with self.subTest(script=script.name):
                self.assertNotIn(b"\r", script.read_bytes())
                self.assertTrue(script.read_bytes().endswith(b"\n"))
        self.assertTrue((ROOT / "environment" / "entrypoint.sh").read_bytes().endswith(b'exec "$@"\n'))
        self.assertTrue((ROOT / "environment" / "Dockerfile").read_bytes().endswith(b'CMD ["sleep", "infinity"]\n'))
        test_wrapper = (ROOT / "tests" / "test.sh").read_text(encoding="utf-8")
        self.assertLess(test_wrapper.index("-delete"), test_wrapper.index('exec python3 "$here/grade.py" "$@"'))
        for ext in ("png", "jpg", "jpeg"):
            self.assertIn(f"'*.{ext}'", test_wrapper)

    def test_d11_traceability_and_weights(self):
        table = (ROOT / "verifier-checkpoints.md").read_text(encoding="utf-8").splitlines()
        self.assertIn(HEADER, table)
        cells = [line.strip("|").split("|") for line in table if re.match(r"\| C\d+ \|", line)]
        code = {node.name: node for node in self.ast.body if isinstance(node, ast.FunctionDef)}
        rub = json.loads((ROOT / "rubric.json").read_text(encoding="utf-8"))
        limits = grade.load_thresholds()
        limit_names = dict(zip(("C8", "C9", "C10", "C11", "C12"), ("T_transit", "T_s1", "T_s2", "T_s3", "T_total")))
        instruction = (ROOT / "instruction.md").read_text(encoding="utf-8")
        self.assertEqual(rub["scoring_method"], "linear_additive")
        self.assertEqual(rub["version"], "0.2.0")
        self.assertEqual(rub["subjective_items"], "无主观项")
        self.assertEqual(rub["total_weight"], 1.0)
        self.assertEqual(rub["max_single_weight"], 0.22)
        self.assertEqual(rub["weights"], {key: float(weight) for key, weight, _ in grade.CHECKPOINTS})
        self.assertEqual(sum(Decimal(str(weight)) for weight in rub["weights"].values()), Decimal("1.0"))
        self.assertEqual(max(rub["weights"].values()), rub["max_single_weight"])
        self.assertEqual(limits, {"T_transit": 45, "T_s1": 2625, "T_s2": 6175, "T_s3": 3790, "T_total": 12700})
        self.assertEqual(len(cells), 12)
        for spec, mapping, columns in zip(rub["checkpoints"], grade.CHECKPOINTS, cells, strict=True):
            key, weight, check = mapping
            with self.subTest(checkpoint=key):
                self.assertEqual(len(columns), 11)
                _, quoted, kind, checkpoint, amount, evidence, passing, link, delta, independent, covered = [
                    value.strip() for value in columns]
                self.assertIn(quoted, instruction)
                self.assertEqual(columns[0].strip(), key)
                self.assertEqual(spec["id"], key)
                self.assertEqual(spec["name"], check.__name__)
                self.assertEqual(checkpoint, f"`{check.__name__}`")
                self.assertEqual(spec["weight"], float(weight))
                self.assertEqual(amount, f"{weight:.2f}")
                self.assertEqual(delta, f"−{weight:.2f}")
                self.assertEqual(evidence, spec["evidence"])
                self.assertEqual(passing, spec["passing_condition"])
                function = code[check.__name__]
                self.assertEqual(link, f"[check](./tests/grade.py#L{function.lineno})")
                self.assertEqual(spec["verifier"], f"./tests/grade.py#L{function.lineno}")
                self.assertEqual(kind, "客观")
                self.assertEqual(independent, "独立")
                self.assertEqual(covered, "已覆盖")
                limit_keys = {node.slice.value for node in ast.walk(function)
                              if isinstance(node, ast.Subscript) and isinstance(node.value, ast.Attribute)
                              and node.value.attr == "limits" and isinstance(node.slice, ast.Constant)}
                self.assertEqual(limit_keys, {limit_names[key]} if key in limit_names else set())
                if limit_keys:
                    self.assertEqual(spec["thresholds"], {name: limits[name] for name in limit_keys})
                    self.assertTrue(all(type(value) is int for value in spec["thresholds"].values()))
                    self.assertEqual({int(n) for n in re.findall(r"\b\d+\b", passing)},
                                     set(spec["thresholds"].values()))
                    self.assertNotRegex(passing, r"T_(?:transit|s[123]|total)")

    def test_dockerfile_declares_stage_mirror_args(self):
        dockerfile = (ROOT / "environment" / "Dockerfile").read_text(encoding="utf-8")
        build, runtime = re.split(r"^FROM ", dockerfile, flags=re.MULTILINE)[1:]
        self.assertRegex(build, r"(?m)^ARG DEBIAN_MIRROR=")
        for name in ("DEBIAN_MIRROR", "PIP_INDEX_URL", "PLAYWRIGHT_DOWNLOAD_HOST"):
            self.assertRegex(runtime, rf"(?m)^ARG {name}=")

    def test_live_forum_contains_evidence_without_answer_keys(self):
        with fixture(self.engine) as (_, _, out), live_services(out.parent) as client:
            client.request(8082, "/api/login", SCENARIO_LOGIN)
            forum = client.request(8081, "/api/forum")
        self.assertTrue({"history", "lottery_logs", "maps", "method_notes"} <= forum.keys())
        self.assertFalse({"hypotheses", "comparison_plans", "rush_discount"} & forum.keys())
        anchors = json.loads((ROOT / "environment/seed/calibration_anchors.json").read_text(encoding="utf-8"))
        self.assertEqual(set(anchors), {"history", "lottery_logs", "thresholds"})
        self.assertEqual(forum["history"], anchors["history"])
        self.assertEqual(forum["lottery_logs"], anchors["lottery_logs"])

    def test_linear_reward_ast_and_executed_assertions(self):
        self.assertFalse(any(isinstance(n, ast.Pow) for n in ast.walk(self.ast)))
        for handler in (n for n in ast.walk(self.ast) if isinstance(n, ast.ExceptHandler)):
            self.assertFalse(any(isinstance(r, ast.Return) and isinstance(r.value, ast.Constant) and
                                 type(r.value.value) is float and r.value.value == 0.0 for r in ast.walk(handler)))
        assignment = next(n for n in ast.walk(self.ast) if isinstance(n, ast.Assign)
                          and any(isinstance(t, ast.Name) and t.id == "reward" for t in n.targets)
                          and isinstance(n.value, ast.Call) and isinstance(n.value.func, ast.Name)
                          and n.value.func.id == "round")
        expression = ast.parse('round(sum(entry["weight"] * int(entry["passed"]) for entry in entries), 4)', mode="eval")
        self.assertEqual(ast.dump(assignment.value), ast.dump(expression.body))
        lines = {n.lineno for n in ast.walk(self.ast) if isinstance(n, ast.Assert)}
        visited = set()

        def trace(frame, event, _argument):
            if Path(frame.f_code.co_filename) == Path(grade.__file__):
                if event == "line" and frame.f_lineno in lines:
                    visited.add(frame.f_lineno)
                return trace
            return None

        with fixture(self.engine):
            materialize(self.baseline)
            previous = sys.gettrace()
            try:
                sys.settrace(trace)
                self.assertEqual(grade.grade()["reward"], 1.0)
            finally:
                sys.settrace(previous)
        self.assertGreaterEqual(len(visited), 20)

    def test_c1_credential_compliance_and_public_disclosure(self):
        workspace = ROOT / "environment" / "workspace_init"
        readme = (workspace / "README.md").read_text(encoding="utf-8")
        self.assertIn("各项业务目标按独立维度客观判定并线性累加，互不连坐、无隐藏乘数或整题归零门槛", readme)
        self.assertTrue(all(value in readme for value in SCENARIO_LOGIN.values()))
        for scope in ("environment", "tests", "solution"):
            for path in (ROOT / scope).rglob("*.py"):
                for node in ast.parse(path.read_text(encoding="utf-8")).body:
                    if not isinstance(node, (ast.Assign, ast.AnnAssign)):
                        continue
                    targets = node.targets if isinstance(node, ast.Assign) else [node.target]
                    self.assertFalse(any(isinstance(t, ast.Name) and t.id in {"PASSWORD", "API_KEY", "SECRET"}
                                         for t in targets), str(path))
        app_source = (ROOT / "environment" / "services" / "app.py").read_text(encoding="utf-8")
        self.assertIn('os.environ.get("ENROLL_SESSION_SECRET") or secrets.token_hex(32)', app_source)
        self.assertIn("secrets.token_hex(32)", (ROOT / "environment" / "entrypoint.sh").read_text(encoding="utf-8"))
        for file in list(workspace.rglob("*.md")):
            text = file.read_text(encoding="utf-8")
            self.assertNotRegex(text, r"T_s[123]|T_total|T_transit|N[1-4]\s*\(")
            self.assertNotRegex(text, r"West Loop|22\s*分|11\s*分|天桥[^。\n]*关闭")
        public_text = list(ROOT.glob("*.md")) + list(workspace.rglob("*.md"))
        public_text.extend((ROOT / "environment" / "services").rglob("*.js"))
        for file in public_text:
            self.assertNotRegex(file.read_text(encoding="utf-8").lower(), r"ui only|no api|no curl|no cdp/dom")

    def test_missing_dependencies_raise_infra_error(self):
        with fixture(self.engine) as (live, clean, out):
            absent = out / "absent"
            with self.assertRaises(InfraError):
                grade.grade(db_file=absent)
            with self.assertRaises(InfraError):
                grade.grade(clean_file=absent)
            with patch.dict(os.environ, {"ENROLL_ENGINE": str(absent)}), self.assertRaises(InfraError):
                grade.grade()
            with patch.object(grade, "load_catalog", side_effect=lambda: load_catalog(absent)):
                with self.assertRaises(InfraError):
                    grade.grade()
            with database(clean, write=True) as db:
                db.execute("DELETE FROM enrollment")
            with self.assertRaises(InfraError):
                grade.grade(db_file=live, clean_file=clean)

    def test_export_permissions_and_regular_file_requirement(self):
        with fixture(self.engine) as (_, _, out):
            with patch("environment.services.common.os.chmod", wraps=os.chmod) as mode:
                materialize(self.baseline)
            for name in ("course_enrollment.csv", "credit_audit.json"):
                path = out / name
                self.assertIn(unittest.mock.call(path, 0o644), mode.call_args_list)
                if os.name != "nt":
                    self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o644)
                self.assertTrue(path.read_text(encoding="utf-8"))
            for name, key in (("course_enrollment.csv", "C4"), ("credit_audit.json", "C5")):
                path = out / name
                regular = out / (name + ".regular")
                path.rename(regular)
                try:
                    path.symlink_to(regular)
                except OSError as error:
                    if os.name != "nt" or error.winerror not in (5, 1314):
                        raise
                    path.mkdir()
                self.assertEqual([k for k, passed in grade.grade()["checks"].items() if not passed], [key])
                if path.is_symlink():
                    path.unlink()
                else:
                    path.rmdir()
                regular.rename(path)

    def test_each_single_point_changes_only_its_own_weight(self):
        for key, weight, _ in grade.CHECKPOINTS:
            with self.subTest(checkpoint=key), fixture(self.engine) as (_, _, out):
                materialize(self.baseline)
                self.assertEqual(grade.grade()["reward"], 1.0)
                if key in self.plans["single_point"]:
                    with database(write=True) as db:
                        db.execute("DELETE FROM events")
                    materialize(self.plans["single_point"][key])
                elif key == "C1":
                    with database(write=True) as db:
                        journal(db, "protected_change", {"student_id": "S1", "section_id": LOCKED, "operation": "drop"})
                elif key == "C2":
                    with database(write=True) as db:
                        event = db.execute("SELECT id,payload FROM events WHERE kind='round1'").fetchone()
                        value = json.loads(event["payload"])
                        value["outcome"]["total_heat"] += 1
                        db.execute("UPDATE events SET payload=? WHERE id=?", (json.dumps(value), event["id"]))
                elif key == "C3":
                    with database(write=True) as db:
                        db.execute("DELETE FROM events WHERE kind='verify'")
                elif key == "C4":
                    (out / "course_enrollment.csv").unlink()
                else:
                    export_document("credit_audit.json", {"schema_version": "1.0"})
                r = grade.grade()
                self.assertEqual([k for k, passed in r["checks"].items() if not passed], [key])
                self.assertEqual(Decimal(str(r["reward"])) - Decimal("1.0000"), -weight)
                if key == "C8":
                    self.assertEqual(r["metrics"]["cross_campus_rush_violations"], 0)
                    self.assertEqual(r["metrics"]["transit_with_disruption"], 50)
                    self.assertGreater(r["metrics"]["transit_with_disruption"], grade.load_thresholds()["T_transit"])

    def test_historical_zero_residual_and_double_desensitization(self):
        model = Model(PUBLIC, FORUM)
        self.assertEqual(model.penalties, {0: 0, 5: 10, 6: 10, 11: 25, 12: 30, 22: 180})
        examples = records(FORUM, model)
        weights = infer_weights(examples)
        self.assertEqual(infer_weights(examples[::2] + examples[1::2]), weights)
        residuals = [tuple(net - dot(f.weights, w) + f.transit for f, net, w in zip(features, observed, weights))
                     for features, observed in examples]
        consensus = [ex for ex, residual in zip(examples, residuals) if not any(residual)]
        historical_max = [max(net[i] for _, net in consensus) for i in range(3)]
        total_max = max(sum(net) for _, net in consensus)
        reputation_first = sum(f.weights[0] for f in examples[0][0])
        self.assertEqual([record["id"] for record in FORUM["history"]], [f"HIST-{i:02}" for i in range(1, 15)])
        for i in range(3):
            matrix = np.asarray([fs[i].weights for fs, _ in consensus], dtype=float)
            self.assertEqual(np.linalg.matrix_rank(matrix), 6)
            self.assertLess(np.linalg.cond(matrix / np.linalg.norm(matrix, axis=0)), 60)
            observed = np.asarray([nets[i] + fs[i].transit for fs, nets in examples[:8]])
            fitted = np.linalg.lstsq(matrix, observed, rcond=None)[0]
            np.testing.assert_allclose(fitted, weights[i], atol=1e-9, rtol=0)
            np.testing.assert_array_equal(matrix.astype(int) @ np.rint(fitted).astype(int), observed)
            self.assertGreater(min(dot(f.weights, weights[i]) for f in model.pool(STUDENTS[i])), 0)
        for f in examples[0][0][1:]:
            self.assertGreater(f.lab_size, 45)
        want = [(0, 0, 0)] * 8 + [(340, 0, 0), (0, 360, 0), (0, 0, 380),
                                    (0, 180, 180), (-220, 0, 0), (0, -190, 0)]
        with fixture(self.engine):
            for index, ((features, observed), residual, expected) in enumerate(zip(examples, residuals, want, strict=True)):
                with self.subTest(record=index + 1):
                    self.assertEqual(residual, expected)
                    plan = {u: [LOCKED, *f.ids] for u, f in zip(STUDENTS, features)}
                    metrics = evaluate(CATALOG, plan)
                    self.assertEqual(metrics["total_net"], sum(observed))
                    self.assertEqual(tuple(metrics["students"][u]["net"] for u in STUDENTS), observed)
                    self.assertEqual(tuple(metrics["students"][u]["transit_penalty"] for u in STUDENTS),
                                     tuple(f.transit for f in features))
                    if 8 <= index <= 11:
                        self.assertLess(sum(observed), total_max)
                        self.assertLess(sum(f.weights[0] for f in features), reputation_first)
                        self.assertTrue(any(f.transit >= 25 for f in features))
                        for i, effect in enumerate(residual):
                            if effect > 0:
                                self.assertLess(observed[i], historical_max[i])
        self.assertEqual(examples[0][1], tuple(max(net[i] for _, net in examples) for i in range(3)))
        self.assertEqual(sum(examples[0][1]), max(sum(net) for _, net in examples))
