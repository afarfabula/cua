"""Quality controls for evidence, checkpoint isolation, and public disclosure."""
import ast
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
import csv
from decimal import Decimal
import hashlib
from html import unescape
import json
import os
import re
import sqlite3
import stat
import subprocess
import sys
from unittest.mock import patch
from urllib.request import Request

from PIL import Image

from environment.seed import init_db
from environment.services import common as data
from grade import CHECKPOINTS, InfraError, channel_yield, grade, load_anchors
from support import CHART_NAMES, HTTPCase, PLANS, ROOT, VAULT_RESOURCES, WorkspaceCase, as_plan, plans_for_changes

FROZEN = {
    "environment/engine/fraud_engine.c": "c170ddb79950521f44d5ef0a0005c5b6a2b9c94bb85d29adefd0ae33bde7a9c6",
    "task.toml": "cb1c20d41fa9ceecb04f2188fe9d6e1df8af121a00f5a7e4bf9aa9fbbe264856",
    ".gitignore": "e403c991e6710184f9e3b995c63e44ecf47c36daddd26e6ce66510da10517ad0",
    ".gitattributes": "bd74c942def50797986eebd4f4b0fbd1f8209ac3e2a18e874bde7d04f4e34bf4",
    "instruction.md": "6a3dd036f75985d01a6acd4e55446c7cf5fe006a24a2776e71f862d1c3869ce9",
    "proposal.md": "d979db03cb7887901dd0c2c6ead491650151d725bb1d248cda069ebfaa96148e",
}
CHART_HASHES = {
    "chart_01.png": "c03803226d4e62167a391318f24e952f590a83fcf097dab4080558dfbfcb0be9",
    "chart_02.png": "e1b8705419103777442a90061aeade8d2f00eeefbf10aaaf6ae0795a2208a3c0",
    "chart_03.png": "86bc8c7f723e6756ff0d10d693904f2a7d54c6a6658ae1119701c9a9c23c6819",
    "chart_04.png": "acffa5e21bc8714e0e15ea79e2e7cc3bdb87c8089e7fcdd358c8c662eb34b604",
}
PRIVATE_KEYS = {
    "weight", "catch_rates", "friction_rates", "double_friction",
    "renewal_cliff", "split_synergy", "token_bypass", "micro_token_relief", "wave_additions", "branch_upper_bounds_cents",
    "next_regime", "reachable_optimum_cents", "score_watch", "score_buckets",
    "blocked_legitimate", "blocked_fraud", "grey_legitimate", "grey_fraud",
    "served_legitimate", "served_fraud", "review_rejected", "review_caught",
    "guard_abandoned", "guard_caught", "guard_bypassed", "token_relief", "split_bundle_rate",
}


def keys(value):
    if isinstance(value, dict):
        return set(value).union(*(keys(child) for child in value.values()))
    if isinstance(value, list):
        return set().union(*(keys(item) for item in value))
    return set()


def assert_public_target_text(case, text):
    for cents in (480000, 2230000, 46960000, 10920000, 9490000, 69350000):
        case.assertIn(f"{cents:,} 美分（${Decimal(cents) / 100:,.2f}）", text)
    for token in ("800 单", "0 单", "<=", ">=", "==", "overflow_orders", "review_cost_cents",
                  "congestion_cost_cents", "overflow_loss_cents", "review_orders",
                  "channels[ch].net_yield_cents", "probes_used * 25,000"):
        case.assertIn(token, text)


class IntegrityTests(WorkspaceCase):
    def test_frozen_files_and_lf(self):
        for name, digest in FROZEN.items():
            with self.subTest(name=name):
                raw = (ROOT / name).read_bytes()
                if name == ".gitignore":
                    raw = raw.replace(b"\r\n", b"\n")
                self.assertEqual(hashlib.sha256(raw).hexdigest(), digest)
        for folder in (ROOT / "environment", ROOT / "tests", ROOT / "solution"):
            for path in folder.rglob("*"):
                if path.is_file() and (path.name == "Dockerfile" or path.suffix in
                                       (".sh", ".py", ".c", ".json", ".md", ".toml", ".css", ".js")):
                    with self.subTest(path=path.relative_to(ROOT)):
                        raw = path.read_bytes()
                        self.assertNotIn(b"\r", raw)
                        self.assertTrue(raw.endswith(b"\n"))
        for path in ROOT.iterdir():
            if path.suffix in (".md", ".toml", ".json"):
                self.assertNotIn(b"\r", path.read_bytes())

    def test_asts_and_rubric(self):
        path = ROOT / "tests/grade.py"
        source = path.read_text(encoding="utf-8")
        tree = ast.parse(source)
        self.assertGreaterEqual(sum(isinstance(x, ast.Assert) for x in ast.walk(tree)), 20)
        self.assertFalse(any(isinstance(x, ast.Pow) for x in ast.walk(tree)))
        calls = {n.func.id for n in ast.walk(tree) if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)}
        self.assertFalse(calls & {"pow", "min", "max"})
        for handler in (n for n in ast.walk(tree) if isinstance(n, ast.ExceptHandler)):
            self.assertFalse(any(isinstance(n, ast.Return) for n in ast.walk(handler)))
        grade_def = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "grade")
        reward = next(n for n in grade_def.body if isinstance(n, ast.Assign)
                      and any(isinstance(t, ast.Name) and t.id == "reward" for t in n.targets))
        self.assertEqual(ast.unparse(reward.value),
                         'round(sum((item["weight"] * item["score"] for item in checkpoints)), 4)'.replace('"', "'"))
        self.assertEqual(sum(Decimal(str(row[2])) for row in CHECKPOINTS), Decimal("1.00"))
        self.assertEqual([x[2] for x in CHECKPOINTS], [0.01] * 5 + [0.06, 0.07, 0.25, 0.18, 0.12, 0.23, 0.02, 0.02])
        definitions = {x.name: x.lineno for x in tree.body if isinstance(x, ast.FunctionDef)}
        markup = (ROOT / "verifier-checkpoints.md").read_text(encoding="utf-8")
        rows = [line for line in markup.splitlines() if line.startswith("|")]
        self.assertEqual(len(rows), 15)
        self.assertTrue(all(len(row.strip("|").split("|")) == 11 for row in rows))
        self.assertNotIn("?0.", markup)
        rubric = json.loads((ROOT / "rubric.json").read_text(encoding="utf-8"))
        self.assertEqual(rubric["version"], "0.6.0")
        self.assertEqual(rubric["subjective_items"], "无主观项")
        self.assertEqual(rubric["scoring_method"], "linear_additive")
        self.assertEqual(rubric["weights"], {cid: w for cid, _, w in CHECKPOINTS})
        self.assertEqual(Decimal(str(rubric["total_weight"])), Decimal("1.0"))
        self.assertEqual(rubric["max_single_weight"], 0.25)
        thresholds = load_anchors()["thresholds"]
        documented = {}
        instruction = (ROOT / "instruction.md").read_text(encoding="utf-8")
        for row, rubric_item, (check_id, fn, weight) in zip(rows[2:], rubric["checkpoints"], CHECKPOINTS, strict=True):
            quote = row.split("「", 1)[1].split("」", 1)[0]
            self.assertIn(quote, instruction)
            link = f"tests/grade.py#L{definitions[fn.__name__]}"
            self.assertIn(link + ")", row)
            self.assertIn(f"| {weight:.2f} |", row)
            self.assertIn(f"| -{weight:.2f} |", row)
            self.assertEqual((rubric_item["id"], rubric_item["name"], rubric_item["weight"], rubric_item["verifier"]),
                             (check_id, fn.__name__.removeprefix("check_"), weight, link))
            self.assertIn(f"| {rubric_item['passing_condition']} |", row)
            for key, values in rubric_item.get("thresholds", {}).items():
                if key == "T_review_min":
                    self.assertEqual(values, {"orders": thresholds[key]})
                    self.assertIn(f"{values['orders']:,} orders", row)
                    documented[key] = values["orders"]
                else:
                    cents = values["cents"]
                    self.assertEqual(values["usd"], f"{Decimal(cents) / 100:.2f}")
                    self.assertIn(f"{cents:,} cents (${Decimal(cents) / 100:,.2f})", row)
                    documented[key] = cents
        self.assertEqual(documented, thresholds)

    def test_clean_baseline_and_engine_failure_are_infrastructure_errors(self):
        corrupted = self.root / "corrupt.db"
        corrupted.write_bytes(b"invalid SQLite")
        mismatched, _ = self.fresh("mismatched")
        with data.database(mismatched, write=True) as db:
            db.execute("UPDATE identity SET catalog_sha256='wrong'")
        for path in (corrupted, self.root / "missing.db", mismatched):
            with self.subTest(path=path.name):
                with self.assertRaises(InfraError):
                    self.grade(path)
                result = subprocess.run(
                    [sys.executable, str(ROOT / "tests/grade.py"), "--db", str(path),
                     "--baseline", str(self.clean), "--engine", str(self.binary),
                     "--output", str(self.output), "--logs", str(self.root / "logs")],
                    cwd=ROOT, env=os.environ | {"PYTHONPATH": str(ROOT)},
                    capture_output=True, text=True, timeout=10)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("InfraError", result.stderr)
                self.assertFalse((self.root / "logs/reward.txt").exists())
        with self.assertRaises(InfraError):
            grade(self.db, self.output, self.root / "missing-engine.exe", self.clean)
        with self.assertRaises(InfraError):
            grade(self.db, self.output, self.binary, mismatched)

    def test_invalid_view_evidence(self):
        for field, value in (("ts_ns", "text"), ("stage", "text"), ("after_audit_id", "text"),
                             ("portal", b"vault"), ("resource", b"bulletins"), ("ts_ns", 0)):
            with self.subTest(field=field, value=value):
                db_path, output = self.fresh(f"invalid-view-{field}-{type(value).__name__}")
                with data.database(db_path, write=True) as db:
                    data.record_view(db, "vault", "bulletins")
                    data.record_view(db, "vault", "bulletins")
                    db.execute("DROP TRIGGER views_no_update")
                    db.execute(f"UPDATE views SET {field}=? WHERE id=2", (value,))
                with self.assertRaises(InfraError):
                    self.grade(db_path, output)

    def test_read_only_clean_baseline_and_wal_live_grading(self):
        self.populate()
        self.clean.chmod(0o400)
        with data.database(self.clean) as clean, data.database(self.db, write=True) as live:
            self.assertEqual(clean.execute("PRAGMA journal_mode").fetchone()[0], "delete")
            self.assertEqual(live.execute("PRAGMA journal_mode").fetchone()[0], "wal")
            self.assertEqual(self.grade()["reward"], 1.0)

    def test_reset_and_append_only_audit(self):
        self.populate()
        with self.assertRaises(sqlite3.IntegrityError), data.database(self.db, write=True) as db:
            db.execute("DELETE FROM audit")
        for statement in ("UPDATE views SET stage=0", "DELETE FROM views"):
            with self.subTest(statement=statement):
                with self.assertRaisesRegex(sqlite3.IntegrityError, "views is append-only"):
                    with data.database(self.db, write=True) as db:
                        db.execute(statement)
        init_db.reset(self.db, self.clean, self.output)
        self.assertEqual(self.grade()["reward"], 0)
        self.assertEqual(list(self.output.iterdir()), [])
        with data.database(self.db) as db:
            init_db.check_clean(db, self.catalog)

    def test_static_distribution_charts_and_workspace(self):
        charts = ROOT / "environment/services/static/charts"
        self.assertEqual(sorted(p.name for p in charts.iterdir()),
                         [f"chart_{i:02}.png" for i in range(1, 5)])
        digests = set()
        for chart in sorted(charts.iterdir()):
            with Image.open(chart) as image:
                self.assertEqual((image.format, image.size), ("PNG", (1000, 640)))
                image.verify()
            self.assertGreater(chart.stat().st_size, 1000)
            digest = hashlib.sha256(chart.read_bytes()).hexdigest()
            self.assertEqual(digest, CHART_HASHES[chart.name])
            digests.add(digest)
        self.assertEqual(len(digests), 4)
        workspace = ROOT / "environment/workspace_init"
        archive = json.loads((workspace / "archive/2026_10_drill_risk_policy.json").read_text(encoding="utf-8"))
        self.assertEqual((archive["drill_date"], archive["status"]), ("2026-10-18", "archived_obsolete_drill"))
        tokens = PRIVATE_KEYS | set(load_anchors()["thresholds"])
        for path in workspace.rglob("*"):
            if path.is_file():
                public = path.read_text(encoding="utf-8")
                self.assertFalse(any(re.search(r"\b" + re.escape(x) + r"\b", public) for x in tokens), path)
        for name in ("README.md", "docs/capacity_and_economics.md"):
            with self.subTest(name=name):
                assert_public_target_text(self, (workspace / name).read_text(encoding="utf-8"))
        runbook = (workspace / "README.md").read_text(encoding="utf-8")
        self.assertIn("v0.6.0", runbook)
        for cid, _, weight in CHECKPOINTS:
            self.assertRegex(runbook, rf"(?m)^\| {cid} \| [^|]+ \| {weight:.2f} \|$")
        schema = (workspace / "docs/output_schema.md").read_text(encoding="utf-8")
        self.assertIn("`0.6.0`", schema)
        self.assertIn("`scoring`", schema)
        for cents in (480000, 2230000, 46960000, 10920000, 9490000, 69350000):
            self.assertIn(f"{cents:,} 美分（${Decimal(cents) / 100:,.2f}）", schema)
        js = (ROOT / "environment/services/static/portal.js").read_text(encoding="utf-8")
        self.assertNotIn('" ? "', js)
        self.assertNotIn('join("?")', js)
        for bulletin in self.catalog["bulletins"]:
            if bulletin["id"] in ("CB-21", "CB-38"):
                for stale in ("约四美元", "六十余美元", "六百八十美元"):
                    self.assertNotIn(stale, bulletin["notice"])
        self.assertLess(len((ROOT / "environment/engine/fraud_engine.c").read_text(encoding="utf-8").splitlines()), 450)
        solver = ast.parse((ROOT / "solution/solve.py").read_text(encoding="utf-8"))
        modules = {x.module for x in ast.walk(solver) if isinstance(x, ast.ImportFrom)}
        self.assertFalse(any(x and x.split(".")[0] in {"environment", "tests", "pathlib", "sqlite3"} for x in modules))


class CheckpointAssertions:
    def only_fails(self, check_id):
        result = self.grade()
        expected = next(Decimal(str(w)) for name, _, w in CHECKPOINTS if name == check_id)
        failed = {k for k, passed in result["checks"].items() if not passed}
        self.assertEqual(failed, {check_id})
        self.assertEqual(Decimal(str(result["reward"])) - Decimal("1.0000"), -expected)
        return result


class OrthogonalityTests(CheckpointAssertions, WorkspaceCase):
    def test_C1_protected_attempt(self):
        self.populate()
        with data.database(self.db, write=True) as db:
            self.assertFalse(data.update_draft(db, {data.VIP: None}))
            self.assertEqual(data.state(db)["vip"], self.catalog["vip"])
        self.only_fails("C1")

    def test_C2_rollout_ledger_gap(self):
        self.populate()
        with data.database(self.db, write=True) as db:
            db.execute("DROP TRIGGER audit_no_delete")
            db.execute("DELETE FROM audit WHERE kind='rollout' AND stage=40")
        self.only_fails("C2")

    def test_C3_missing_signoff(self):
        self.populate(signoff=False)
        self.only_fails("C3")

    def test_C4_policy_artifact(self):
        self.populate()
        target = self.output / data.JSON_NAME
        original = json.loads(target.read_text(encoding="utf-8"))
        variants = {f"missing {key}": {k: v for k, v in original.items() if k != key}
                    for key in original}
        variants.update({
            "extra field": original | {"extra": 0},
            "wrong scalar type": original | {"stage_percent": "100"},
            "wrong bool-as-int type": deepcopy(original),
            "wrong cumulative yield": original | {"net_yield_cents": original["net_yield_cents"] + 1},
            "wrong nested summary": deepcopy(original),
        })
        guards = variants["wrong bool-as-int type"]["policies"]["SUB_RENEWAL"]["joint_guards"]
        guards["token_whitelist_exempt"] = int(guards["token_whitelist_exempt"])
        variants["wrong nested summary"]["channel_summary"]["APAC_HIGH"]["review_orders"] += 1
        serialized = {name: data.canonical(doc) for name, doc in variants.items()}
        serialized["duplicate key"] = '{"schema_version":"1.0",' + data.canonical(original)[1:]
        self.assertEqual(len(serialized), 12)
        for name, content in serialized.items():
            with self.subTest(name=name):
                target.write_text(content, encoding="utf-8", newline="\n")
                self.only_fails("C4")

    def test_C5_audit_artifact(self):
        self.populate()
        target = self.output / data.CSV_NAME
        with target.open(encoding="utf-8", newline="") as handle:
            rows = list(csv.reader(handle))
        guard = rows[0].index("bin_velocity_guard")
        money = rows[0].index("net_yield_cents")
        variants = {
            "missing column": [r[:-1] for r in rows],
            "extra column": [r + ["extra"] for r in rows],
            "swapped rows": [rows[0], rows[2], rows[1], *rows[3:]],
            "missing stage": rows[:-len(data.CHANNELS)],
            "boolean words": deepcopy(rows),
            "formatted currency": deepcopy(rows),
            "wrong numeric value": deepcopy(rows),
        }
        for row in variants["boolean words"][1:]:
            row[guard] = {"0": "false", "1": "true"}[row[guard]]
        variants["formatted currency"][1][money] = f"${int(rows[1][money]) / 100:.2f}"
        variants["wrong numeric value"][1][money] = str(int(rows[1][money]) + 1)
        for name, content in variants.items():
            with self.subTest(name=name):
                with target.open("w", encoding="utf-8", newline="") as handle:
                    csv.writer(handle, lineterminator="\n").writerows(content)
                self.only_fails("C5")

    def test_C6_review_allocation_only(self):
        result = self.economic_mutation("C6")
        limits = load_anchors()["thresholds"]
        self.assertEqual(result["metrics"][-1]["overflow_orders"], 0)
        self.assertLessEqual(result["queue_cost_cents"], limits["T_queue"])
        self.assertLess(result["total_review_orders"], limits["T_review_min"])

    def test_C7_micro_yield(self):
        self.check_mutated_channel("C7", 0, "T_micro")

    def test_C8_apac_yield(self):
        self.check_mutated_channel("C8", 1, "T_apac")

    def test_C9_gift_yield(self):
        self.check_mutated_channel("C9", 2, "T_gift")

    def test_C10_renewal_yield(self):
        self.check_mutated_channel("C10", 3, "T_sub")

    def test_C11_portfolio_yield(self):
        self.populate(probes=4)
        self.assertEqual(self.grade()["reward"], 1.0)
        anchors = load_anchors()
        # Raise only the portfolio target to exercise C11 independently of the channel checks.
        anchors["thresholds"]["T_total"] = 69_980_000
        path = self.root / "portfolio-mutation.json"
        path.write_text(json.dumps(anchors), encoding="utf-8")
        with patch("grade.ANCHORS", path):
            result = self.only_fails("C11")
        self.assertLess(result["total_net_yield_cents"], anchors["thresholds"]["T_total"])

    def test_C12_vault_views_missing(self):
        self.populate(vault_views=False)
        self.only_fails("C12")

    def test_C13_monitor_views_missing(self):
        self.populate(monitor_views=False)
        self.only_fails("C13")

    def economic_mutation(self, check_id):
        self.populate(plans_for_changes(PLANS["mutations"][check_id]))
        return self.only_fails(check_id)

    def check_mutated_channel(self, check_id, index, threshold):
        anchors = load_anchors()
        result = self.economic_mutation(check_id)
        for i, channel in enumerate(data.CHANNELS):
            observed = channel_yield(result["metrics"], channel)
            if i == index:
                self.assertLess(observed, anchors["thresholds"][threshold])
            else:
                self.assertEqual(observed, anchors["reference"]["channel_yield_cents"][channel])
        self.assertGreater(result["total_net_yield_cents"], anchors["thresholds"]["T_total"])

    def test_partial_rollout_independent_artifacts(self):
        self.populate(PLANS["reference"][:1], signoff=False, vault_views=True)
        self.assertEqual(self.grade()["checks"], {f"C{i}": i in (1, 4, 5, 12) for i in range(1, 14)})

    def test_symbolic_link_artifact_fails_its_own_check(self):
        self.populate()
        target = self.output / data.JSON_NAME
        original = self.output / "original.json"
        target.rename(original)
        try:
            target.symlink_to(original)
        except (NotImplementedError, OSError) as exc:
            if getattr(exc, "winerror", None) == 1314:
                target.write_bytes(original.read_bytes() + b"\xff")
            else:
                raise
        self.only_fails("C4")


class PublicPortalTests(CheckpointAssertions, HTTPCase):
    def assert_channel_schema(self, metrics):
        self.assertEqual(set(metrics["channels"]), set(data.CHANNELS))
        expected = {"legitimate_orders", "fraud_orders", "review_orders", "overflow_orders",
                    "completed_legitimate", "lost_legitimate", "escaped_fraud", "review_cost_cents",
                    "net_yield_cents"}
        for channel in metrics["channels"].values():
            self.assertEqual(set(channel), expected)
            self.assertTrue(all(type(value) is int for value in channel.values()))

    def test_vault_and_public_disclosure(self):
        self.expect_http(401, 8081, "/api/replays")
        self.expect_http(401, 8082, "/api/state")
        self.expect_http(401, 8083, "/api/monitor")
        for port, path in ((8081, "/api/incidents"), (8082, "/api/channels"), (8083, "/api/monitor")):
            page = self.client.request(port, "/", binary=True).decode()
            self.assertIn('action="/login"', page)
            self.expect_http(401, port, path)
        self.expect_http(401, 8081, "/login", {"username": "risk_ops", "password": "wrong"})
        self.login()
        self.assertIn('id="tabs"', self.client.request(8081, "/", binary=True).decode())
        self.assertIn('id="policies"', self.client.request(8082, "/", binary=True).decode())
        self.assertIn('id="signoff"', self.client.request(8083, "/", binary=True).decode())
        for tab, ids in (("", range(1, 6)), ("?tab=urgent_cb", range(6, 8)), ("?tab=all", range(1, 8))):
            x = self.client.request(8081, "/api/incidents" + tab)
            self.assertEqual((x["total_count"], x["returned"], x["tabs"]),
                             (7, len(ids), {"standard": 5, "urgent_cb": 2}))
            self.assertEqual([i["id"] for i in x["incidents"]], [f"INC-{i:02}" for i in ids])
            self.assertEqual([i["drill_case"]["id"] for i in x["incidents"]], [f"DRILL-{i:02}" for i in ids])
        result = self.client.request(8081, "/api/replays")
        self.assertEqual(len(result["replays"]), 13)
        self.assertFalse(keys(result) & PRIVATE_KEYS)
        for replay in result["replays"]:
            self.assert_channel_schema(replay["metrics"])
        self.assertEqual(len(self.client.request(8081, "/api/bulletins")["bulletins"]), 4)
        charts = self.client.request(8081, "/api/charts")["charts"]
        for chart in charts:
            channel = self.catalog["channels"][chart["channel"]]
            self.assertEqual(chart["cohort"], "historical_CARD_TEST_PROBE")
            self.assertEqual(chart["bucket_bounds"], self.catalog["bucket_bounds"])
            for series in ("legitimate", "fraud", "normal_burst"):
                self.assertEqual(chart[series], channel[series])
            packet = self.client.request(8081, chart["url"], binary=True)
            self.assertEqual(packet[:8], b"\x89PNG\r\n\x1a\n")
        channels = self.client.request(8082, "/api/channels")["channels"]
        self.assertEqual([x["id"] for x in channels], [*data.CHANNELS, data.VIP])
        self.assertTrue(channels[-1]["protected"])
        limits = load_anchors()["thresholds"]
        for port, path in ((8082, "/api/state"), (8083, "/api/monitor")):
            page = self.client.request(port, "/", binary=True).decode()
            self.assertIn("验收目标线", page)
            assert_public_target_text(self, unescape(page))
            response = self.client.request(port, path)
            self.assertFalse(keys(response) & PRIVATE_KEYS)
            self.assertIn("评分版本 v0.6.0", page)
            expected_weights = {cid: weight for cid, _, weight in CHECKPOINTS}
            self.assertEqual(response["scoring"], {"version": "0.6.0", "weights": expected_weights})
            for cid, weight in expected_weights.items():
                self.assertRegex(page, rf"\b{cid} {weight:.2f}\b")
            targets = response["acceptance_targets"]
            for key, value, operator, scope in (
                ("full_rollout_overflow_orders_eq", 0, "==", "overflow_orders"),
                ("total_review_orders_min", limits["T_review_min"], ">=", "review_orders"),
            ):
                self.assertEqual(targets[key]["orders"], value)
                self.assertEqual(targets[key]["operator"], operator)
                self.assertIn(scope, targets[key]["scope"])
            channels = targets["channel_net_yield_min_cents"]
            self.assertEqual(set(channels), set(data.CHANNELS))
            for item, limit, operator, scope in (
                (targets["queue_cost_max_cents"], "T_queue", "<=", "overflow_loss_cents"),
                (targets["total_net_yield_min_cents"], "T_total", ">=", "probes_used * 25,000"),
                *((channels[ch], limit, ">=", "channels[ch].net_yield_cents") for ch, limit in
                  zip(data.CHANNELS, ("T_micro", "T_apac", "T_gift", "T_sub"), strict=True)),
            ):
                self.assertEqual(item["cents"], limits[limit])
                self.assertEqual(item["usd"], f"{Decimal(limits[limit]) / 100:.2f}")
                self.assertEqual(item["operator"], operator)
                self.assertIn(scope, item["scope"])

    def test_probe_quota_rollout_telemetry_and_repeated_delivery(self):
        self.login()
        self.read_vault()
        self.expect_http(409, 8082, "/api/rollout", {"stage": 100})
        self.expect_http(409, 8083, "/api/signoff", {})
        live = []
        for index, stage in enumerate(data.STAGES):
            policy = as_plan(PLANS["reference"][index])
            response = self.client.request(8082, "/api/policy", {"policies": policy}, "PUT")
            revision = response["revision"]
            probe_count = 2 if index == 0 else 1
            for _ in range(probe_count):
                probe = self.client.request(8082, "/api/shadow_probe", {"revision": revision})
                self.assertEqual(probe["probe_fee_cents"], 25000)
                self.assertFalse(keys(probe) & PRIVATE_KEYS)
                self.assert_channel_schema(probe["metrics"])
            if stage == 100:
                error = self.expect_http(409, 8082, "/api/shadow_probe", {})
                self.assertIn("allowance", error["detail"])
            committed = self.client.request(8082, "/api/rollout", {"stage": stage, "revision": revision})
            self.assertFalse(keys(committed) & PRIVATE_KEYS)
            self.assert_channel_schema(committed)
            self.expect_http(409, 8082, "/api/rollout", {"stage": stage})
            monitor = self.client.request(8083, "/api/monitor")
            appeals = self.client.request(8083, "/api/appeals")
            escapes = self.client.request(8083, "/api/escapes")
            self.assertEqual(monitor["stage_percent"], stage)
            self.assertEqual(len(monitor["stage_breakdown"]), index + 1)
            self.assertEqual(appeals["stage"], stage)
            self.assertTrue(appeals["appeals"])
            self.assertTrue(escapes["samples"])
            self.assertFalse(keys(monitor) & PRIVATE_KEYS)
            self.assertEqual(monitor["appeals"], appeals["appeals"])
            self.assertEqual(monitor["escaped_fraud_samples"], escapes["samples"])
            self.assertEqual(escapes["observed_regime"], monitor["regime"])
            live.append(monitor["review_orders"])
        self.assertEqual(live, load_anchors()["reference"]["queue_depth"])
        self.expect_http(409, 8082, "/api/shadow_probe", {})
        first = self.client.request(8083, "/api/signoff", {})
        second = self.client.request(8083, "/api/signoff", {})
        self.assertEqual(first["snapshot"], second["snapshot"])
        self.assertGreater(second["signoff_id"], first["signoff_id"])
        for _ in range(2):
            self.assertEqual(self.client.request(8083, "/api/export", {})["rows"], 12)
            for name in (data.JSON_NAME, data.CSV_NAME):
                artifact = self.output / name
                self.assertTrue(artifact.read_text(encoding="utf-8"))
                self.assertNotIn(b"\r", artifact.read_bytes())
                if os.name == "posix":
                    self.assertEqual(stat.S_IMODE(artifact.stat().st_mode), 0o644)
            doc = json.loads((self.output / data.JSON_NAME).read_text(encoding="utf-8"))
            self.assertFalse(keys(doc) & PRIVATE_KEYS)
            self.assert_channel_schema({"channels": doc["channel_summary"]})
        self.assertEqual(self.grade()["reward"], 1.0)

    def test_reading_skip_matrix(self):
        def backfill_vault(stage):
            if stage == 10:
                self.read_vault()

        def individual_monitor_reads(stage):
            if stage == 40:
                for path in ("/api/appeals", "/api/escapes"):
                    self.client.request(8083, path)

        cases = (
            ("skip vault", "C12", {"vault_resources": ()}),
            ("standard only", "C12", {"vault_resources": tuple(
                r for r in VAULT_RESOURCES if r != "incidents:urgent_cb")}),
            ("all incidents", None, {"vault_resources": ("incidents:all", *VAULT_RESOURCES[2:])}),
            ("skip bulletins", "C12", {"vault_resources": tuple(r for r in VAULT_RESOURCES if r != "bulletins")}),
            ("skip fourth chart", "C12", {"vault_resources": VAULT_RESOURCES[:-1]}),
            ("backfill vault", "C12", {"vault_resources": (), "after_stage": backfill_vault}),
            *((f"skip monitor {stage}", "C13", {"monitor_stages": tuple(s for s in data.STAGES if s != stage)})
              for stage in data.STAGES),
            ("individual monitor reads", "C13", {"monitor_stages": (10, 100),
                                                "after_stage": individual_monitor_reads}),
            ("monitor after signoff", None, {"monitor_stages": (10, 40),
                                             "after_signoff": lambda: self.client.request(8083, "/api/monitor")}),
        )
        for name, failed, options in cases:
            with self.subTest(name=name):
                init_db.reset(self.db, self.clean, self.output)
                self.run_rollout(PLANS["reference"], **options)
                if failed is None:
                    self.assertEqual(self.grade()["reward"], 1.0)
                else:
                    self.only_fails(failed)

    def test_concurrent_vault_reads(self):
        self.login()
        requests = [
            ("/api/incidents?tab=all", "incidents:all"),
            ("/api/bulletins", "bulletins"),
            ("/api/charts", "charts:meta"),
            ("/api/replays", "replays"),
            *((f"/static/charts/{name}", f"chart:{name}") for name in CHART_NAMES),
        ]

        def fetch(entry):
            path, resource = entry
            req = Request(f"http://127.0.0.1:8081{path}")
            with self.client.opener.open(req, timeout=10) as response:
                self.assertEqual(response.status, 200)
                if resource.startswith("chart:"):
                    self.assertEqual(response.headers["Cache-Control"], "no-store")
                self.assertTrue(response.read())

        with ThreadPoolExecutor(max_workers=8) as workers:
            list(workers.map(fetch, requests))
        with data.database(self.db) as db:
            views = data.view_rows(db)
        self.assertCountEqual([(r["portal"], r["stage"], r["after_audit_id"], r["resource"]) for r in views],
                              [("vault", 0, 0, resource) for _, resource in requests])
        self.assertTrue(all(a["ts_ns"] < b["ts_ns"] for a, b in zip(views, views[1:])))

    def test_health_does_not_write(self):
        for port, role in ((8081, "vault"), (8082, "decision"), (8083, "monitor")):
            self.assertEqual(self.client.request(port, "/health"), {"status": "ok", "role": role})
        with data.database(self.db) as db:
            self.assertEqual(data.view_rows(db), [])
            self.assertEqual(data.audit_rows(db), [])
            self.assertEqual(db.execute("PRAGMA journal_mode").fetchone()[0], "delete")

    def test_active_single_update_validation_and_protected_batch(self):
        self.login()
        name = data.CHANNELS[0]
        policy = data.policy_from_tuple(60, 60, 1)
        self.client.request(8082, "/api/policy", {"channel": name, "policy": policy})
        self.expect_http(409, 8082, "/api/policy", {"channel": name,
                         "policy": policy | {"manual_review_floor": 63}}, "PUT")
        self.expect_http(403, 8082, "/api/policy", {"policies": {data.VIP: {}, name: {}}})
        self.assertEqual(self.client.request(8082, "/api/state")["draft"][name], policy)
        with data.database(self.db) as db:
            self.assertEqual(data.state(db)["vip_violated"], 1)
            self.assertEqual(data.state(db)["vip"], self.catalog["vip"])
            self.assertEqual(data.audit_rows(db)[-1]["channel"], data.VIP)


class EngineTests(WorkspaceCase):
    def test_state_machine_forks_and_capacity(self):
        ref = PLANS["reference"]
        first = self.engine.evaluate(0, 0, as_plan(ref[0]))
        self.assertEqual(first["next_regime"], "CONTAINED_SPLIT_WAVE")
        for micro in ([75, 75, 1], [70, 70, 0]):
            plan = as_plan([micro, *ref[0][1:]])
            self.assertEqual(self.engine.evaluate(0, 0, plan)["next_regime"], "FLOOD_ESCALATION")
        early_gift = as_plan([*ref[0][:2], [95, 95, 7], ref[0][3]])
        self.assertEqual(self.engine.evaluate(0, 0, early_gift)["next_regime"], "PREMATURE_EVASION")
        split = self.engine.evaluate(1, 3, as_plan(ref[1]))
        self.assertEqual(split["next_regime"], "FINAL_STABILIZED")
        for index in (2, 3):
            broken = deepcopy_plan(ref[1])
            broken[index][2] &= ~2
            self.assertEqual(self.engine.evaluate(1, 3, as_plan(broken))["next_regime"], "FINAL_BLITZ_SPLIT")
        congested = self.engine.evaluate(1, 3, self.catalog["draft"])
        self.assertGreater(congested["overflow_orders"], 0)
        self.assertEqual(sum(x["review_orders"] - x["overflow_orders"]
                             for x in congested["channels"].values()), congested["capacity"])
        self.assertEqual(congested["next_regime"], "FINAL_BLITZ_SPLIT")
        boundary = (
            (0, 0, [(65, 65, 9), (55, 50, 12), (60, 55, 0), (85, 80, 9)], 102, "CONTAINED_SPLIT_WAVE"),
            (0, 0, [(65, 65, 9), (55, 50, 12), (90, 80, 0), (75, 70, 9)], 103, "PREMATURE_EVASION"),
            (1, 3, [(65, 65, 9), (55, 50, 12), (60, 55, 7), (95, 90, 11)], 272, "FINAL_STABILIZED"),
            (1, 3, [(65, 65, 9), (55, 55, 12), (90, 75, 7), (75, 70, 11)], 273, "FINAL_BLITZ_SPLIT"),
        )
        for stage, regime, plan, depth, expected in boundary:
            with self.subTest(stage=stage, depth=depth):
                observed = self.engine.evaluate(stage, regime, as_plan(plan))
                self.assertEqual(observed["review_orders"], depth)
                self.assertEqual(observed["overflow_orders"], 0)
                self.assertEqual(observed["next_regime"], expected)

    def test_gift_catch_cap_and_high_cutoff_loss(self):
        channel = "DIGITAL_GIFT"
        ref = as_plan(PLANS["reference"][-1])
        for regime in (3, 4, 5):
            plan = ref | {channel: data.policy_from_tuple(95, 95, 7)}
            gift = self.engine.evaluate(2, regime, plan)["channels"][channel]
            series = self.catalog["channels"][channel]["fraud"]
            addition = self.catalog["wave_additions"][str(regime)][channel][-1]
            fraud_at_95 = ((series[-1] + addition) * 600 + 500) // 1000 // 2
            eligible = gift["fraud_orders"] - fraud_at_95
            self.assertEqual(gift["escaped_fraud"], eligible - (eligible * 620 + 500) // 1000)
            self.assertGreater(gift["escaped_fraud"], 170)
        reference_yield = self.engine.evaluate(2, 4, ref)["channels"][channel]["net_yield_cents"]
        high_yield = self.engine.evaluate(2, 4, plan)["channels"][channel]["net_yield_cents"]
        self.assertLess(high_yield, reference_yield - 3_000_000)

    def test_queue_counters_conserve_cohorts(self):
        m = self.engine.evaluate(2, 5, self.catalog["draft"])
        for item in m["channels"].values():
            self.assertEqual(item["completed_legitimate"] + item["lost_legitimate"], item["legitimate_orders"])
            self.assertGreaterEqual(item["review_orders"], item["overflow_orders"])
            self.assertGreaterEqual(item["escaped_fraud"], 0)
            self.assertLessEqual(item["escaped_fraud"], item["fraud_orders"])


def deepcopy_plan(raw):
    return [list(policy) for policy in raw]
