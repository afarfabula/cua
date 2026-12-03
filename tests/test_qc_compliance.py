import ast
import concurrent.futures
import json
import math
import re
import shutil
import sqlite3
import subprocess
import time
import unittest
import urllib.error
from contextlib import closing

from test_support import ENGINE, ROOT, SERVICE_PATH, Stack, compile_engine
from test_calibration import (
    BUDGET, CHECKPOINT_IDS, CLAIM, FEES, FINANCE, HEATMAP, REVISIONS, STATE,
    engine, finish_bidding, greedy_policy,
)
from solve import Planner, history_positions, infer_budget, policy_mismatches
import grade

SESSION = "/api/session/status"
HISTORY = "/api/bidding/history"
IDS = {grade.cid(e): e for e in range(31)}
FULL = (1 << 31) - 1


def setUpModule():
    compile_engine()


def session_row(stack):
    with closing(sqlite3.connect(stack.db)) as conn:
        conn.row_factory = sqlite3.Row
        return dict(conn.execute("SELECT * FROM session_state").fetchone())


def captured(occupied, edge):
    next_mask = occupied | (1 << edge)
    return [b for b, box in enumerate(grade.BOX) if occupied & box != box and next_mask & box == box]


def replay_current(moves):
    occupied = grade.INIT
    profit = rival_spent = 0
    for edge in moves:
        if occupied & (1 << edge):
            return None
        blocks = captured(occupied, edge)
        occupied |= 1 << edge
        profit += sum(grade.VALUES[b] for b in blocks) - grade.DEPOSITS[edge]
        if not blocks:
            while occupied != FULL:
                rival, = engine("rival", occupied, rival_spent)
                if rival < 0:
                    break
                rival_spent += grade.DEPOSITS[rival]
                blocks = captured(occupied, rival)
                occupied |= 1 << rival
                if not blocks:
                    break
    return profit if occupied == FULL else None


class QC(unittest.TestCase):
    def assert_http_error(self, stack, code, port, path, data=None):
        with self.assertRaises(urllib.error.HTTPError) as raised:
            stack.request(port, path, data)
        with raised.exception as error:
            self.assertEqual(error.code, code)
            body = json.load(error)
        if code != 401:
            self.assertTrue(body["detail"])
            self.assertEqual(body["window"]["closed"], code == 410)
        return body

    def test_http_conflicts_and_schema(self):
        with Stack() as stack:
            before = stack.request(0, HEATMAP, raw=True)
            state = stack.request(1, STATE)
            open_edge = next(corridor["corridor_id"] for corridor in state["corridors"] if corridor["status"] == "OPEN")
            self.assertEqual(set(state), {"corridors", "blocks", "turn", "regional_summary", "revision", "window"})
            for corridor in state["corridors"]:
                self.assertEqual(set(corridor), {"corridor_id", "status", "owner", "adjacent_blocks"})
            for block in state["blocks"]:
                self.assertEqual(set(block), {"block_id", "owner"})
            sensitive = ("V_star", "optimal_net_profit_cny", "RIVAL_BUDGET", "rival_budget_cap", "rival_deposit_spent",
                         "双方净收益之差", "内部编号从小到大")
            readme = (ROOT / "environment/workspace_init/README.md").read_text(encoding="utf-8")
            self.assertNotRegex(readme, r"(?m)^curl[^\n]*(?:/revisions|/fee-adjustments)")
            for public in (readme, json.dumps(state, ensure_ascii=False)):
                for field in sensitive:
                    self.assertNotIn(field, public)
            for port in range(3):
                schema = stack.request(port, "/openapi.json")
                self.assertIn(CLAIM, schema["paths"])
                self.assertEqual(REVISIONS in schema["paths"], port == 0)
                self.assertEqual(FEES in schema["paths"], port == 2)
                for field in (*sensitive, "block_values", "valuation"):
                    self.assertNotIn(field, json.dumps(schema, ensure_ascii=False))
            def claim():
                status = 200
                try:
                    stack.request(1, CLAIM, {"corridor_id": open_edge})
                except urllib.error.HTTPError as error:
                    with error:
                        self.assertEqual(json.load(error)["window"]["invalid_strikes_remaining"], 2)
                        status = error.code
                return status
            with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
                results = list(pool.map(lambda _: claim(), range(2)))
            self.assertEqual(sorted(results), [200, 409])
            self.assertEqual(session_row(stack)["invalid_strikes"], 1)
            self.assertEqual(before, stack.request(0, HEATMAP, raw=True))
            report = stack.grade()
            self.assertEqual(report["checkpoint_pass"], {key: key == "C1" for key in CHECKPOINT_IDS})
            self.assertEqual(report["reward"], 0.03)

    def test_history_replay_and_non_leak(self):
        raw_history = json.loads((SERVICE_PATH / "history.json").read_text(encoding="utf-8"))
        self.assertEqual([q["quarter"] for q in raw_history], ["M-5", "M-4", "M-3", "M-2", "M-1"])
        with Stack() as stack:
            history = stack.request(1, HISTORY)
            self.assertEqual(history[0]["window"]["stage"], 2)
            self.assertEqual([{k: v for k, v in q.items() if k != "window"} for q in history], raw_history)
            self.assertEqual([q["quarter"] for q in stack.request(2, "/api/finance/bidding-history")],
                             [q["quarter"] for q in history])

        initials, values_seen, deposits_seen = {grade.INIT}, {tuple(grade.VALUES)}, {tuple(grade.DEPOSITS)}
        skipped_captures = other_noncaptures = pass_quarters = 0
        greedy_mismatches = [0, 0]
        sequences, totals, upper_bounds, records = set(), [], [], []
        for quarter in raw_history:
            with self.subTest(quarter=quarter["quarter"]):
                self.assertEqual(set(quarter), {"quarter", "initial_occupied", "block_values", "corridor_deposits",
                                                "claims", "review_note"})
                self.assertTrue(quarter["review_note"])
                self.assertNotRegex(quarter["review_note"], r"\d|V_star|RIVAL_BUDGET|收益之差|授信|预算|额度|上限")
                self.assertIn("H_1_0", quarter["initial_occupied"])
                self.assertEqual(len(set(quarter["initial_occupied"])), len(quarter["initial_occupied"]))
                initial, values, deposits, decisions, spent = record = history_positions(quarter)
                records.append(record)
                self.assertFalse(any(initial & box == box for box in grade.BOX))
                self.assertNotIn(initial, initials)
                self.assertNotIn(tuple(values), values_seen)
                self.assertNotIn(tuple(deposits), deposits_seen)
                initials.add(initial)
                values_seen.add(tuple(values))
                deposits_seen.add(tuple(deposits))
                self.assertTrue(all(15 <= amount <= 65 and amount % 5 == 0 for amount in deposits))
                self.assertTrue(all(value % 5 == 0 for value in values))
                self.assertGreaterEqual(spent, BUDGET - 15)
                totals.append(spent)
                mask, ours, assigned = initial, [], []
                for move in quarter["claims"]:
                    self.assertEqual(set(move), {"corridor_id", "owner", "deposit_cny", "captured"})
                    edge = IDS[move["corridor_id"]]
                    blocks = captured(mask, edge)
                    self.assertEqual(move["captured"], list(map(grade.bid, blocks)))
                    assigned.extend(blocks)
                    if move["owner"] == "OUR":
                        ours.append(edge)
                    mask |= 1 << edge
                self.assertEqual(mask, FULL)
                self.assertEqual(sorted(assigned), list(range(12)))
                pass_quarters += any(
                    first["owner"] == second["owner"] == "OUR" and not first["captured"]
                    for first, second in zip(quarter["claims"], quarter["claims"][1:])
                )
                self.assertNotIn(tuple(ours), sequences)
                sequences.add(tuple(ours))
                profit = replay_current(ours)
                self.assertTrue(profit is None or profit <= 120, profit)
                planner = Planner(initial, values, deposits, BUDGET)
                greedy_policies = (greedy_policy(planner), greedy_policy(planner, by_value=True))
                for mask, spent_before, observed in decisions:
                    predicted, = engine("rival", mask, spent_before, values=values, deposits=deposits)
                    self.assertEqual(predicted, observed)
                    open_edges = [e for e in range(31) if not mask & (1 << e)]
                    for i, choose in enumerate(greedy_policies):
                        move = choose(planner.compress(mask), planner.remaining(spent_before))
                        greedy_mismatches[i] += (planner.free[move] if move >= 0 else -1) != observed
                    if observed == -1:
                        cheapest = min(deposits[e] for e in open_edges)
                        self.assertGreater(spent_before + cheapest, BUDGET)
                        upper_bounds.append(spent_before + cheapest - 5)
                    elif not captured(mask, observed):
                        if any(spent_before + deposits[e] <= BUDGET
                               and sum(values[b] for b in captured(mask, e)) > deposits[e] for e in open_edges):
                            skipped_captures += 1
                        elif not any(spent_before + deposits[e] <= BUDGET and captured(mask, e) for e in open_edges):
                            other_noncaptures += 1
        self.assertGreaterEqual(pass_quarters, 2)
        self.assertEqual(max(totals), BUDGET)
        self.assertGreaterEqual(min(upper_bounds), BUDGET + 5)
        # Each skipped profitable capture contradicts every affordable-capture-first policy.
        self.assertGreaterEqual(skipped_captures, 6)
        self.assertGreaterEqual(other_noncaptures, 2)
        self.assertGreaterEqual(min(greedy_mismatches), 6)
        self.assertEqual(infer_budget(raw_history), BUDGET)
        self.assertEqual([policy_mismatches(record, BUDGET) for record in records], [0] * 5)
        self.assertGreaterEqual(sum(policy_mismatches(record, None) for record in records), 15)
        for cap in (BUDGET - 5, BUDGET + 5):
            self.assertGreaterEqual(sum(policy_mismatches(record, cap) for record in records), 5)

    def test_revision_bulletin(self):
        with Stack(auto_login=False) as stack:
            self.assert_http_error(stack, 401, 0, REVISIONS)
            self.assert_http_error(stack, 401, 2, FEES)
            self.assertEqual(session_row(stack)["stage1_ops"], 0)
            self.assertIsNone(session_row(stack)["stage1_started_at"])
            stack.login()
            page = stack.request(0, "/", raw=True).decode("utf-8")
            self.assertIn("本季街区抽佣修订公告", page)
            self.assertIn('<tbody id="revision-rows">', page)
            self.assertIn(REVISIONS, page)
            bulletin = stack.request(0, REVISIONS)
            self.assertEqual(bulletin["window"]["ops_remaining"], 14)
            self.assertEqual(bulletin["effective_note"],
                             "本台公示本季街区抽佣修订；通道保证金补贴与调价请核对结算与协议台（8083）本季财务费用公告。")
            page = stack.request(2, "/", raw=True).decode("utf-8")
            self.assertIn("本季通道保证金财务调整公告", page)
            self.assertIn('<tbody id="fee-adjustment-rows">', page)
            self.assertIn(FEES, page)
            adjustments = stack.request(2, FEES)
            self.assertFalse(adjustments["window"]["started"])
            self.assertGreater(adjustments["window"]["total_remaining_sec"], 0)
            self.assertIsNone(session_row(stack)["stage3_started_at"])
            self.assertEqual(session_row(stack)["stage1_ops"], 1)
            for payload, key, identifier, field in (
                (bulletin, "block_revisions", "block_id", "commission"),
                (adjustments, "corridor_revisions", "corridor_id", "deposit"),
            ):
                self.assertEqual(set(payload), {key, "effective_note", "window"})
                self.assertTrue(payload["effective_note"])
                self.assertEqual(len(payload[key]), 2)
                for item in payload[key]:
                    self.assertEqual(set(item), {identifier, f"base_{field}_cny", f"effective_{field}_cny", "reason"})
                    self.assertTrue(item["reason"])
                    self.assertNotEqual(item[f"base_{field}_cny"], item[f"effective_{field}_cny"])

    def test_first_request_starts_total_clock_and_health_has_no_side_effects(self):
        clocks = ("session_started_at", "stage1_started_at", "stage2_started_at", "stage3_started_at")
        for port, path in ((0, "/openapi.json"), (1, "/"), (2, SESSION)):
            with self.subTest(port=port, path=path), Stack(auto_login=False) as stack:
                for i in range(3):
                    self.assertTrue(stack.request(i, "/health")["ok"])
                self.assertTrue(all(session_row(stack)[column] is None for column in clocks))
                if path == SESSION:
                    self.assert_http_error(stack, 401, port, path)
                else:
                    self.assertTrue(stack.request(port, path, raw=True))
                started = session_row(stack)
                self.assertIsNotNone(started["session_started_at"])
                self.assertTrue(all(started[column] is None for column in clocks[1:]))
                self.assertTrue(stack.login()["ok"])
                active = session_row(stack)
                self.assertEqual([active[column] for column in clocks], [started[column] for column in clocks])

        with Stack(auto_login=False) as stack:
            self.assertTrue(all(session_row(stack)[column] is None for column in clocks))
            self.assert_http_error(stack, 401, 0, HEATMAP)
            self.assertTrue(stack.login()["ok"])
            initial = session_row(stack)
            self.assertIsNotNone(initial["session_started_at"])
            self.assertTrue(all(initial[column] is None for column in clocks[1:]))
            self.assertFalse(stack.request(0, SESSION)["window"]["started"])
            stack.request(0, HEATMAP, raw=True)
            stack.request(1, HISTORY)
            status = stack.request(2, FINANCE + "status")
            self.assertFalse(status["window"]["started"])
            self.assertFalse(status["finished"])
            self.assertNotIn("net_profit_cny", status)
            active = session_row(stack)
            self.assertEqual(active["session_started_at"], initial["session_started_at"])
            self.assertGreaterEqual(active["stage1_started_at"], active["session_started_at"])
            self.assertGreaterEqual(active["stage2_started_at"], active["session_started_at"])
            self.assertIsNone(active["stage3_started_at"])

    def test_independent_stage_timeouts(self):
        with Stack(DELIVERY_STAGE1_TTL_SEC=".35", DELIVERY_STAGE2_TTL_SEC=".35") as stack:
            stack.request(0, HEATMAP, raw=True)
            time.sleep(.42)
            self.assert_http_error(stack, 410, 0, HEATMAP)
            self.assert_http_error(stack, 410, 0, REVISIONS)
            state = stack.request(1, STATE)
            self.assertFalse(state["window"]["closed"])
            edge = next(c["corridor_id"] for c in state["corridors"] if c["status"] == "OPEN")
            time.sleep(.42)
            self.assert_http_error(stack, 410, 1, CLAIM, {"corridor_id": edge})
            self.assertEqual(session_row(stack)["bidding_locked"], 1)
            self.assertEqual(stack.request(1, STATE)["revision"], 0)
        with Stack(DELIVERY_STAGE3_TTL_SEC=".35") as stack:
            stack.request(2, FINANCE + "status")
            finish_bidding(stack)
            stack.request(2, "/", raw=True)
            self.assertFalse(stack.request(2, FEES)["window"]["started"])
            self.assertIsNone(session_row(stack)["stage3_started_at"])
            status = stack.request(2, FINANCE + "status")
            self.assertTrue(status["window"]["started"])
            self.assertEqual(status["net_profit_cny"], grade.STAR)
            time.sleep(.42)
            for action in ("confirm", "export"):
                self.assert_http_error(stack, 410, 2, FINANCE + action, {})
            self.assertEqual(session_row(stack)["confirm_ops"], 0)
            self.assertEqual(len(stack.request(2, FEES)["corridor_revisions"]), 2)
            self.assertIsInstance(stack.request(0, HEATMAP, raw=True), bytes)

    def test_total_timeout_closes_all_stages(self):
        with Stack(auto_login=False, DELIVERY_TOTAL_TTL_SEC=".35") as stack:
            stack.request(2, "/openapi.json")
            time.sleep(.42)
            self.assertEqual(stack.login()["window"]["total_remaining_sec"], 0)
            self.assert_http_error(stack, 410, 0, HEATMAP)
            self.assert_http_error(stack, 410, 0, REVISIONS)
            self.assert_http_error(stack, 410, 2, FEES)
            self.assert_http_error(stack, 410, 1, CLAIM, {"corridor_id": "H_1_0"})
            self.assert_http_error(stack, 410, 2, FINANCE + "confirm", {})
            self.assert_http_error(stack, 410, 2, FINANCE + "export", {})
            self.assertEqual(session_row(stack)["invalid_strikes"], 0)
            self.assertEqual(stack.login(2)["window"]["total_remaining_sec"], 0)
            for port in range(3):
                self.assertTrue(stack.request(port, "/health")["ok"])
                self.assertTrue(stack.request(port, SESSION)["window"]["closed"])

    def test_analytics_and_bidding_quotas_shared_across_ports(self):
        with Stack() as stack:
            for index in range(15):
                if index % 2:
                    stack.request(0, REVISIONS)
                else:
                    stack.request(index % 3, HEATMAP, raw=True)
                self.assertEqual(stack.request(0, SESSION)["window"]["ops_remaining"], 14 - index)
            self.assert_http_error(stack, 410, 0, HEATMAP)
            self.assert_http_error(stack, 410, 0, REVISIONS)
            self.assertEqual(session_row(stack)["stage1_ops"], 15)
            self.assertEqual(self.assert_http_error(stack, 409, 1, CLAIM, {"corridor_id": "H_1_0"})
                             ["window"]["invalid_strikes_remaining"], 2)
            self.assertEqual(self.assert_http_error(stack, 404, 2, CLAIM, {"corridor_id": "UNKNOWN"})
                             ["window"]["invalid_strikes_remaining"], 1)
            self.assertEqual(self.assert_http_error(stack, 410, 0, CLAIM, {"corridor_id": "H_1_0"})
                             ["window"]["invalid_strikes_remaining"], 0)
            state = stack.request(1, STATE)
            edge = next(c["corridor_id"] for c in state["corridors"] if c["status"] == "OPEN")
            self.assert_http_error(stack, 410, 1, CLAIM, {"corridor_id": edge})
            row = session_row(stack)
            self.assertEqual((row["invalid_strikes"], row["bidding_locked"], state["revision"]), (3, 1, 0))
            self.assertTrue(stack.login()["window"]["closed"])

    def test_settlement_quotas(self):
        with Stack() as stack:
            self.assert_http_error(stack, 409, 2, FINANCE + "confirm", {})
            self.assertIsNone(session_row(stack)["stage3_started_at"])
            finish_bidding(stack)
            self.assertEqual(stack.request(2, FINANCE + "confirm", {})["window"]["ops_remaining"]["confirm"], 0)
            self.assert_http_error(stack, 410, 2, FINANCE + "confirm", {})
            for remaining in (2, 1, 0):
                status = stack.request(2, FINANCE + "export", {})
                self.assertEqual(status["window"]["ops_remaining"]["export"], remaining)
            self.assert_http_error(stack, 410, 2, FINANCE + "export", {})
            row = session_row(stack)
            self.assertEqual((row["confirm_ops"], row["export_ops"]), (2, 3))
            self.assertEqual(stack.grade()["reward"], 1.0)

    def test_checkpoint_independence_and_artifacts(self):
        def assert_only_fails(result, failed):
            self.assertEqual(result["checkpoint_pass"], {key: key != failed for key in CHECKPOINT_IDS})
            self.assertEqual(result["failed_checkpoints"], [failed])
            self.assertEqual(result["reward"], 0.97)

        with Stack() as stack:
            initial = stack.grade()
            self.assertEqual(initial["reward"], 0.0)
            self.assertEqual(initial["checkpoint_pass"], dict.fromkeys(CHECKPOINT_IDS, False))
            (stack.output / "corridor_claims.csv").write_bytes(b"seq,corridor_id,owner,deposit_cny,captured\n")
            (stack.output / "franchise_summary.json").write_bytes(
                b'{"revision": 0, "net_profit_cny": 0, "our_blocks": []}\n'
            )
            self.assertEqual(stack.grade()["checkpoint_pass"], initial["checkpoint_pass"])

        with Stack() as stack:
            stack.solver()
            original = stack.grade()
            self.assertEqual(original["reward"], 1.0)
            self.assertEqual(original["checkpoint_pass"], dict.fromkeys(CHECKPOINT_IDS, True))
            verifier = stack.path / "verifier"
            self.assertEqual((verifier / "reward.txt").read_bytes(), b"1.0000\n")
            for name in ("report.json", "grading.json"):
                data = (verifier / name).read_bytes()
                self.assertEqual(json.loads(data), original)
                self.assertTrue(data.endswith(b"\n"))
                self.assertNotIn(b"\r", data)

            for case, failed, sql in (
                ("unlock", "C1", "UPDATE corridors SET owner='OPEN' WHERE id=4"),
                ("stale_settlement", "C3", "UPDATE settlement SET revision=revision-1"),
                ("missing_settlement", "C3", "DELETE FROM settlement"),
            ):
                with self.subTest(case=case):
                    db = stack.path / f"{case}.db"
                    with closing(sqlite3.connect(stack.db)) as source, closing(sqlite3.connect(db)) as target:
                        source.backup(target)
                        with target:
                            target.execute(sql)
                    assert_only_fails(grade.grade(db, stack.output, ENGINE), failed)

            for failed, name, contents in (
                ("C4", "corridor_claims.csv", b'"unfinished\n'),
                ("C5", "franchise_summary.json", b'{"revision":\n'),
            ):
                with self.subTest(artifact=name):
                    output = stack.path / failed
                    shutil.copytree(stack.output, output)
                    (output / name).write_bytes(contents)
                    assert_only_fails(grade.grade(stack.db, output, ENGINE), failed)

            with self.assertRaises(grade.InfraError):
                grade.grade(stack.db, stack.output, stack.path / "missing-engine")
            missing_db = stack.path / "missing.db"
            with self.assertRaises(grade.InfraError):
                grade.grade(missing_db, stack.output, ENGINE)
            self.assertFalse(missing_db.exists())

    def test_checkpoints(self):
        checklist = (ROOT / "verifier-checkpoints.md").read_text(encoding="utf-8")
        self.assertEqual(checklist.splitlines()[0], "# Verifier Checkpoints (`delivery-ops/grid-franchise-duel` v0.3.0)")
        implementation = (ROOT / "tests/grade.py").read_text(encoding="utf-8")
        tree = ast.parse(implementation)
        functions = {node.name: node for node in tree.body if isinstance(node, ast.FunctionDef)}
        rows = [row for row in checklist.splitlines() if row.startswith("|")]
        self.assertEqual(rows[0], "| 编号 | 要求 | 类型 | 证据 | 判定标准 | 实现方式 | 评分方式 | 覆盖状态 |")
        columns = [[cell.strip() for cell in row.split("|")[1:-1]] for row in rows]
        self.assertTrue(all(row.endswith("|") and len(cells) == 8 for row, cells in zip(rows, columns)))
        self.assertEqual([cells[0] for cells in columns[2:]], list(CHECKPOINT_IDS))
        for cells in columns[2:]:
            function = functions[f"check_{cells[0].lower()}"]
            link = f"tests/grade.py#L{function.lineno}-L{function.end_lineno}"
            self.assertEqual(cells[5], f"[{link}]({link})")
            self.assertTrue(any(isinstance(node, ast.Assert) for node in ast.walk(function)))

        rubric = json.loads((ROOT / "rubric.json").read_text(encoding="utf-8"))
        weights = rubric["weights"]
        expected_weights = dict(zip(CHECKPOINT_IDS, (0.03, 0.03, 0.03, 0.03, 0.03, 0.20, 0.25, 0.25, 0.15)))
        self.assertEqual(weights, expected_weights)
        self.assertEqual(math.fsum(weights.values()), rubric["total_weight"])
        self.assertEqual(rubric["total_weight"], 1.0)
        self.assertEqual(max(weights.values()), rubric["max_single_weight"])
        self.assertLessEqual(rubric["max_single_weight"], 0.30)
        self.assertEqual(rubric["profit_thresholds_cny"], grade.PROFIT_THRESHOLDS)
        self.assertEqual(rubric["formula"], grade.FORMULA)
        self.assertEqual(rubric["version"], grade.TASK_VERSION)
        self.assertEqual(rubric["task_id"], grade.TASK_ID)
        self.assertEqual([item["id"] for item in rubric["checkpoints"]], list(CHECKPOINT_IDS))
        for item, spec in zip(rubric["checkpoints"], grade.CHECKPOINTS, strict=True):
            self.assertEqual({field: item[field] for field in spec}, spec)
            self.assertEqual(item["type"], "objective")
            self.assertTrue(item["criterion"])

        self.assertGreaterEqual(sum(isinstance(node, ast.Assert) for node in ast.walk(tree)), 15)
        for handler in (node for node in ast.walk(tree) if isinstance(node, ast.ExceptHandler)):
            self.assertFalse(any(isinstance(node, ast.Return) for node in ast.walk(handler)), handler.lineno)
        self.assertNotRegex(implementation, r"\b(?:g_hard|hard_gates|EXP|FLOOR)\b|\*\*\s*2\.5\b")

    def test_copy_lf_and_frozen_files(self):
        forbidden = ("dots and " "boxes", "点格" "棋", "双交" "弃子", "三边" "残局", "ch" "ess", "check" "mate")
        suffixes = {".py", ".c", ".sh", ".md", ".json", ".toml", ".conf", ".csv", ".txt", ".log"}
        filenames = {"Dockerfile", ".dockerignore", ".gitattributes", ".gitignore"}
        git_files = subprocess.check_output(["git", "ls-files", "--cached", "--others", "--exclude-standard", "-z"], cwd=ROOT)
        for name in git_files.decode("utf-8").strip("\0").split("\0"):
            path = ROOT / name
            if path.suffix in suffixes or path.name in filenames:
                data = path.read_bytes()
                self.assertNotIn(b"\r", data, str(path))
                if name.startswith("eval-results/"):
                    continue
                self.assertTrue(data.endswith(b"\n"), str(path))
                text = data.decode("utf-8").lower()
                for term in forbidden:
                    self.assertNotIn(term, text, str(path))
                self.assertNotRegex(text, re.compile(r"\?{3,}|\ufffd"), str(path))
        for name in ("instruction.md", "proposal.md"):
            baseline = subprocess.check_output(["git", "show", "HEAD:" + name], cwd=ROOT)
            self.assertEqual((ROOT / name).read_bytes(), baseline)
        frozen_diff = subprocess.check_output(
            ["git", "diff", "HEAD", "--", "instruction.md", "proposal.md",
             "environment", "solution", "eval-results", "tests/test.sh"], cwd=ROOT,
        )
        self.assertEqual(frozen_diff, b"")
        old_task = subprocess.check_output(["git", "show", "HEAD:task.toml"], cwd=ROOT)
        expected_task, count = re.subn(rb'^version = "[^"\n]+"$', b'version = "0.3.0"', old_task, flags=re.MULTILINE)
        self.assertEqual(count, 1)
        self.assertEqual((ROOT / "task.toml").read_bytes(), expected_task)
