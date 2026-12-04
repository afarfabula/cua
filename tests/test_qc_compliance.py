import ast
import hashlib
import json
import math
import re
import shlex
import tomllib
import unittest

from harness import ANCHORS, ROOT
from grade import CHECKPOINTS, COST_THRESHOLDS_CENTS, FORMULA, TASK_ID, TASK_VERSION


class ComplianceTests(unittest.TestCase):
    def test_frozen_files_and_utf8_lf(self):
        frozen = {
            "instruction.md": "ba66d96c881965f9e25a52578ba18cea74b724a68643cdd2fe9993de1260d9ed",
            "proposal.md": "87d7483d9185ef358b57fe12272c4ec487d61cb2e5ebbc5d115840db1b47be78",
        }
        for name, digest in frozen.items():
            self.assertEqual(hashlib.sha256((ROOT / name).read_bytes()).hexdigest(), digest)
        suffixes = {".c", ".py", ".sh", ".html", ".md", ".json", ".toml", ".conf"}
        paths = list(ROOT.iterdir())
        for subdir in ("environment", "solution", "tests"):
            paths.extend((ROOT / subdir).rglob("*"))
        for path in paths:
            if path.suffix in suffixes or path.name in {"Dockerfile", ".dockerignore", ".gitignore", ".gitattributes"}:
                with self.subTest(file=path.relative_to(ROOT)):
                    content = path.read_bytes()
                    self.assertFalse(content.startswith(b"\xef\xbb\xbf"))
                    self.assertNotIn(b"\r", content)
                    self.assertTrue(content.endswith(b"\n"))
                    content.decode("utf-8")

    def test_hybrid_language(self):
        english = ["ui" + r"[-\s]+only", "no" + r"\s+api", "only" + r"\s+(?:the\s+)?(?:ui|browser)",
                   r"(?:forbid|prohibit|disallow)[a-z]*\s+(?:api|dom|cdp)"]
        chinese = [r"(?:只\s*能|仅\s*限)\s*(?:使?用\s*)?(?:UI|浏览器)",
                   r"(?:禁\s*止|不\s*能|不\s*得)\s*(?:使?用\s*)?(?:API|DOM|CDP)"]
        rules = re.compile("|".join(english + chinese), re.IGNORECASE)
        check = [*ROOT.glob("*.md"), *(ROOT / "environment").rglob("*.md"),
                 *(ROOT / "environment" / "services").glob("*.py"), *(ROOT / "environment").rglob("*.html"),
                 *(ROOT / "tests").glob("test_*.py")]
        for file in check:
            with self.subTest(file=file.relative_to(ROOT)):
                self.assertIsNone(rules.search(file.read_text(encoding="utf-8")))

    def test_readme_only_lists_public_curl_examples(self):
        readme = (ROOT / "environment" / "workspace_init" / "README.md").read_text(encoding="utf-8")
        fenced = "\n".join(re.findall(r"```(?:sh|bash)(.*?)```", readme, flags=re.S))
        endpoint = re.compile(r"/api/[a-zA-Z0-9_./-]+")
        examples = endpoint.findall(fenced)
        self.assertEqual(len(re.findall(r"^\s*curl\s", fenced, flags=re.M)), 5)
        self.assertEqual(len(examples), 5)
        self.assertEqual(set(examples), {
            "/api/login", "/api/bom/matrix_yield.png", "/api/procurement/state",
            "/api/procurement/history", "/api/session/status",
        })
        self.assertEqual(set(endpoint.findall(readme)), set(examples))
        spoilers = re.compile(
            r"T_(?:sup|win)|R_crit|delta_(?:pwr|net)|(?:pwr|net)_delta|surge|contraction_pct|slip_days|"
            r"spot[_\s]+(?:squeeze|pct|days)|thermal[_\s]+(?:pair|derate|penalty)|"
            r"联动热惩罚|热耦合|阈值|\b0\.9[34]0*\b|\b(?:766707|964536|1210136|707784|867378|793966|1023854)\b",
            re.IGNORECASE,
        )
        self.assertIsNone(spoilers.search(readme))
        weeks = set(re.findall(r"\bWK-\d+\b", readme))
        self.assertTrue({"WK-3", "WK-1"} <= weeks <= {"WK-3", "WK-2", "WK-1"})

    def test_checkpoints_resolve_to_grader_lines(self):
        markdown = (ROOT / "verifier-checkpoints.md").read_text(encoding="utf-8")
        self.assertEqual(markdown.splitlines()[0], "# 验收检查点 (smt-ops/bom-kitting-lockin v0.4.0)")
        rows = [[cell.strip() for cell in line.split("|")[1:-1]]
                for line in markdown.splitlines() if line.startswith("|")]
        self.assertEqual(rows[0],
                         ["编号", "要求", "类型", "证据", "判定标准", "实现方式", "评分方式", "覆盖状态"])
        source = (ROOT / "tests" / "grade.py").read_text(encoding="utf-8")
        functions = {node.name: node for node in ast.walk(ast.parse(source)) if isinstance(node, ast.FunctionDef)}
        self.assertEqual([row[0] for row in rows[2:]], [f"C{i}" for i in range(1, 11)])
        for row in rows:
            self.assertEqual(len(row), 8)
        for row in rows[2:]:
            checkpoint = row[0]
            with self.subTest(checkpoint=checkpoint):
                self.assertEqual(row[2], "客观")
                check = functions[f"check_{checkpoint.lower()}"]
                link = f"tests/grade.py#L{check.lineno}-L{check.end_lineno}"
                self.assertEqual(row[5], f"[{link}]({link})")
                self.assertTrue(any(isinstance(node, ast.Assert) for node in ast.walk(check)))

    def test_grader_uses_assertions_without_collective_kill_gates(self):
        source = (ROOT / "tests" / "grade.py").read_text(encoding="utf-8")
        nodes = list(ast.walk(ast.parse(source)))
        self.assertGreaterEqual(sum(isinstance(node, ast.Assert) for node in nodes), 20)
        handlers = [node for node in nodes if isinstance(node, ast.ExceptHandler)]
        self.assertFalse(any(isinstance(child, ast.Return) for handler in handlers for child in ast.walk(handler)))
        self.assertNotIn("hard_gates", source)
        for node in nodes:
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "all":
                self.assertFalse(any(isinstance(arg, ast.Call) and isinstance(arg.func, ast.Attribute)
                                     and arg.func.attr == "values" for arg in node.args))

    def test_metadata_rubric_and_screenshot_cleanup(self):
        task = (ROOT / "task.toml").read_text(encoding="utf-8")
        spec = tomllib.loads(task)
        self.assertEqual(spec["schema_version"], "1.3")
        self.assertEqual(spec["task"]["name"], "smt-ops/bom-kitting-lockin")
        self.assertEqual(spec["task"]["version"], "0.4.0")
        self.assertEqual(spec["environment"]["network_mode"], "public")
        self.assertRegex(
            spec["environment"]["rock_docker_image"],
            r"\Arock-open-registry-vpc\.cn-shanghai\.cr\.aliyuncs\.com/instance/"
            r"webide-label-l3-siriser-browserusepublic:4728-237995-v\d+\Z",
        )
        self.assertEqual(
            spec["environment"]["docker_image"],
            "agent-platform-d2-registry-vpc.cn-hongkong.cr.aliyuncs.com/instance/"
            "siriser-browserusepublic:v1-4728_237995_instance",
        )
        context = ROOT / "environment"
        dockerfile = (context / "Dockerfile").read_text(encoding="utf-8")
        self.assertNotRegex(dockerfile, r"(?i)smt[-_]plan[-_]search")
        # The builder compiles the named source. Only the final stage ships to the agent.
        runtime = re.split(r"^\s*FROM\s+", dockerfile, flags=re.IGNORECASE | re.MULTILINE)[-1]
        for args in re.findall(r"^\s*(?:COPY|ADD)\s+(.+)$", runtime.replace("\\\n", " "),
                               flags=re.IGNORECASE | re.MULTILINE):
            flags = []
            while args.startswith("--"):
                flag, args = args.split(maxsplit=1)
                flags.append(flag)
            *sources, destination = json.loads(args) if args.startswith("[") else shlex.split(args)
            with self.subTest(sources=sources, destination=destination):
                self.assertFalse(any(path.rstrip("/").lower().endswith(".c") for path in (*sources, destination)))
                if any(flag.startswith("--from=") for flag in flags):
                    self.assertEqual(sources, ["/build/smt_bom_engine"])
                else:
                    for source in sources:
                        pattern = source.lstrip("/")
                        paths = [context] if pattern in {"", "."} else context.glob(pattern)
                        for path in paths:
                            files = path.rglob("*") if path.is_dir() else [path]
                            self.assertFalse(any(item.suffix.lower() == ".c" or
                                                 re.search(r"(?i)smt[-_]plan[-_]search", item.name) for item in files))
        rubric = json.loads((ROOT / "rubric.json").read_text(encoding="utf-8"))
        self.assertEqual(rubric["task_id"], spec["task"]["name"])
        self.assertEqual(rubric["task_id"], TASK_ID)
        self.assertEqual(rubric["version"], spec["task"]["version"])
        self.assertEqual(rubric["version"], TASK_VERSION)
        self.assertEqual(rubric["formula"], "Reward = round(sum(w_i * pass_i), 4)")
        self.assertEqual(rubric["formula"], FORMULA)
        self.assertEqual(rubric["subjective_items"], "无主观项")
        self.assertEqual(rubric["subjective_weight"], 0.0)
        self.assertEqual(rubric["currency_unit"], "CNY cents")
        self.assertEqual(rubric["anchors"], json.loads(ANCHORS.read_text(encoding="utf-8")))
        self.assertEqual(rubric["anchors"], {"C_opt": 766707, "C_naive": 1210136, "FLOOR": 0, "EXP": 1.0})
        self.assertEqual(rubric["cost_thresholds_cents"], {"C7": 900000, "C8": 865000, "C9": 840000, "C10": 805000})
        self.assertEqual(rubric["cost_thresholds_cents"], COST_THRESHOLDS_CENTS)
        checkpoints = rubric["checkpoints"]
        self.assertEqual([cp["id"] for cp in checkpoints], [f"C{i}" for i in range(1, 11)])
        self.assertEqual(rubric["weights"], {cp["id"]: cp["weight"] for cp in checkpoints})
        self.assertEqual(rubric["weights"], dict(zip(
            (f"C{i}" for i in range(1, 11)), (0.03, 0.03, 0.03, 0.02, 0.02, 0.02, 0.25, 0.25, 0.20, 0.15), strict=True,
        )))
        self.assertEqual(tuple({key: cp[key] for key in ("id", "name", "weight")} for cp in checkpoints), CHECKPOINTS)
        for cp in checkpoints:
            self.assertEqual(cp["type"], "objective")
            self.assertTrue(cp["criterion"].strip())
        self.assertEqual(math.fsum(rubric["weights"].values()), rubric["total_weight"])
        self.assertEqual(rubric["total_weight"], 1.0)
        self.assertEqual(max(rubric["weights"].values()), rubric["max_single_weight"])
        self.assertEqual(rubric["max_single_weight"], 0.25)
        self.assertLessEqual(rubric["max_single_weight"], 0.30)
        test = (ROOT / "tests" / "test.sh").read_text(encoding="utf-8")
        cleanup = test.index("rm -f")
        grader = test.index("exec python3 /tests/grade.py")
        for extension in ("png", "jpg", "jpeg"):
            self.assertIn(f"/logs/agent/browser/*.{extension}", test[cleanup:grader])
