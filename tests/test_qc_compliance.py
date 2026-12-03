"""Verify task packaging, agent-facing copy and source-linked scoring coverage."""

import ast
import json
import re
import tomllib
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HEADER = "编号 | 要求 | 类型 | 证据 | 判定标准 | 实现方式 | 评分方式 | 覆盖状态"
CHECKPOINT_IDS = [f"C{i}" for i in range(1, 14)]
FORMULA = "Reward = round(sum(w_i * pass_i), 4)"
HIDDEN = re.compile(
    r"(?<![\w.])(?:09:45|10:00|13:15|19:15|20:30|16\.9|17\.6|15\.7|19\.5|18\.9|5\.5"
    r"|(?:59|58|410|760)(?:\.00)?)(?![\w.])"
    r"|rival_aggression_delta|aggression_count_after"
    r"|(?:rival|对手盘).{0,12}(?:trigger threshold|触发阈值)",
    re.IGNORECASE,
)
ACCESS_BAN = re.compile(
    r"(?:禁止|不得|不允许|不可|不能|只能|仅限).{0,14}(?:API|curl|DOM|CDP|浏览器|界面)"
    r"|(?:API|curl|DOM|CDP|浏览器|界面).{0,8}(?:禁止|不得|不允许)"
    r"|(?:do not|must not|never|cannot|forbid|only use).{0,20}(?:API|curl|DOM|CDP|browser|UI)",
    re.IGNORECASE,
)


def content(relative):
    return (ROOT / relative).read_text(encoding="utf-8")


def functions(tree):
    return {node.name: node for node in ast.walk(tree) if isinstance(node, ast.FunctionDef)}


def registrations(tree):
    assignment = next(
        node for node in functions(tree)["_grade"].body
        if isinstance(node, ast.Assign)
        and any(isinstance(target, ast.Name) and target.id == "checks" for target in node.targets)
    )
    return assignment.value.elts


def span(node):
    return node.lineno, node.end_lineno


class Compliance(unittest.TestCase):
    def test_instruction(self):
        instruction = content("instruction.md").strip()
        self.assertLessEqual(len(instruction), 230)
        self.assertNotRegex(instruction, r"(?m)^\s*(?:\d+[.)、]|[一二三四五六七八九十]+[、.)]|第[一二三四五六七八九十\d]+步)")
        self.assertNotRegex(instruction, ACCESS_BAN)
        self.assertNotRegex(instruction, HIDDEN)

    def test_proposal(self):
        proposal = content("proposal.md")
        self.assertEqual(len([line for line in proposal.splitlines() if line.strip()]), 1)
        for marker in ("业务场景", "什么岗位", "目的和意义", "交付给谁", "对方拿到后"):
            self.assertIn(marker, proposal)
        self.assertNotRegex(proposal, "本任务旨在|考察智能体")
        self.assertNotRegex(proposal, ACCESS_BAN)
        self.assertNotRegex(proposal, HIDDEN)

    def test_workspace_and_ui_have_no_spoilers(self):
        files = [
            *(ROOT / "environment/workspace_init").rglob("*.md"),
            *(ROOT / "environment/services/assets").glob("*.js"),
        ]
        for file in files:
            with self.subTest(file=file.name):
                text = file.read_text(encoding="utf-8")
                self.assertNotRegex(text, ACCESS_BAN)
                self.assertNotRegex(text, HIDDEN)
        for name in ("ems_console", "power_exchange", "energy_finance"):
            tree = ast.parse(content(f"environment/services/{name}.py"))
            dashboard = next(
                node.args[1].value for node in ast.walk(tree) if isinstance(node, ast.Call)
                and isinstance(node.func, ast.Name) and node.func.id == "create_portal"
            )
            self.assertNotRegex(dashboard, HIDDEN)

    def test_checkpoint_headers_and_exact_line_references(self):
        documentation = content("verifier-checkpoints.md").splitlines()
        self.assertEqual(documentation[0], "# Verifier Checkpoints (`grid-dispatch/microgrid-peak-bidding` v0.3.0)")
        checkpoints = [line for line in documentation if line.startswith("|")]
        self.assertEqual(checkpoints[0], f"| {HEADER} |")
        self.assertEqual(len(checkpoints), 15)
        for entry in checkpoints:
            self.assertEqual(len(entry.strip("|").split("|")), 8)
        rows = [[cell.strip() for cell in entry.strip("|").split("|")] for entry in checkpoints[2:]]
        self.assertEqual([cells[0] for cells in rows], CHECKPOINT_IDS)

        tree = ast.parse(content("tests/grade.py"))
        definitions = functions(tree)
        specs = json.loads(content("rubric.json"))["checkpoints"]
        self.assertEqual(len(specs), len(CHECKPOINT_IDS))
        self.assertEqual(len(registrations(tree)), len(CHECKPOINT_IDS))
        for cols, registration, spec in zip(rows, registrations(tree), specs):
            check, requirement, kind, evidence, criterion, implementation, scoring, coverage = cols
            with self.subTest(check=check):
                registered_spec, fn = registration.elts
                self.assertEqual(check, spec["id"])
                self.assertEqual(ast.literal_eval(registered_spec), {k: spec[k] for k in ("id", "name", "weight")})
                self.assertIn(f"`{spec['name']}`", requirement)
                self.assertEqual(kind, "客观")
                self.assertTrue(evidence)
                self.assertEqual(criterion, spec["criterion"])
                self.assertEqual(scoring, f"二元客观检查点：通过得 {spec['weight']:.2f}，未通过得 0（独立计分，无连坐）")

                definition = definitions[fn.id]
                helper_names = {
                    node.func.id for node in ast.walk(definition)
                    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in definitions
                }
                spans = {span(registration), span(definition), *(span(definitions[name]) for name in helper_names)}
                links = implementation.split("、")
                self.assertEqual(len(links), len(spans))
                found = set()
                for link in links:
                    match = re.fullmatch(r"\[(tests/grade\.py#L(\d+)(?:-L(\d+))?)\]\(\1\)", link)
                    self.assertIsNotNone(match, link)
                    start, end = match.group(2, 3)
                    found.add((int(start), int(end or start)))
                self.assertEqual(found, spans)

                self.assertIn("已覆盖", coverage)
                sources = re.findall(r"\[[^\]]+\]\(([^)]+)\)((?:「[^」]+」)+)", coverage)
                self.assertEqual(len(sources), 2)
                self.assertEqual(sources[0][0], "instruction.md")
                self.assertIn(sources[1][0], {
                    "environment/workspace_init/docs/grid_market_rules.md",
                    "environment/workspace_init/docs/delivery_schema.md",
                })
                for path, quotes in sources:
                    for quote in re.findall(r"「([^」]+)」", quotes):
                        self.assertIn(quote, content(path))

    def test_additive_rubric(self):
        rubric = json.loads(content("rubric.json"))
        self.assertEqual(rubric["task_id"], "grid-dispatch/microgrid-peak-bidding")
        self.assertEqual(rubric["version"], "0.3.0")
        self.assertEqual(rubric["subjective_items"], "无主观项")
        self.assertEqual(rubric["subjective_weight"], 0.0)
        self.assertEqual(rubric["formula"], FORMULA)
        self.assertTrue({"hard_gates", "continuous", "multipliers", "multiplier_on_fail"}.isdisjoint(rubric))
        specs = rubric["checkpoints"]
        self.assertEqual([cp["id"] for cp in specs], CHECKPOINT_IDS)
        self.assertTrue(all(cp["type"] == "objective" and cp["criterion"] for cp in specs))
        weights = rubric["weights"]
        self.assertEqual(weights, {cp["id"]: cp["weight"] for cp in specs})
        self.assertEqual(list(weights.values()), [0.03] * 4 + [0.02] * 2 + [0.03] * 3 + [0.25, 0.25, 0.20, 0.05])
        self.assertEqual(sum(weights.values()), 1.0)
        self.assertLessEqual(max(weights.values()), 0.30)

        thresholds = {"C10": 155500.0, "C11": 154800.0, "C12": 153600.0, "C13": 153300.0}
        self.assertEqual(rubric["cost_thresholds_cny"], thresholds)
        definitions = functions(ast.parse(content("tests/grade.py")))
        for checkpoint, threshold in thresholds.items():
            expected = ast.parse(f"cost <= {threshold} + 1e-6", mode="eval").body
            check = definitions[f"check_{checkpoint.lower()}"].body[0]
            self.assertIsInstance(check, ast.Assert)
            self.assertEqual(ast.dump(check.test), ast.dump(expected))

    def test_verifier_ast(self):
        source = content("tests/grade.py")
        tree = ast.parse(source)
        checks = [node for node in ast.walk(functions(tree)["_grade"]) if isinstance(node, ast.Assert)]
        self.assertGreaterEqual(len(checks), 10)
        self.assertGreaterEqual(sum(isinstance(node, ast.Assert) for node in ast.walk(tree)), 18)
        self.assertNotRegex(source, r"\b(?:g_hard|zero_report|multiplier_on_fail|S_ops|S_opt|u_econ)\b")
        self.assertFalse(any(isinstance(node, ast.Pow) for node in ast.walk(tree)))
        for filename in ("tests/grade.py", "tests/test_calibration.py"):
            parsed = ast.parse(content(filename))
            for node in ast.walk(parsed):
                if isinstance(node, ast.ExceptHandler):
                    self.assertFalse(any(isinstance(child, ast.Return) for child in ast.walk(node)),
                                     f"{filename}:{node.lineno}")

    def test_task_and_runtime_layout(self):
        task = tomllib.loads(content("task.toml"))
        self.assertEqual(task["environment"]["network_mode"], "public")
        self.assertEqual(task["metadata"]["scenario"], "其他")
        self.assertEqual(task["schema_version"], "1.3")
        self.assertEqual(task["task"]["version"], "0.3.0")
        self.assertEqual(task["artifacts"], ["/workspace/output", "/var/lib/grid-ops"])
        launcher = (ROOT / "tests/test.sh").read_bytes()
        self.assertNotIn(b"\r", launcher)
        self.assertTrue(launcher.endswith(b"exec python3 /tests/grade.py\n"))
        dockerfile = content("environment/Dockerfile")
        supervisor = content("environment/supervisord.conf")
        for key, path in {
            "GRID_DB_PATH": "/var/lib/grid-ops/grid.db",
            "BASELINE_DB_PATH": "/var/lib/grid-ops/baseline.db",
            "TRUTH_PATH": "/opt/services/ground_truth.json",
            "SIM_ENGINE_BIN": "/opt/services/engine/sim_engine",
        }.items():
            self.assertIn(f'{key}="{path}"', dockerfile)
            self.assertIn(f'{key}="{path}"', supervisor)
        build, runtime = dockerfile.split("FROM python:", 1)
        self.assertIn("COPY engine/grid_engine.c", build)
        self.assertIn("COPY --from=engine-build /build/sim_engine", runtime)
        self.assertNotIn("grid_engine.c", runtime)
        rubric = json.loads(content("rubric.json"))
        self.assertEqual(rubric["version"], task["task"]["version"])
        seed = ast.parse(content("environment/seed/init_db.py"))
        seed_anchors = {node.targets[0].id.lower().replace("c_", "C_"): node.value.value
                        for node in seed.body if isinstance(node, ast.Assign)
                        and isinstance(node.targets[0], ast.Name) and node.targets[0].id in {"C_STAR", "C_NAIVE"}}
        self.assertEqual(rubric["anchors"], seed_anchors)

    def test_ems_forecast_and_png_do_not_invoke_engine_or_print_hidden_labels(self):
        source = content("environment/services/ems_console.py")
        self.assertNotRegex(source, r"grid_engine|sim_engine|subprocess|SIM_ENGINE_BIN|\bengine\s*\(")
        tree = ast.parse(source)
        definitions = functions(tree)
        routes = {
            decorator.args[0].value: node.name
            for node in definitions.values() for decorator in node.decorator_list
            if isinstance(decorator, ast.Call) and isinstance(decorator.func, ast.Attribute)
            and decorator.func.attr == "get"
        }
        for route in ("/api/ems/forecast/hourly", "/api/ems/telemetry.png"):
            self.assertIn(route, routes)
        self.assertIn("FORECAST_SQL", ast.unparse(definitions[routes["/api/ems/forecast/hourly"]]))
        self.assertIn("render_telemetry", ast.unparse(definitions[routes["/api/ems/telemetry.png"]]))
        for name in ("render_telemetry", "grid", "series", "telemetry"):
            self.assertNotRegex(ast.unparse(definitions[name]), HIDDEN)
        grid = ast.unparse(definitions["grid"])
        self.assertIn("for value in xticks", grid)
        self.assertIn("for value in yticks", grid)
        plot = ast.unparse(definitions["render_telemetry"])
        self.assertIn("upper.grid(range(0, 25, 2), range(0, 31, 5))", plot)
        self.assertIn("efficiency.grid(range(0, 9, 2), range(0, 101, 20))", plot)
        self.assertEqual(plot.count("upper.series("), 2)
        self.assertIn("upper.dashed(14.5, red)", plot)
        self.assertNotRegex(plot, r"dispatch|\bsoc\b|\.ellipse\(")
        self.assertNotIn("dispatch_rows", ast.unparse(definitions["telemetry"]))


if __name__ == "__main__":
    unittest.main()
