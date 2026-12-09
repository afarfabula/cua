import ast
from hashlib import sha256
import json
from pathlib import Path
import re
from tempfile import TemporaryDirectory
import unittest

from support import ROOT, assets, blank
from catalog import COMPLAINTS, DOCTORS, FEATURES, PATIENTS, PHOTOS, SESSIONS, TRACKS
from grade import CHECKPOINTS, InfraError, L_MAX, T_CARDIO, T_NEURO, T_METAB, T_TOTAL, grade
from engine import public_result, run, violation_names


FROZEN = {
    "instruction.md": "c5b2d7b491b40db2c5a02328a281c2c785786b1e43a8b1ad4780d3370a21a1f8",
    "proposal.md": "f02a25007062cd2657e57b7e0c0dcf8382108ee8fa93ce96572b827148f5fbd8",
    "task.toml": "8828aa77a30de6aa7ce4992d5bae81c621a744904bbde1642961a5119124b9b6",
    "clinic_view_01.png": "2e219feede02981650bf8fdf1008716719487659eb32e9dd9549e66e063d1116",
    "clinic_view_02.png": "3c472d93a801b567a6c2766d6d216e955273fc201070bf1b83163406ab0d9977",
    "clinic_view_03.png": "181a11db6af298d734162465b9217b38cf4b3c5570be7b4b95cb1c23a64cc71c",
    "clinic_view_04.png": "ce81c06cf8aa668688f24e9b33de2b160d5a195f44c1f1bf83fb4fffa25e1d41",
}


class QC(unittest.TestCase):
    def test_frozen_file_hashes(self):
        for name, digest in FROZEN.items():
            with self.subTest(file=name):
                base = ROOT / "environment/services/static/images" if name.endswith(".png") else ROOT
                self.assertEqual(sha256((base / name).read_bytes()).hexdigest(), digest)

    def test_specialty_complaints_do_not_name_predictive_features(self):
        aliases = ("介入", "评估深度", "问答", "耐心", "周转", "速度", "多科", "多学科", "会诊",
                   "复查", "随访", "后续衔接", "五项专长", "历史结算", "结算记录")
        complaints = {note["id"]: note for note in COMPLAINTS}
        for i, track in enumerate(TRACKS, 1):
            with self.subTest(track=track):
                note = complaints[f"MSG-{i:02}"]
                self.assertEqual(note["track"], track)
                self.assertFalse(any(name in note["text"].casefold() for name in (*FEATURES, *aliases)))

    def test_lf_docker_and_shell_contract(self):
        paths = ("environment/Dockerfile", "environment/entrypoint.sh", "environment/reset.sh",
                 "solution/solve.sh", "tests/test.sh")
        for path in paths:
            with self.subTest(file=path):
                payload = (ROOT / path).read_bytes()
                self.assertNotIn(b"\r", payload)
                self.assertTrue(payload.endswith(b"\n"))
        docker = (ROOT / paths[0]).read_text(encoding="utf-8")
        self.assertEqual(docker.count("ARG DEBIAN_MIRROR=http://mirrors.tuna.tsinghua.edu.cn"), 2)
        self.assertEqual(docker.count('sed -i "s|https\\?://deb.debian.org|${DEBIAN_MIRROR}|g" '
                                      '/etc/apt/sources.list.d/debian.sources'), 2)
        for text in (
            "ARG PIP_INDEX_URL=https://pypi.tuna.tsinghua.edu.cn/simple",
            "ARG PLAYWRIGHT_DOWNLOAD_HOST=https://cdn.npmmirror.com/binaries/playwright",
            'pip install --no-cache-dir --retries 5 --timeout 120 --index-url "$PIP_INDEX_URL" '
            "fastapi==0.115.12 uvicorn==0.34.3 pydantic==2.12.0 numpy==1.26.4 playwright==1.50.0",
            'PLAYWRIGHT_DOWNLOAD_HOST="$PLAYWRIGHT_DOWNLOAD_HOST" playwright install --with-deps chromium',
            "chmod -R a+rX /opt/clinic9/browsers",
            'chmod 0750 "$CLINIC_ENGINE"', 'chmod 0400 "$CLINIC_CLEAN_DB"',
            "install -d -m 0700 -o clinicsvc -g clinicsvc /var/lib/clinic9",
            "install -d -m 2770 -o agent -g clinicsvc /workspace/output",
            'install -o clinicsvc -g clinicsvc -m 0600 "$CLINIC_CLEAN_DB" "$CLINIC_DB"',
            "chown -R agent:agent /workspace", "chown agent:clinicsvc /workspace/output",
            "chmod 2770 /workspace/output",
            "chmod 0755 /usr/local/bin/entrypoint.sh", "chmod 0700 /usr/local/bin/reset.sh",
            'ENTRYPOINT ["/usr/local/bin/entrypoint.sh"]', 'CMD ["sleep", "infinity"]',
        ):
            self.assertIn(text, docker)
        self.assertTrue((ROOT / paths[1]).read_text().rstrip().endswith('exec "$@"'))
        self.assertIn("exec python3 /tests/grade.py", (ROOT / paths[4]).read_text())

    def test_no_hardcoded_credentials(self):
        found = []
        for directory in ("environment", "solution", "tests"):
            for path in (ROOT / directory).rglob("*.py"):
                for node in ast.parse(path.read_text(encoding="utf-8")).body:
                    if isinstance(node, ast.Assign):
                        targets = node.targets
                    elif isinstance(node, ast.AnnAssign):
                        targets = [node.target]
                    else:
                        continue
                    for target in targets:
                        if (isinstance(target, ast.Name) and re.search(r"PASSWORD|SECRET|API_KEY", target.id)
                                and isinstance(node.value, ast.Constant) and isinstance(node.value.value, str)):
                            found.append((path.name, target.id))
        self.assertEqual(found, [])

    def test_d11_exact_lines_thresholds_and_additive_ast(self):
        rubric = json.loads((ROOT / "rubric.json").read_text(encoding="utf-8"))
        metadata = {
            "task": "tasks/clinic-triage-scheduling",
            "version": "0.3.0",
            "scoring_method": "linear_additive",
            "aggregation": "linear_additive",
            "subjective_items": "无主观项",
            "total_weight": 1.0,
            "max_single_weight": 0.22,
        }
        self.assertEqual({key: rubric[key] for key in metadata}, metadata)
        self.assertEqual(rubric["thresholds"], {"L_max": L_MAX, "T_cardio": T_CARDIO, "T_neuro": T_NEURO,
                                               "T_metab": T_METAB, "T_total": T_TOTAL})
        self.assertTrue(150 <= T_TOTAL - T_CARDIO - T_NEURO - T_METAB <= 300)
        self.assertEqual(rubric["weights"], {cid: weight for cid, _, weight in CHECKPOINTS})
        self.assertAlmostEqual(sum(rubric["weights"].values()), rubric["total_weight"])
        self.assertAlmostEqual(sum(weight for _, _, weight in CHECKPOINTS[:8]), 0.18)
        self.assertAlmostEqual(sum(weight for _, _, weight in CHECKPOINTS[8:]), 0.82)
        self.assertEqual(max(rubric["weights"].values()), rubric["max_single_weight"])
        instruction = (ROOT / "instruction.md").read_text(encoding="utf-8")
        verifier = (ROOT / "verifier-checkpoints.md").read_text(encoding="utf-8")
        rows = [list(map(str.strip, line.strip("|").split("|"))) for line in verifier.splitlines() if line.startswith("|")]
        self.assertEqual(rows[0], ["ID", "要求（题面原句）", "类型", "Checkpoint", "Weight", "Evidence",
                                   "Passing condition", "Verifier", "Reward delta if failed", "Independence", "覆盖状态"])
        self.assertEqual(len(rows), 14)
        source = (ROOT / "tests/grade.py").read_text(encoding="utf-8")
        tree = ast.parse(source)
        check_lines = {n.name: n.lineno for n in tree.body if isinstance(n, ast.FunctionDef)}
        for row, (cid, name, weight), item in zip(rows[2:], CHECKPOINTS, rubric["checkpoints"], strict=True):
            with self.subTest(checkpoint=cid):
                self.assertEqual(len(row), 11)
                self.assertEqual((row[0], row[3], float(row[4]), float(row[8])), (cid, name, weight, -weight))
                self.assertTrue(row[1])
                self.assertIn(row[1], instruction)
                self.assertEqual(row[2], "客观")
                self.assertEqual(row[7], f"[check](./tests/grade.py#L{check_lines[name]})")
                self.assertEqual(item, {"id": cid, "name": name, "weight": weight, "evidence": row[5],
                                        "passing_condition": row[6], "verifier": row[7]})
        for key, value in zip(("C8", "C9", "C10", "C11", "C12"), rubric["thresholds"].values()):
            self.assertIn(str(value), next(row[6] for row in rows[2:] if row[0] == key))
        self.assertGreaterEqual(sum(isinstance(n, ast.Assert) for n in ast.walk(tree)), 20)
        self.assertFalse(any(isinstance(n, ast.Pow) for n in ast.walk(tree)))
        self.assertFalse(any(isinstance(n, ast.Return) for e in ast.walk(tree) if isinstance(e, ast.ExceptHandler)
                             for n in ast.walk(e)))
        self.assertIn("round(sum(weight * passed for", source)

    def test_roster_and_cross_source_safety(self):
        self.assertEqual([d["room_no"] for d in DOCTORS], ["308", "302", "401", "405", "502", "506"])
        self.assertEqual(sum(s["session_cap"] for s in SESSIONS) - 1, 24)
        self.assertEqual(sum(p["fragile_mobility"] for p in PATIENTS), 4)
        self.assertTrue(all(4 <= p["cohort_size"] <= 8 and 50 <= p["consult_mins"] <= 80 for p in PATIENTS))
        self.assertTrue(all(150 <= s["base_minutes"] <= 180 for s in SESSIONS))
        self.assertEqual([p["room_no"] for p in PHOTOS], ["302", "308", "405", "502"])
        for p in PHOTOS:
            self.assertEqual(p["alt"], f'诊室 {p["room_no"]} 候诊区巡检实拍')
            self.assertEqual(set(p), {"room_no", "url", "alt"})
        _, executable, _ = assets()
        for group, unsafe, bit in (("P01", "D2_AM", 4), ("P04", "D4_AM", 4),
                                   ("P14", "D3_AM", 8), ("P13", "D6_PM", 8)):
            with self.subTest(group=group, session=unsafe):
                replay = run(final={group: unsafe}, mode="archive", executable=executable)
                self.assertEqual(replay["violations"], bit)
                self.assertEqual(violation_names(replay), ["VISUAL_ACCESS" if bit == 4 else "HANDOVER_RESTRICTION"])
                self.assertEqual(public_result(replay)["hard_violations"], [])
                self.assertEqual(public_result(dict(replay, violations=63))["hard_violations"],
                                 ["COVERAGE", "SESSION_CAPACITY", "WAVE1_LOCK", "TICKET_ACTION"])

    def test_replay_deterministic_and_infra_errors_are_explicit(self):
        with TemporaryDirectory() as directory:
            live, clean, output, engine = blank(Path(directory))
            self.assertEqual(run(executable=engine), run(executable=engine))
            with self.assertRaises(InfraError):
                grade(live.with_name("missing.db"), clean, output, executable=engine)
            with self.assertRaises(InfraError):
                grade(live, clean, output, executable=engine.with_name("missing-engine"))

    def test_agent_documentation_no_numeric_thresholds_and_workflow(self):
        doc = (ROOT / "environment/workspace_init/README.md").read_text(encoding="utf-8")
        for path in (":8081", ":8082", ":8083", "triage_schedule.csv", "clinic_summary.json", "严格线性加总",
                     "/api/desk/history", "/api/his/simulate", "/api/audit/export"):
            self.assertIn(path, doc)
        for forbidden in (str(L_MAX), str(T_CARDIO), str(T_NEURO), str(T_METAB), str(T_TOTAL),
                          "V_star", "V_naive", "is_crowded"):
            self.assertNotIn(forbidden, doc)


if __name__ == "__main__":
    unittest.main()
