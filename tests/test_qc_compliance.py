import hashlib
import json
import re
import shlex
import tomllib
import unittest

from harness import ANCHORS, ROOT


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
            r"联动热惩罚|热耦合|阈值|\b0\.9[34]0*\b|\b(?:766707|964536|707784|867378|793966|1023854)\b", re.IGNORECASE,
        )
        self.assertIsNone(spoilers.search(readme))
        weeks = set(re.findall(r"\bWK-\d+\b", readme))
        self.assertTrue({"WK-3", "WK-1"} <= weeks <= {"WK-3", "WK-2", "WK-1"})

    def test_checkpoints_resolve_to_grader_lines(self):
        markdown = (ROOT / "verifier-checkpoints.md").read_text(encoding="utf-8")
        rows = [line for line in markdown.splitlines() if line.startswith("|")]
        self.assertEqual([cell.strip() for cell in rows[0].split("|")[1:-1]],
                         ["编号", "要求", "类型", "证据", "判定标准", "实现方式", "评分方式", "覆盖状态"])
        grader = (ROOT / "tests" / "grade.py").read_text(encoding="utf-8").splitlines()
        assertions = {"G1": '"G1":', "G2": 'gates["G2"]', "G3": 'gates["G3"]',
                      "G4": 'gates["G4"]', "G5": 'gates["G5"]', "S1": "def score("}
        self.assertCountEqual([row.split("|")[1].strip() for row in rows[2:]], assertions.keys())
        for row in rows:
            self.assertEqual(len(row.split("|")[1:-1]), 8)
        for row in rows[2:]:
            links = re.findall(r"\[(tests/grade\.py#L(\d+)-L(\d+))\]\((tests/grade\.py#L\d+-L\d+)\)", row)
            self.assertTrue(links)
            sections = []
            for label, start, end, target in links:
                self.assertEqual(label, target)
                self.assertTrue(1 <= int(start) <= int(end) <= len(grader))
                sections.extend(grader[int(start) - 1:int(end)])
            item = row.split("|")[1].strip()
            self.assertIn(assertions[item], "\n".join(sections))

    def test_metadata_rubric_and_screenshot_cleanup(self):
        task = (ROOT / "task.toml").read_text(encoding="utf-8")
        spec = tomllib.loads(task)
        self.assertEqual(spec["schema_version"], "1.3")
        self.assertEqual(spec["task"]["name"], "smt-ops/bom-kitting-lockin")
        self.assertEqual(spec["task"]["version"], "0.2.2")
        self.assertEqual(spec["environment"]["network_mode"], "public")
        self.assertEqual(re.findall(r"^(?:rock_)?docker_image\s*=.*$", task, flags=re.M), [
            'rock_docker_image = "rock-open-registry-vpc.cn-shanghai.cr.aliyuncs.com/instance/'
            'webide-label-l3-siriser-browserusepublic:4728-237995-v3"',
            'docker_image = "agent-platform-d2-registry-vpc.cn-hongkong.cr.aliyuncs.com/instance/'
            'siriser-browserusepublic:v1-4728_237995_instance"',
        ])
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
        self.assertEqual(rubric["subjective_items"], "无主观项")
        self.assertEqual(rubric["currency_unit"], "CNY cents")
        self.assertEqual(rubric["anchors"], json.loads(ANCHORS.read_text(encoding="utf-8")))
        self.assertEqual(rubric["anchors"], {"C_opt": 766707, "C_naive": 964536, "FLOOR": 0, "EXP": 1.0})
        self.assertEqual(set(rubric["hard_gates"]), {f"G{i}" for i in range(1, 6)})
        test = (ROOT / "tests" / "test.sh").read_text(encoding="utf-8")
        cleanup = test.index("rm -f")
        grader = test.index("exec python3 /tests/grade.py")
        for extension in ("png", "jpg", "jpeg"):
            self.assertIn(f"/logs/agent/browser/*.{extension}", test[cleanup:grader])
