import ast
import hashlib
import html
import inspect
import json
import re

from cluster_fixture import ROOT, PROTECTED, ClusterTestCase
import common
import grade


FROZEN = {
    "instruction.md": "155d1331d53a63989944ae668933147c5d00dcfcc0dac24b9ace2b8a9697b1ae",
    "proposal.md": "843ad862a2f5f8809a0133c5f89ba83747f1d82abfa84e334ecc6bed449a2b43",
    "task.toml": "2cef16932e5672c02a28461a756001a2ead8e1dda94ce2b339072830b0090eae",
    ".gitignore": "9fd66c4c3b197e8fce4641fc961dd11acdf05296372233e7cb8384e66dc13d68",
}


class QualityComplianceTests(ClusterTestCase):
    def test_frozen_hashes(self):
        for name, digest in FROZEN.items():
            with self.subTest(file=name):
                data = (ROOT / name).read_bytes()
                # Git can materialize the same committed bytes with CRLF on Windows.
                self.assertEqual(hashlib.sha256(data.replace(b"\r\n", b"\n")).hexdigest(), digest)

    def test_linear_grader_ast(self):
        tree = ast.parse(inspect.getsource(grade))
        nodes = list(ast.walk(tree))
        self.assertGreaterEqual(sum(isinstance(n, ast.Assert) for n in nodes), 20)
        self.assertFalse(any(isinstance(n, ast.Pow) or isinstance(n, ast.Call) and
                             isinstance(n.func, (ast.Name, ast.Attribute)) and
                             getattr(n.func, "id", getattr(n.func, "attr", "")) == "pow" for n in nodes))
        for handler in (n for n in nodes if isinstance(n, ast.ExceptHandler)):
            self.assertFalse(any(isinstance(n, ast.Return) for n in ast.walk(handler)))
        checks = {n.name for n in tree.body if isinstance(n, ast.FunctionDef) and n.name.startswith("check_c")}
        self.assertEqual(len(checks), 14)
        for function in (n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name in checks):
            self.assertFalse(any(isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id in checks
                                 for n in ast.walk(function)))
        reward = [n for n in nodes if isinstance(n, ast.Assign) and
                  any(isinstance(t, ast.Name) and t.id == "reward" for t in n.targets)]
        self.assertEqual(len(reward), 1)
        names = {n.func.id for n in ast.walk(reward[0]) if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)}
        self.assertEqual(names, {"round", "sum"})

    def test_rubric_thresholds_weights_and_public_disclosure(self):
        rubric = json.loads((ROOT / "rubric.json").read_text(encoding="utf-8"))
        truth = json.loads(self.truth.read_text(encoding="utf-8"))
        self.assertEqual(rubric["version"], "0.8.0")
        self.assertEqual(truth["task_version"], rubric["version"])
        self.assertEqual(rubric["weights"], grade.DEFAULT_WEIGHTS)
        self.assertEqual(rubric["thresholds"], grade.DEFAULT_THRESHOLDS)
        self.assertEqual(truth["scoring"], {"weights": grade.DEFAULT_WEIGHTS, "thresholds": grade.DEFAULT_THRESHOLDS})
        self.assertEqual({cp["id"]: cp["weight"] for cp in rubric["checkpoints"]}, grade.DEFAULT_WEIGHTS)
        self.assertAlmostEqual(sum(rubric["weights"].values()), 1.0)
        self.assertEqual(max(rubric["weights"].values()), .18)

        rack = self.rack.get("/api/cluster").json()
        finops = self.finops.get("/api/finops/ledger").json()
        self.assertEqual(rack["acceptance_targets"], finops["acceptance_targets"])
        self.assertEqual(rack["tariff"], finops["tariff"])
        self.assertEqual(rack["tariff"], common.TARIFF)
        pages = [html.unescape(self.rack.get("/").text), html.unescape(self.finops.get("/").text)]
        documents = [(ROOT / path).read_text(encoding="utf-8") for path in (
            "README.md", "verifier-checkpoints.md", "environment/workspace_init/README.md",
            "environment/workspace_init/docs/cluster_capacity_policy.md",
            "environment/workspace_init/docs/delivery_schema.md",
        )]
        for checkpoint in rubric["checkpoints"][9:]:
            cid = checkpoint["id"]
            target = {key: checkpoint[key] for key in ("metric", "operator", "threshold", "unit")}
            self.assertEqual(rack["acceptance_targets"]["optimization"][cid], target)
            disclosure = f"{target['metric']} {target['operator']} {target['threshold']:,.2f}"
            for source in (*pages, *documents):
                self.assertIn(disclosure, source)
        for source in (*pages, *documents):
            for text in ("PROD-ONLINE-INFERENCE", "SHARED-AUTO-BU-*", "LOCKED", "138,000", "$6,200",
                         "$3,800", "$2,400", "$600", "$900", "$1,100", "$700", "$400", "$500", "$4,000"):
                self.assertIn(text, source)
            for private in ("0.009", "0.060", "AFF[", "R5 Bay 3"):
                self.assertNotIn(private, source)

    def test_exact_verifier_header_and_checkpoint_function_links(self):
        doc = (ROOT / "verifier-checkpoints.md").read_text(encoding="utf-8")
        expected = "| 编号 | 要求（题面原句） | 类型 | Checkpoint | 权重 | 证据 | 判定标准 | 验证实现 | 失败扣分 | 独立性 | 覆盖状态 |"
        self.assertIn(expected, doc.splitlines())
        rows = [line.split("|")[1:-1] for line in doc.splitlines() if re.match(r"^\| C\d+ \|", line)]
        self.assertEqual(len(rows), 14)
        functions = {n.name: n for n in ast.parse(inspect.getsource(grade)).body if isinstance(n, ast.FunctionDef)}
        for row, (cid, check) in zip(rows, (grade.BASE_CHECKS | grade.PERFORMANCE_CHECKS).items()):
            self.assertEqual(len(row), 11)
            self.assertEqual(row[0].strip(), cid)
            self.assertEqual(float(row[4]), grade.DEFAULT_WEIGHTS[cid])
            self.assertEqual(float(row[8]), -grade.DEFAULT_WEIGHTS[cid])
            node = functions[check.__name__]
            actual = f"[tests/grade.py:{node.lineno}-{node.end_lineno}](tests/grade.py#L{node.lineno}-L{node.end_lineno})"
            self.assertEqual(row[7].strip(), actual)

    def test_docker_and_credential_checks(self):
        image = (ROOT / "environment/Dockerfile").read_text(encoding="utf-8")
        for line in ("ARG DEBIAN_MIRROR=https://mirrors.tuna.tsinghua.edu.cn",
                     "ARG PIP_INDEX_URL=https://pypi.tuna.tsinghua.edu.cn/simple",
                     "ARG PLAYWRIGHT_DOWNLOAD_HOST=https://cdn.npmmirror.com/",
                     "chmod 700 /opt/services /opt/services/engine /var/lib/cluster-ops",
                     'CMD ["sleep", "infinity"]', "gcc -O2 -Wall -Wextra -s"):
            self.assertIn(line, image)
        forbidden = {"PORTAL_PASS", "PASSWORD", "API_KEY", "SECRET", "PASS"}
        for directory in ("environment/services", "solution"):
            for source in (ROOT / directory).glob("*.py"):
                for node in ast.walk(ast.parse(source.read_text(encoding="utf-8"))):
                    if isinstance(node, ast.Assign) and isinstance(node.value, ast.Constant) and isinstance(node.value.value, str):
                        self.assertFalse(any(isinstance(t, ast.Name) and t.id in forbidden for t in node.targets), source)

    def test_tariff_components_and_protected_slots(self):
        a = [
            *PROTECTED,
            dict(rack="R1", bay=0, shift="24H", team="T2", rdma=False, priority_iops=True),
            dict(rack="R5", bay=1, shift="DAY_ONLY", team="T2", rdma=True, priority_iops=False),
            dict(rack="R5", bay=1, shift="NIGHT_ONLY", team="T4", rdma=False, priority_iops=True),
            dict(rack="R4", bay=2, shift="24H", team="SHARED-AUTO-BU-MED", rdma=False, priority_iops=False),
        ]
        report = common.compute_tariff_cost(a)
        self.assertEqual(report["by_team"]["T2"], {
            "team_id": "T2", "bays": 2, "shift_cost_usd": 10000., "rack_surcharge_usd": 950.,
            "rdma_fee_usd": 400., "iops_fee_usd": 500., "cross_zone_egress_usd": 4000.,
            "total_cost_usd": 15850.,
        })
        self.assertEqual(report["by_team"]["T4"]["total_cost_usd"], 3250.)
        raw = self.engine_result({"assignments": a})
        self.assertEqual(raw["monthly_cost_usd"], report["total_monthly_cost_usd"])
        invalid = [*PROTECTED[1:], dict(PROTECTED[0], shift="DAY_ONLY"), dict(PROTECTED[0], shift="NIGHT_ONLY")]
        self.assertFalse(self.engine_result({"assignments": invalid})["r0_intact"])
        self.assertEqual(self.rack.post("/api/allocations", json={"assignments": invalid}).status_code, 400)
