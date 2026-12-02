import concurrent.futures
import json
import re
import sqlite3
import subprocess
import time
import unittest
import urllib.error
from contextlib import closing

from test_support import ROOT, SERVICE_PATH, Stack, compile_engine
from test_calibration import CLAIM, FINANCE, HEATMAP, STATE, engine, finish_bidding
from solve import Planner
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
    profit = 0
    for edge in moves:
        if occupied & (1 << edge):
            return None
        blocks = captured(occupied, edge)
        occupied |= 1 << edge
        profit += sum(grade.VALUES[b] for b in blocks) - grade.DEPOSITS[edge]
        if not blocks:
            while occupied != FULL:
                rival, = engine("rival", occupied)
                blocks = captured(occupied, rival)
                occupied |= 1 << rival
                if not blocks:
                    break
    return grade.score(profit) if occupied == FULL else None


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
            for port in range(3):
                schema = stack.request(port, "/openapi.json")
                self.assertIn(CLAIM, schema["paths"])
                for forbidden in ("V_star", "optimal_net_profit_cny", "deposit_cny", "block_values", "valuation", str(grade.STAR)):
                    self.assertNotIn(forbidden, json.dumps(schema))
            def claim():
                try:
                    stack.request(1, CLAIM, {"corridor_id": open_edge})
                    return 200
                except urllib.error.HTTPError as error:
                    with error:
                        self.assertEqual(json.load(error)["window"]["invalid_strikes_remaining"], 2)
                        return error.code
            with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
                results = list(pool.map(lambda _: claim(), range(2)))
            self.assertEqual(sorted(results), [200, 409])
            self.assertEqual(session_row(stack)["invalid_strikes"], 1)
            self.assertEqual(before, stack.request(0, HEATMAP, raw=True))
            self.assertEqual(stack.grade()["reward"], 0)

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
        strict_concessions = 0
        sequences = set()
        for quarter in raw_history:
            with self.subTest(quarter=quarter["quarter"]):
                self.assertEqual(set(quarter), {"quarter", "initial_occupied", "block_values", "corridor_deposits", "claims"})
                self.assertIn("H_1_0", quarter["initial_occupied"])
                self.assertEqual(len(set(quarter["initial_occupied"])), len(quarter["initial_occupied"]))
                initial = sum(1 << IDS[cid] for cid in quarter["initial_occupied"])
                self.assertFalse(any(initial & box == box for box in grade.BOX))
                values = tuple(quarter["block_values"][grade.bid(b)] for b in range(12))
                deposits = tuple(quarter["corridor_deposits"][grade.cid(e)] for e in range(31))
                self.assertNotIn(initial, initials)
                self.assertNotIn(values, values_seen)
                self.assertNotIn(deposits, deposits_seen)
                initials.add(initial)
                values_seen.add(values)
                deposits_seen.add(deposits)
                weighted = Planner(initial, values, deposits)
                unweighted = Planner(initial, values, [0] * 31)
                occupied, turn = initial, "OUR"
                ours, assigned = [], []
                deposit_evidence, chain_evidence = False, False
                for move in quarter["claims"]:
                    self.assertEqual(set(move), {"corridor_id", "owner", "deposit_cny", "captured"})
                    edge = IDS[move["corridor_id"]]
                    self.assertFalse(occupied & (1 << edge))
                    self.assertEqual(move["owner"], turn)
                    self.assertEqual(move["deposit_cny"], deposits[edge])
                    blocks = captured(occupied, edge)
                    self.assertEqual(move["captured"], list(map(grade.bid, blocks)))
                    assigned.extend(blocks)
                    if turn == "OUR":
                        ours.append(edge)
                    else:
                        rival, = engine("rival", occupied, initial, values, deposits)
                        self.assertEqual(edge, rival)
                        s = weighted.compress(occupied)
                        self.assertEqual(weighted.free[weighted.relative_move(s)], edge)
                        if unweighted.free[unweighted.relative_move(s)] != edge:
                            deposit_evidence = True
                        if len(blocks) == 2:
                            chain_evidence = True
                        if not blocks:
                            options = [j for j in range(len(weighted.free)) if not s & (1 << j) and weighted.gain(s, j)]
                            if options and all(weighted.cost[j] - weighted.gain(s, j) + weighted.relative(s | (1 << j), 0)
                                               > weighted.relative(s, 0) for j in options):
                                chain_evidence = True
                                strict_concessions += 1
                    occupied |= 1 << edge
                    if not blocks:
                        turn = "RIVAL" if turn == "OUR" else "OUR"
                self.assertEqual(occupied, FULL)
                self.assertEqual(sorted(assigned), list(range(12)))
                self.assertTrue(deposit_evidence)
                self.assertTrue(chain_evidence)
                self.assertNotIn(tuple(ours), sequences)
                sequences.add(tuple(ours))
                replay = replay_current(ours)
                self.assertTrue(replay is None or replay <= .30)
        self.assertGreaterEqual(strict_concessions, 2)

    def test_idle_before_login_does_not_start_clocks(self):
        clocks = ("session_started_at", "stage1_started_at", "stage2_started_at", "stage3_started_at")
        with Stack(auto_login=False, DELIVERY_TOTAL_TTL_SEC="1", DELIVERY_STAGE1_TTL_SEC="1",
                   DELIVERY_STAGE2_TTL_SEC="1", DELIVERY_STAGE3_TTL_SEC="1") as stack:
            time.sleep(1.1)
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
            self.assertIsNone(session_row(stack)["stage3_started_at"])
            status = stack.request(2, FINANCE + "status")
            self.assertTrue(status["window"]["started"])
            self.assertEqual(status["net_profit_cny"], grade.STAR)
            time.sleep(.42)
            for action in ("confirm", "export"):
                self.assert_http_error(stack, 410, 2, FINANCE + action, {})
            self.assertEqual(session_row(stack)["confirm_ops"], 0)
            self.assertIsInstance(stack.request(0, HEATMAP, raw=True), bytes)

    def test_total_timeout_closes_all_stages(self):
        with Stack(DELIVERY_TOTAL_TTL_SEC=".35") as stack:
            time.sleep(.42)
            self.assert_http_error(stack, 410, 0, HEATMAP)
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
            for index in range(12):
                stack.request(index % 3, HEATMAP, raw=True)
                self.assertEqual(stack.request(0, SESSION)["window"]["ops_remaining"], 11-index)
            self.assert_http_error(stack, 410, 0, HEATMAP)
            self.assertEqual(session_row(stack)["stage1_ops"], 12)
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

    def test_gates_and_artifacts(self):
        with Stack() as stack:
            initial = stack.grade()
            self.assertFalse(initial["gates"]["G2"])
            self.assertEqual(initial["reward"], 0)
            with closing(sqlite3.connect(stack.db)) as conn, conn:
                conn.execute("UPDATE corridors SET owner='OPEN' WHERE id=4")
            result = stack.grade()
            self.assertFalse(result["gates"]["G1"])
            self.assertEqual(result["reward"], 0)
        with Stack() as stack:
            stack.solver()
            original = stack.grade()
            self.assertTrue(all(original["gates"].values()))
            self.assertEqual((stack.path / "verifier/reward.txt").read_text().strip(), "1.0000")
            self.assertEqual(json.loads((stack.path / "verifier/grading.json").read_text(encoding="utf-8")), original)
            with closing(sqlite3.connect(stack.db)) as conn, conn:
                conn.execute("UPDATE settlement SET revision=revision-1")
            result = stack.grade()
            self.assertFalse(result["gates"]["G3"])
            self.assertEqual(result["reward"], .25)
            with closing(sqlite3.connect(stack.db)) as conn, conn:
                conn.execute("UPDATE settlement SET revision=revision+1")
            (stack.output / "corridor_claims.csv").write_text("invalid", encoding="utf-8")
            result = stack.grade()
            self.assertFalse(result["gates"]["G4"])
            self.assertTrue(result["gates"]["G6"])
            self.assertEqual(result["reward"], .7)
            (stack.output / "franchise_summary.json").write_text("{}", encoding="utf-8")
            result = stack.grade()
            self.assertFalse(result["gates"]["G6"])
            self.assertEqual(result["reward"], .49)

    def test_checkpoints(self):
        checklist = (ROOT / "verifier-checkpoints.md").read_text(encoding="utf-8")
        implementation = (ROOT / "tests/grade.py").read_text(encoding="utf-8").splitlines()
        expected = {"G1": (51, 82, "g1 = ("), "G2": (83, 83, "g2 ="),
                    "G3": (84, 84, "g3 ="), "G4": (86, 93, "g4 = exported == expected"),
                    "G6": (95, 101, "g6 = summary =="), "S": (31, 33, "** EXP")}
        rows = [row for row in checklist.splitlines() if row.startswith("|")]
        for row in rows:
            self.assertEqual(len(row.removeprefix("|").removesuffix("|").split("|")), 8)
        self.assertEqual(len(rows), len(expected) + 2)
        for row in rows[2:]:
            key = row.split("|")[1].strip()
            start, end, marker = expected.pop(key)
            link = f"tests/grade.py#L{start}-L{end}"
            self.assertIn(f"[{link}]({link})", row)
            self.assertIn(marker, "\n".join(implementation[start-1:end]))
        self.assertFalse(expected)

    def test_copy_lf_and_frozen_files(self):
        forbidden = ("dots and boxes", "点格棋", "双交弃子", "三边残局", "chess", "checkmate")
        public = list((ROOT / "environment/workspace_init").rglob("*.md")) + list(SERVICE_PATH.glob("*.py"))
        for path in public:
            text = path.read_text(encoding="utf-8").lower()
            for term in forbidden:
                self.assertNotIn(term, text, str(path))
        for path in public + [ROOT / "environment/seed/render_heatmap.py"]:
            self.assertNotRegex(path.read_text(encoding="utf-8"), re.compile(r"\?{3,}|\ufffd"), str(path))

        suffixes = {".py", ".c", ".sh", ".md", ".json", ".toml", ".conf"}
        filenames = {"Dockerfile", ".dockerignore", ".gitattributes", ".gitignore"}
        git_files = subprocess.check_output(["git", "ls-files", "--cached", "--others", "--exclude-standard", "-z"], cwd=ROOT)
        for name in git_files.decode("utf-8").strip("\0").split("\0"):
            path = ROOT / name
            if path.suffix in suffixes or path.name in filenames:
                data = path.read_bytes()
                self.assertNotIn(b"\r", data, str(path))
                self.assertTrue(data.endswith(b"\n"), str(path))
        for name in ("instruction.md", "proposal.md"):
            baseline = subprocess.check_output(["git", "show", "HEAD:" + name], cwd=ROOT)
            self.assertEqual((ROOT / name).read_bytes(), baseline)
