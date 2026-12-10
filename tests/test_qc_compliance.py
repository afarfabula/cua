import ast
from hashlib import sha256
import json
from pathlib import Path
import re
import struct
import unittest
from unittest.mock import patch
from urllib.request import urlopen

import numpy as np

from support import ROOT, live_servers, scenario
from catalog import REDLINES, TARGETS
from engine import InfraError, replay
from grade import CHECKPOINTS, T_NEW, T_PHASE12, T_PHASE34, T_TOTAL, T_VET
from model import safe
from proxies import fitted_model, opening_state, scientific_modeler
from recsys10_store import connect


FROZEN = {
    "instruction.md": "1f6e7e2971ca5a88b7c74091f531c0a3fd23b125baca7375b11317b76856c633",
    "proposal.md": "5267929786f12ec4c114aa6c99c616e2fbe28e3b044565dcc0accf15128a613a",
    "task.toml": "9685788d5f7558389a8b571ec9ce324b558d424a0e8071bc245ed08f6fe7fafb",
    ".gitignore": "2d1ea78191777d3fbae54c430c0723d0cbe84e2168719bb0a4207767a721fa51",
    "environment/engine/recsys10_engine.c":
        "196e7e940ac79223e8267d5ebedd1e7b63c2e592c08edd127179577f85be0a62",
    "environment/services/static/images/chart_report_peak.png":
        "02e951fd60615184ff9501ad803ff8298b6ec60bf2b3ef930cbd31463afdd7d9",
    "environment/services/static/images/chart_cohort_interest.png":
        "8b5fb02788fe5d13c0bb1e120ba20348abdf8d48d85954de8c564a670048004d",
}


class ComplianceTests(unittest.TestCase):
    def test_frozen_files(self):
        for name, digest in FROZEN.items():
            self.assertEqual(sha256((ROOT / name).read_bytes()).hexdigest(), digest, name)

    def test_checkpoints_have_exact_weights_verbatim_quotes_and_ast_lines(self):
        rubric = json.loads((ROOT / "rubric.json").read_text(encoding="utf-8"))
        metadata = {
            "task": "tasks/creator-week-recsys",
            "version": "0.4.0",
            "scoring_method": "linear_additive",
            "aggregation": "linear_additive",
            "subjective_items": "无主观项",
            "total_weight": 1.0,
            "max_single_weight": 0.22,
        }
        self.assertEqual({k: rubric[k] for k in metadata}, metadata)
        thresholds = {
            "T_phase12": 63500, "T_phase34": 174000,
            "T_new": 106000, "T_vet": 128000, "T_total": 240000,
        }
        self.assertEqual(rubric["thresholds"], thresholds)
        self.assertEqual({
            "T_phase12": T_PHASE12, "T_phase34": T_PHASE34,
            "T_new": T_NEW, "T_vet": T_VET, "T_total": T_TOTAL,
        }, thresholds)
        self.assertEqual(rubric["redlines"], REDLINES)
        expected_weights = [.02, .02, .01, .03, .01, .01, .02, .06, .20, .20, .20, .22]
        self.assertEqual(rubric["weights"], {k: w for (k, _, _), w in zip(CHECKPOINTS, expected_weights)})
        self.assertEqual([entry["weight"] for entry in rubric["checkpoints"]], expected_weights)
        self.assertEqual(round(sum(expected_weights), 4), 1.0)
        self.assertEqual(max(expected_weights), .22)

        source = (ROOT / "tests" / "grade.py").read_text(encoding="utf-8")
        definitions = {node.name: node.lineno for node in ast.parse(source).body
                       if isinstance(node, ast.FunctionDef)}
        frozen = (ROOT / "instruction.md").read_text(encoding="utf-8")
        checkpoint_doc = (ROOT / "verifier-checkpoints.md").read_text(encoding="utf-8")
        all_rows = [list(map(str.strip, line.strip("|").split("|")))
                    for line in checkpoint_doc.splitlines() if line.startswith("|")]
        self.assertEqual(all_rows[0], [
            "ID", "要求（题面原句）", "类型", "Checkpoint", "Weight", "Evidence",
            "Passing condition", "Verifier", "Reward delta if failed", "Independence", "覆盖状态",
        ])
        rows = all_rows[2:]
        self.assertEqual(len(rows), 12)
        for row, (key, check, weight), entry in zip(rows, CHECKPOINTS, rubric["checkpoints"], strict=True):
            self.assertEqual(len(row), 11)
            self.assertEqual((row[0], row[2], row[3], float(row[4]), float(row[8])),
                             (key, "客观", check.__name__, weight, -weight))
            self.assertTrue(row[1])
            self.assertIn(row[1], frozen)
            expected_verifier = f"[check](./tests/grade.py#L{definitions[check.__name__]})"
            self.assertEqual(row[7], expected_verifier)
            self.assertEqual(entry, {
                "id": key, "name": check.__name__, "weight": weight,
                "evidence": row[5], "passing_condition": row[6], "verifier": row[7],
            })

    def test_public_targets_match_grader(self):
        expected = {
            "phase12_net": 63500, "phase34_net": 174000, "new_cohort_total": 106000,
            "vet_cohort_total": 128000, "total_net_value": 240000,
        }
        self.assertEqual(TARGETS, expected)
        self.assertEqual((T_PHASE12, T_PHASE34, T_NEW, T_VET, T_TOTAL), tuple(expected.values()))
        manual = (ROOT / "environment/workspace_init/README.md").read_text(encoding="utf-8")
        table = re.search(r"^## 生态考核目标线\n(.*?)(?=^## |\Z)", manual, re.MULTILINE | re.DOTALL)
        self.assertIsNotNone(table)
        self.assertIn("生态净分整数分", table[1])
        self.assertEqual({field: int(value) for field, value in re.findall(r"`(\w+)` \| ≥ (\d+) 分 \|", table[1])},
                         expected)
        with scenario() as task, live_servers(task) as (console, _):
            with urlopen(console + "/api/overview", timeout=5) as response:
                self.assertEqual(json.load(response)["targets"], expected)

    def test_hhi_boundary_matches_public_docs_and_settlement(self):
        self.assertEqual(REDLINES["hhi_bp"], 3000)
        self.assertEqual(REDLINES["sum_weight_squares"], 2430)
        manual = (ROOT / "environment/workspace_init/README.md").read_text(encoding="utf-8")
        self.assertIn("EXP-01 至 EXP-18", manual)
        self.assertIn("`hhi_bp` | ≤ 3000", manual)
        self.assertIn("`sum_weight_squares` ≤ 2430", manual)
        for action, expected_hhi, violations in (
            ((32, 0, 14, 11, 33), 3000, 0),
            ((13, 0, 37, 13, 27), 3007, 8),
        ):
            result = replay([action])["days"][0]
            self.assertEqual(result["t1_breakdown"]["hhi_bp"], expected_hhi)
            self.assertEqual(result["redline_violations"], violations)
            projected = fitted_model().step(opening_state(), np.array(action))
            self.assertEqual(projected.squares, sum(w*w for w in action))
            self.assertEqual(projected.hhi_bp, expected_hhi)
            # The safety decision uses the integer squares even if the display reads 3000.
            projected.hhi_bp = 3000
            self.assertEqual(safe(projected), violations == 0)
            self.assertEqual(safe(projected, conservative=True), violations == 0)

    def test_score_is_independent_and_linear(self):
        source = (ROOT / "tests" / "grade.py").read_text(encoding="utf-8")
        tree = ast.parse(source)
        nodes = list(ast.walk(tree))
        self.assertGreaterEqual(sum(isinstance(node, ast.Assert) for node in nodes), 22)
        self.assertFalse(any(isinstance(node, ast.Pow) for node in nodes))
        self.assertFalse(any(isinstance(node, ast.Return)
                             for handler in nodes if isinstance(handler, ast.ExceptHandler)
                             for node in ast.walk(handler)))
        forbidden = {"min", "max", "pow", "allgood", "_gated", "_truth_ok", "AssertionError"}
        self.assertFalse(forbidden & {node.id for node in nodes if isinstance(node, ast.Name)})
        grading = next(node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == "grade")
        self.assertFalse(any(isinstance(node, ast.Try) for node in ast.walk(grading)))
        assignment = next(node for node in grading.body if isinstance(node, ast.Assign)
                          and node.targets[0].id == "reward")
        expected = ast.parse("reward = round(sum(weight * passed for (_, _, weight), passed "
                             "in zip(CHECKPOINTS, passes)), 4)").body[0]
        self.assertEqual(ast.dump(assignment), ast.dump(expected))

    def test_lf_docker_mirrors_no_credentials_and_static_png_sizes(self):
        for directory in ("environment", "solution", "tests"):
            for path in (ROOT / directory).rglob("*"):
                if path.suffix == ".sh" or path.name == "Dockerfile":
                    payload = path.read_bytes()
                    self.assertNotIn(b"\r", payload, str(path))
                    self.assertTrue(payload.endswith(b"\n"), str(path))
                if path.suffix == ".py":
                    tree = ast.parse(path.read_text(encoding="utf-8"))
                    for statement in tree.body:
                        if isinstance(statement, (ast.Assign, ast.AnnAssign)):
                            targets = statement.targets if isinstance(statement, ast.Assign) else [statement.target]
                            for target in targets:
                                if isinstance(target, ast.Name):
                                    self.assertIsNone(re.search(r"PASSWORD|SECRET|API_KEY", target.id))
        docker = (ROOT / "environment" / "Dockerfile").read_text(encoding="utf-8")
        self.assertEqual(docker.count("ARG DEBIAN_MIRROR=http://mirrors.tuna.tsinghua.edu.cn"), 2)
        self.assertEqual(docker.count('sed -i "s|https\\?://deb.debian.org|${DEBIAN_MIRROR}|g" '
                                      '/etc/apt/sources.list.d/debian.sources'), 2)
        for snippet in (
            "ARG PIP_INDEX_URL=https://pypi.tuna.tsinghua.edu.cn/simple",
            "ARG PLAYWRIGHT_DOWNLOAD_HOST=https://cdn.npmmirror.com/binaries/playwright",
            'pip install --no-cache-dir --retries 5 --timeout 120 --index-url "$PIP_INDEX_URL" numpy==2.2.6 playwright==1.50.0',
            'PLAYWRIGHT_DOWNLOAD_HOST="$PLAYWRIGHT_DOWNLOAD_HOST" playwright install --with-deps chromium',
            "chmod -R a+rX /opt/recsys10/browsers",
            "chown -R root:recsys /opt/recsys10/services",
            "chmod -R g=rX,o= /opt/recsys10/services",
            "chmod 2770 /workspace/output",
            'ENTRYPOINT ["/usr/local/bin/entrypoint.sh"]',
            'CMD ["sleep", "infinity"]',
        ):
            self.assertIn(snippet, docker)
        self.assertTrue((ROOT / "environment" / "entrypoint.sh").read_text(encoding="utf-8").rstrip().endswith('exec "$@"'))
        test_sh = (ROOT / "tests" / "test.sh").read_text(encoding="utf-8")
        self.assertIn("/logs/agent/browser/*.png", test_sh)
        self.assertIn("exec python3 /tests/grade.py", test_sh)
        for name in ("chart_report_peak.png", "chart_cohort_interest.png"):
            chart = ROOT / "environment" / "services" / "static" / "images" / name
            header = chart.read_bytes()[:24]
            self.assertEqual(header[:8], b"\x89PNG\r\n\x1a\n")
            self.assertEqual(struct.unpack(">II", header[16:24]), (1000, 600))

    def test_missing_database_and_altered_baseline_are_infrastructure_errors(self):
        with scenario() as task:
            task.db.unlink()
            with self.assertRaisesRegex(InfraError, "missing SQLite database"):
                task.grade()
        with scenario() as task:
            with connect(task.baseline, writable=True) as conn:
                conn.execute("DELETE FROM history WHERE id = 'EXP-01'")
            with self.assertRaisesRegex(InfraError, "altered baseline"):
                task.grade()
        with scenario() as task:
            with connect(task.db, writable=True) as conn:
                conn.execute("DELETE FROM history WHERE id = 'EXP-02'")
            with self.assertRaisesRegex(InfraError, "altered live history"):
                task.grade()

    def test_engine_failure_is_an_infrastructure_error(self):
        with scenario() as task:
            task.settle(scientific_modeler())
            with patch.dict("os.environ", {"RECSYS10_ENGINE": str(Path(task.db.parent, "missing_engine"))}):
                with self.assertRaisesRegex(InfraError, "C99 engine failed"):
                    task.grade()
