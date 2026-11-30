"""Verify task packaging, agent-facing copy and source-linked scoring coverage."""

import ast
import json
import re
import tomllib
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HEADER = "编号 | 要求 | 类型 | 证据 | 判定标准 | 实现方式 | 评分方式 | 覆盖状态"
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
        checkpoints = [line for line in content("verifier-checkpoints.md").splitlines() if line.startswith("|")]
        self.assertEqual(checkpoints[0], f"| {HEADER} |")
        self.assertEqual(len(checkpoints), 10)
        source = content("tests/grade.py").splitlines()
        self.assertEqual([line.split("|")[1].strip() for line in checkpoints[2:]],
                         ["G1", "G2", "G3", "G4", "G5", "G6", "S_ops", "S_opt"])
        for entry in checkpoints:
            self.assertEqual(len(entry.strip("|").split("|")), 8)
        for entry in checkpoints[2:]:
            cols = [c.strip() for c in entry.strip("|").split("|")]
            check = cols[0]
            self.assertIn("客观", cols[2])
            self.assertIn("已覆盖", cols[7])
            with self.subTest(check=check):
                spans = [(int(start), int(end or start))
                         for start, end in re.findall(r"tests/grade\.py#L(\d+)(?:-L(\d+))?", entry)]
                self.assertTrue(spans)
                self.assertTrue(all(1 <= start <= end <= len(source) for start, end in spans))
                coverage = {line for start, end in spans for line in range(start, end + 1)}
                if check in {"G1", "G2"}:
                    real_lines = {n for n, line in enumerate(source, 1) if f'return zero_report("{check}")' in line}
                elif check.startswith("G"):
                    real_lines = {n for n, line in enumerate(source, 1) if f'failed_gates.append("{check}")' in line}
                else:
                    variables = {"S_ops": ("operations =", "s_ops ="),
                                 "S_opt": ("u_econ =", "u_econ *=", "s_opt =")}[check]
                    real_lines = {n for n, line in enumerate(source, 1)
                                  if any(token in line for token in variables)}
                    real_lines.update(n for n, line in enumerate(source, 1) if '"base_score": 0.15 * s_ops' in line)
                self.assertTrue(real_lines)
                self.assertTrue(real_lines <= coverage)

    def test_task_and_runtime_layout(self):
        task = tomllib.loads(content("task.toml"))
        self.assertEqual(task["environment"]["network_mode"], "public")
        self.assertEqual(task["metadata"]["scenario"], "其他")
        self.assertEqual(task["schema_version"], "1.3")
        self.assertEqual(task["task"]["version"], "0.2.0")
        self.assertEqual(task["artifacts"], ["/workspace/output", "/var/lib/grid-ops"])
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
