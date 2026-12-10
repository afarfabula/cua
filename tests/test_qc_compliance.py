import ast
import hashlib
import json
import re
import time
import tomllib
import unittest
from concurrent.futures import ThreadPoolExecutor

from test_support import (ROOT, CONFIRM, EXPORT, HISTORY, INVENTORY, MAP, PUBLISH, RESERVATIONS, STATE,
                          STATUS, TERMS, clock, finish, in_process, payload, release_all, view_references)
import grade
from hotel_model import (CLOCK, CORP, DEMAND, LONG_SHARE, CANCELLATION, NATIONAL, NO_SHOW, PHYSICAL,
                         REVENUE_TARGETS_FEN, ROOMS, SIGNPOST)
from ledger import CSV_NAME, JSON_NAME, FIELDS, export_files, ledger_rows, summary, transaction, utc_stamp
from solve import load_rules, read_heatmap
from test_calibration import calibrated_plans


STATIC = (((3, 3, 3),) * 3,) * 3
LATE = f"{RESERVATIONS}/LATE-DLX-10/release"


class QualityControl(unittest.TestCase):
    def assert_error(self, response, code):
        self.assertEqual(response.status_code, code, response.text)
        body = response.json()
        self.assertTrue(body["detail"])
        self.assertEqual(body["window"]["closed"], code == 410)
        return body["window"]

    def test_health_read_only_and_all_first_request_paths(self):
        for desk, method, path, code in ((0, "get", MAP, 200), (1, "get", "/openapi.json", 200),
                                         (2, "get", TERMS, 200), (0, "post", "/api/login", 404),
                                         (2, "get", STATUS, 200), (2, "get", "/", 200), (1, "get", "/", 200)):
            with self.subTest(path=path, desk=desk), in_process() as (db, _, *clients):
                untouched = db.read_bytes()
                for client in clients:
                    self.assertEqual(client.get("/health").status_code, 200)
                self.assertEqual(db.read_bytes(), untouched)
                self.assertIsNone(clock(db)["session_started_at"])
                before = time.time()
                self.assertEqual(getattr(clients[desk], method)(path).status_code, code)
                anchor = clock(db)
                self.assertGreaterEqual(anchor["session_started_at"], before)
                self.assertLessEqual(anchor["session_started_at"], time.time())
                self.assertIsNone(anchor["stage2_started_at"])
                self.assertIsNone(anchor["stage3_started_at"])
                for client in clients:
                    self.assertEqual(client.get(STATUS).json()["session_started_at"], anchor["session_started_at"])

    def test_stage_anchors_and_expirations(self):
        with in_process() as (db, _, inventory, pricing, finance):
            self.assertEqual(finance.get("/").status_code, 200)
            self.assertFalse(finance.get(TERMS).json()["window"]["started"])
            self.assert_error(finance.post(CONFIRM), 409)
            self.assert_error(finance.post(EXPORT), 409)
            self.assertIsNone(clock(db)["stage3_started_at"])
            self.assertEqual(clock(db)["confirm_ops"], 0)
            self.assertEqual(clock(db)["export_ops"], 0)
            self.assertEqual(pricing.get("/").status_code, 200)
            for route in (STATE, HISTORY):
                status = pricing.get(route).json()["window"]
                self.assertFalse(status["started"])
                self.assertEqual(status["remaining_sec"], 1800)
            self.assertIsNone(clock(db)["stage2_started_at"])
            self.assert_error(pricing.post(PUBLISH, json={}), 422)
            self.assertIsNone(clock(db)["stage2_started_at"])
            stage2 = None
            for step in range(3):
                before = time.time()
                self.assertEqual(pricing.post(PUBLISH, json=payload(STATIC, step)).status_code, 200)
                if step == 0:
                    stage2 = clock(db)["stage2_started_at"]
                    self.assertGreaterEqual(stage2, before)
                    self.assertLessEqual(stage2, time.time())
                self.assertEqual(clock(db)["stage2_started_at"], stage2)
                if step < 2:
                    self.assertIsNone(clock(db)["stage3_started_at"])
                else:
                    stage3 = clock(db)["stage3_started_at"]
                    self.assertGreaterEqual(stage3, before)
                    self.assertLessEqual(stage3, time.time())
            clock(db, stage3_started_at=time.time() - 601)
            self.assert_error(finance.post(CONFIRM), 410)
            self.assert_error(finance.post(EXPORT), 410)
            self.assert_error(finance.get(TERMS), 410)
            self.assertIn("本窗口已关闭", finance.get("/").text)
            self.assertIn("disabled", finance.get("/").text)
            self.assertEqual(pricing.get(STATE).status_code, 200)

        with in_process() as (db, _, inventory, pricing, finance):
            pricing.get(STATE)
            clock(db, session_started_at=time.time() - 901)
            self.assert_error(inventory.get(RESERVATIONS), 410)
            self.assert_error(inventory.get(INVENTORY), 410)
            self.assert_error(inventory.post(LATE), 410)
            self.assertIn("订单与房态查询窗口已关闭", inventory.get("/").text)
            # More than a full pricing TTL can pass between the initial reads and T-14.
            clock(db, session_started_at=time.time() - 1801)
            self.assertFalse(pricing.get(HISTORY).json()["window"]["started"])
            self.assertFalse(pricing.get(STATE).json()["window"]["started"])
            self.assertIsNone(clock(db)["stage2_started_at"])
            self.assertEqual(pricing.post(PUBLISH, json=payload(STATIC, 0)).status_code, 200)
            clock(db, stage2_started_at=time.time() - 1801)
            self.assert_error(pricing.get(STATE), 410)
            self.assert_error(pricing.get(HISTORY), 410)
            self.assert_error(pricing.post(PUBLISH, json=payload(STATIC, 1)), 410)
            self.assertRegex(pricing.get("/").text, r"<button disabled>发布")
            self.assertEqual(finance.get(TERMS).status_code, 200)

        with in_process() as (db, _, inventory, pricing, finance):
            finance.get(TERMS)
            clock(db, session_started_at=time.time() - 3295)
            status = pricing.get(STATE).json()["window"]
            self.assertTrue(0 < status["remaining_sec"] <= 5)
            self.assertEqual(status["remaining_sec"], status["total_remaining_sec"])
            clock(db, session_started_at=time.time() - 3301)
            for desk, route in ((inventory, RESERVATIONS), (pricing, STATE), (finance, TERMS)):
                self.assertEqual(self.assert_error(desk.get(route), 410)["total_remaining_sec"], 0)

    def test_stage_quotas_and_prerelease_lock(self):
        with in_process() as (db, _, inventory, pricing, finance):
            for used in range(15):
                status = inventory.get((RESERVATIONS, INVENTORY)[used % 2]).json()["window"]
                self.assertEqual(status["quotas_remaining"]["reservation_reads"], 14 - used)
            self.assert_error(inventory.get(RESERVATIONS), 410)
            self.assert_error(inventory.get(INVENTORY), 410)
            page = inventory.get("/").text
            self.assertIn("订单与房态查询窗口已关闭", page)
            self.assertNotIn(CORP, page)
            for _ in range(8):
                self.assert_error(inventory.post(f"{RESERVATIONS}/unlisted/release"), 404)
            self.assert_error(inventory.post(LATE), 410)
            self.assertEqual(clock(db)["release_ops"], 8)
        with in_process() as (db, _, inventory, pricing, finance):
            self.assertEqual(pricing.post(PUBLISH, json=payload(STATIC, 0)).status_code, 200)
            self.assert_error(inventory.post(LATE), 409)
            self.assertEqual(clock(db)["release_ops"], 0)
            self.assertIn("预订单释放已锁定", inventory.get("/").text)
            for step in (1, 2):
                self.assertEqual(pricing.post(PUBLISH, json=payload(STATIC, step)).status_code, 200)
            confirmed_at = None
            for _ in range(2):
                response = finance.post(CONFIRM)
                self.assertEqual(response.status_code, 200)
                stamp = response.json()["summary"]["confirmed_at"]
                self.assertEqual(stamp, confirmed_at or stamp)
                confirmed_at = stamp
            self.assert_error(finance.post(CONFIRM), 410)
            for _ in range(3):
                self.assertEqual(finance.post(EXPORT).json()["files"], [CSV_NAME, JSON_NAME])
            self.assert_error(finance.post(EXPORT), 410)
            self.assertIn("结算操作额度已用完", finance.get("/").text)

    def test_strikes_and_concurrent_irreversible_publish(self):
        with in_process() as (db, _, inventory, pricing, finance):
            original = payload(STATIC, 0)
            with ThreadPoolExecutor(max_workers=2) as pool:
                responses = list(pool.map(lambda _: pricing.post(PUBLISH, json=original), range(2)))
            self.assertEqual(sorted(r.status_code for r in responses), [200, 409])
            self.assertEqual(clock(db)["invalid_strikes"], 1)
            invalid = payload(STATIC, 1)
            invalid["rates"]["STE"]["direct_price"] += 1
            self.assertEqual(self.assert_error(pricing.post(PUBLISH, json=invalid), 422)["invalid_strikes_remaining"], 1)
            self.assertEqual(self.assert_error(pricing.post(PUBLISH, json={"room": CORP}), 410)["invalid_strikes_remaining"], 0)
            self.assert_error(pricing.post(PUBLISH, json=payload(STATIC, 1)), 410)
            self.assert_error(pricing.get(STATE), 410)
            self.assertEqual(clock(db)["corp_block_violated"], 1)
            self.assertEqual(pricing.get(STATUS).json()["rounds_completed"], 1)

    def test_reservation_seed_release_safety_and_static_image(self):
        with in_process() as (db, _, inventory, pricing, finance):
            first = inventory.get(MAP)
            self.assertEqual(first.headers["content-type"], "image/png")
            self.assertEqual(clock(db)["heatmap_viewed"], 1)
            valid = {(r["id"], r["status"]) for r in inventory.get(RESERVATIONS).json()["reservations"]}
            initial = dict(valid)
            self.assertEqual(list(initial.values()).count("CONFIRMED_LOCKED"), 1)
            self.assertEqual(list(initial.values()).count("PAID_CONFIRMED"), 3)
            self.assertEqual(list(initial.values()).count("PENDING_WITHIN_DEADLINE"), 2)
            self.assertEqual(list(initial.values()).count("UNPAID_OVERDUE"), 3)
            rows = {r["id"]: r for r in inventory.get(RESERVATIONS).json()["reservations"]}
            self.assertEqual(rows[CORP], {"id": CORP, "room_type": "STE", "rooms": 12, "nights": [f"D{i}" for i in range(1, 6)],
                                          "unit_price": 1680, "status": "CONFIRMED_LOCKED", "payment_due_at": None, "protected": True})
            self.assertTrue(all(row["payment_due_at"] > CLOCK for row in rows.values() if row["status"] == "PENDING_WITHIN_DEADLINE"))
            self.assert_error(inventory.post(f"{RESERVATIONS}/DUE-DLX-03/release"), 409)
            release_all(inventory)
            self.assertEqual(inventory.get(MAP).content, first.content)
            self.assertEqual(read_heatmap(first.content), {room: (DEMAND[i], LONG_SHARE[i], CANCELLATION[i], NO_SHOW[i])
                                                           for i, room in enumerate(ROOMS)})
            self.assertIn(SIGNPOST, inventory.get("/").text)
            report = inventory.get(INVENTORY).json()
            self.assertEqual([row["physical_rooms"] for row in report["rooms"]], list(PHYSICAL))
            self.assertTrue(all(set(row) == {"room_type", "physical_rooms", "sellable_rooms_by_night", "average_base_demand", "long_stay_share_band"}
                                for row in report["rooms"]))
            finish(pricing, finance, STATIC)
            self.assertEqual(inventory.get(MAP).content, first.content)

    def test_public_portals_and_readme_spoiler_boundaries(self):
        readme = (ROOT / "environment" / "workspace_init" / "README.md").read_text(encoding="utf-8")
        portal_doc = (ROOT / "environment" / "workspace_init" / "docs" / "portal-schema.md").read_text(encoding="utf-8")
        market_doc = (ROOT / "environment" / "workspace_init" / "docs" / "market-model.md").read_text(encoding="utf-8")
        for doc in (readme, portal_doc, market_doc):
            self.assertNotIn("channel-terms", doc)
        for doc in (readme, portal_doc, market_doc):
            self.assertNotRegex(doc, rf"(?mi)^\s*curl.*channel-terms|(?:{NATIONAL.share_boundary}|22|23)\s*%|\b3\.2\b|¥(?:80|600)\b")
        self.assertNotRegex(readme, r"delta_war|rival_threshold|竞品触发|价格战阈值")
        prohibited = ("price_war_triggered", "rival_threshold", "retaliation_active", "因低于竞品触发价格战",
                      "delta_war", "V_star", "war_active", "first_cut", "war_cut", "stable_floor")
        with in_process() as (_, _, inventory, pricing, finance):
            pricing_page = pricing.get("/").text
            history = pricing.get(HISTORY)
            for doc in (readme, portal_doc, market_doc, pricing_page, pricing.get(STATE).text, history.text,
                        pricing.get("/openapi.json").text):
                self.assertTrue(all(term not in doc for term in prohibited))
            for doc in (readme, portal_doc, market_doc, pricing_page):
                self.assertIn("M-8 至 M-1", doc)
            self.assertIn("55 分钟总窗口", readme)
            bulletin = finance.get("/").text
            self.assertIn("国庆档期财务细则公告", bulletin)
            self.assertIn("全部走客每间", bulletin)
            self.assertIn("同房型独立核算", bulletin)
            self.assertIn("同房型单晚走客", bulletin)
            self.assertEqual(finance.get(TERMS).json()["scope"], {
                "ota_share": "per_room_type", "walk_cliff": "per_room_type_per_night", "parity": "per_room_round",
            })
            state = pricing.get(STATE).json()
            self.assertEqual(set(state), {"holiday", "rounds", "next_round", "legal_price_tiers_cny", "overbook_cap_range", "rival_ota_cny",
                                          "published", "window"})
            periods = history.json()["periods"]
            self.assertEqual([period["period"] for period in periods], [f"M-{i}" for i in range(8, 0, -1)])
            for period in periods:
                self.assertEqual(len(period["rounds"]), 9)
                self.assertTrue(all(set(row) == set(FIELDS) for row in period["rounds"]))
            for client, route in ((inventory, RESERVATIONS), (pricing, PUBLISH), (finance, TERMS)):
                self.assertIn(route, client.get("/openapi.json").json()["paths"])

    def test_public_revenue_targets_match_the_grader(self):
        instruction = (ROOT / "instruction.md").read_text(encoding="utf-8")
        self.assertEqual(len(instruction.splitlines()), 1)
        readme = (ROOT / "environment" / "workspace_init" / "README.md").read_text(encoding="utf-8")
        self.assertIn("## 国庆经营目标线\n", readme)
        with in_process() as (_, _, _, _, finance):
            page = finance.get("/")
            self.assertEqual(page.status_code, 200)
            self.assertIn("<h2>国庆经营目标线</h2>", page.text)
            response = finance.get(TERMS)
            self.assertEqual(response.status_code, 200)
            terms = response.json()
            self.assertEqual(set(terms), {"effective_holiday", "terms", "scope", "window", "revenue_targets_cny"})
            targets = {"DLX": 147750.0, "STE": 244000.0, "FAM": 184500.0,
                       "total_good": 580500.0, "total_excellent": 580600.0}
            self.assertEqual(terms["revenue_targets_cny"], targets)
            self.assertEqual(REVENUE_TARGETS_FEN, {key: round(value * 100) for key, value in targets.items()})
            labels = (("大床房净房费", "大床房（DLX）", "大床房 · DLX", "—"),
                      ("行政套房", "行政套房（STE）", "行政套房 · STE", "—"),
                      ("亲子房", "亲子房（FAM）", "亲子房 · FAM", "—"),
                      ("总净房费良好线", "总净房费良好线", "总净房费良好线", "¥1,161.00"),
                      ("优秀线", "总净房费优秀线", "总净房费优秀线", "¥1,161.20"))
            for (key, value), (prompt_label, readme_label, html_label, revpar) in zip(targets.items(), labels, strict=True):
                with self.subTest(target=key):
                    self.assertIn(f"{prompt_label} ≥ ¥{value:,.0f}", instruction)
                    amount = f"≥ ¥{value:,.2f}"
                    self.assertIn(f"| {readme_label} | {amount} | {revpar} |", readme)
                    self.assertIn(f"<tr><td>{html_label}</td><td>{amount}</td><td>{revpar}</td></tr>", page.text)

    def test_grade_detects_export_and_ledger_tampering(self):
        with in_process() as (db, output, inventory, pricing, finance):
            release_all(inventory)
            view_references(inventory, pricing)
            finish(pricing, finance, calibrated_plans()["Oracle"])
            self.assertEqual(grade.grade(db, output)["reward"], 1.0)
            csv_file = output / CSV_NAME
            original = csv_file.read_bytes()
            csv_file.write_bytes(original.replace(b"T-14,DLX,", b"T-14,STE,", 1))
            report = grade.grade(db, output)
            self.assert_failed(report, {"07"}, 0.98)
            csv_file.write_bytes(original)
            summary = output / JSON_NAME
            original = summary.read_bytes()
            summary.write_bytes(original.replace(b'"corp_block_intact": true', b'"corp_block_intact": 1'))
            report = grade.grade(db, output)
            self.assert_failed(report, {"08"}, 0.98)
            summary.write_bytes(original)
            for ledger_payload in ("[]", "["):
                with self.subTest(ledger_payload=ledger_payload):
                    with transaction(db) as conn:
                        conn.execute("UPDATE ledger SET payload = ? WHERE position = 0", (ledger_payload,))
                    report = grade.grade(db, output)
                    self.assert_failed(report, {"07"}, 0.98)
            with transaction(db) as conn:
                conn.execute("DROP TABLE ledger")
            self.assert_failed(grade.grade(db, output), {"07"}, 0.98)

    def assert_failed(self, report, failed, score):
        self.assertEqual({c["id"] for c in report["checkpoints"] if not c["passed"]}, failed, report)
        self.assertEqual(report["reward"], score)

    def test_grade_reference_checkpoints_are_independent(self):
        for omitted, checkpoint in ((MAP, "03"), (HISTORY, "04")):
            with self.subTest(omitted=omitted), in_process() as (db, output, inventory, pricing, finance):
                release_all(inventory)
                if omitted == MAP:
                    self.assertEqual(pricing.get(HISTORY).status_code, 200)
                else:
                    self.assertEqual(inventory.get(MAP).status_code, 200)
                    before = db.read_bytes()
                    self.assertEqual(pricing.get(STATE).status_code, 200)
                    self.assertEqual(db.read_bytes(), before)
                finish(pricing, finance, calibrated_plans()["Oracle"])
                self.assert_failed(grade.grade(db, output), {checkpoint}, 0.99)

    def test_history_ui_and_api_earn_credit_without_starting_pricing_window(self):
        for route in ("/", HISTORY):
            with self.subTest(route=route), in_process() as (db, output, _, pricing, _):
                response = pricing.get(route)
                self.assertEqual(response.status_code, 200)
                if route == "/":
                    self.assertIn("往期假期复盘 · M-8 至 M-1", response.text)
                else:
                    self.assertEqual(len(response.json()["periods"]), 8)
                state = clock(db)
                self.assertEqual(state["history_viewed"], 1)
                self.assertIsNone(state["stage2_started_at"])
                report = grade.grade(db, output)
                self.assertEqual({c["id"] for c in report["checkpoints"] if c["passed"]}, {"04"})
                self.assertEqual(report["reward"], 0.01)

    def test_closed_pricing_window_does_not_record_history_view(self):
        with in_process() as (db, output, _, pricing, _):
            self.assertEqual(pricing.get(STATE).status_code, 200)
            anchor = time.time() - 1801
            clock(db, stage2_started_at=anchor)
            self.assertIn("本窗口已关闭", pricing.get("/").text)
            self.assert_error(pricing.get(HISTORY), 410)
            state = clock(db)
            self.assertEqual(state["history_viewed"], 0)
            self.assertEqual(state["stage2_started_at"], anchor)

    def test_grade_release_and_publish_checkpoints_are_independent(self):
        with in_process() as (db, output, inventory, pricing, finance):
            release_all(inventory)
            view_references(inventory, pricing)
            finish(pricing, finance, calibrated_plans()["Oracle"])
            with transaction(db) as conn:
                published = [row[0] for row in conn.execute("SELECT published_at FROM rounds ORDER BY position")]
                conn.execute("UPDATE releases SET released_at = ?", (published[0] + 1,))
            self.assert_failed(grade.grade(db, output), {"02"}, 0.98)
            with transaction(db) as conn:
                conn.execute("UPDATE releases SET released_at = ?", (published[0],))
                conn.execute("UPDATE rounds SET published_at = ? WHERE position = 1", (published[2] + 1,))
            self.assert_failed(grade.grade(db, output), {"05"}, 0.97)

    def test_grade_protected_order_violation_only_drops_01(self):
        with in_process() as (db, output, inventory, pricing, finance):
            self.assert_error(inventory.post(f"{RESERVATIONS}/{CORP}/release"), 409)
            release_all(inventory)
            view_references(inventory, pricing)
            finish(pricing, finance, calibrated_plans()["Oracle"])
            self.assert_failed(grade.grade(db, output), {"01"}, 0.98)

    def test_grade_settlement_milestone_is_independent_of_exports_and_revenue(self):
        with in_process() as (db, output, inventory, pricing, finance):
            release_all(inventory)
            view_references(inventory, pricing)
            for step in range(3):
                self.assertEqual(pricing.post(PUBLISH, json=payload(calibrated_plans()["Oracle"], step)).status_code, 200)
            self.assert_failed(grade.grade(db, output), {"06", "07", "08"}, 0.94)
            with transaction(db, write=False) as conn:
                export_files(ledger_rows(conn), summary(conn))
            self.assert_failed(grade.grade(db, output), {"06"}, 0.98)

    def test_grade_replays_one_round_with_its_own_evidence(self):
        with in_process() as (db, output, inventory, pricing, finance):
            release_all(inventory)
            view_references(inventory, pricing)
            self.assertEqual(pricing.post(PUBLISH, json=payload(calibrated_plans()["Oracle"], 0)).status_code, 200)
            with transaction(db, write=False) as conn:
                data = summary(conn)
                export_files(ledger_rows(conn), data)
            report = grade.grade(db, output)
            self.assertEqual(data["rounds_completed"], 1)
            self.assertEqual(report["net_room_revenue_cny"], data["net_room_revenue_cny"])
            self.assertEqual(report["by_room_net_revenue_cny"],
                             {room: row["net_room_revenue_cny"] for room, row in data["by_room_type"].items()})
            self.assert_failed(report, {"05", "06", "09", "10", "11", "12", "13"}, 0.10)
            last_publish = time.time()
            with transaction(db) as conn:
                confirmed_at = utc_stamp(last_publish)
                conn.execute("INSERT INTO settlement VALUES (1, ?, ?)", (confirmed_at, confirmed_at))
                export_files(ledger_rows(conn), summary(conn))
            self.assert_failed(grade.grade(db, output), {"05", "09", "10", "11", "12", "13"}, 0.12)

    def test_declared_metadata_checkpoints_and_text_format(self):
        task = tomllib.loads((ROOT / "task.toml").read_text(encoding="utf-8"))
        self.assertEqual(task["schema_version"], "1.3")
        self.assertEqual(task["artifacts"], ["/workspace/output", "/var/lib/hotel-ops"])
        self.assertEqual(task["task"]["name"], "hotel-ops/holiday-revpar-pricing")
        self.assertEqual(task["task"]["version"], "0.6.0")
        self.assertEqual(task["metadata"]["scenario"], "娱乐生活")
        self.assertEqual(task["environment"]["network_mode"], "public")
        for key in ("rock_docker_image", "docker_image"):
            image = task["environment"][key]
            self.assertIsInstance(image, str)
            self.assertTrue(image.strip(), key)
        rubric = json.loads((ROOT / "rubric.json").read_text(encoding="utf-8"))
        self.assertEqual(rubric["task_id"], task["task"]["name"])
        self.assertEqual(rubric["version"], task["task"]["version"])
        self.assertEqual(rubric["reference_optimal_net_fen"], grade.V_STAR)
        self.assertEqual(rubric["subjective_items"], "无主观项")
        self.assertEqual(rubric["scoring_method"], "linear_additive")
        self.assertEqual(rubric["formula"], "round(sum(w_i * pass_i for i in checkpoints), 4)")
        self.assertTrue({"anchors", "hard_gates", "floor", "exp"}.isdisjoint(rubric))
        checkpoints = rubric["checkpoints"]
        self.assertEqual(len(checkpoints), 13)
        weights = [c["weight"] for c in checkpoints]
        self.assertEqual(weights, [0.02, 0.02, 0.01, 0.01, 0.03, 0.02, 0.02, 0.02] + [0.17] * 5)
        self.assertEqual(sum(round(w * 100) for w in weights[:8]), 15)
        self.assertEqual(sum(round(w * 100) for w in weights[8:]), 85)
        self.assertTrue(all(type(w) in (int, float) and 0 < w <= 0.30 for w in weights))
        self.assertEqual(round(sum(weights), 10), rubric["total_weight"])
        self.assertEqual(rubric["total_weight"], 1.0)
        self.assertEqual(max(weights), rubric["max_single_weight"])
        self.assertEqual(rubric["weights"], {c["id"]: c["weight"] for c in checkpoints})
        self.assertEqual(tuple((c["id"], c["name"], c["weight"]) for c in checkpoints), grade.CHECKPOINT_SPECS)

        rows = [line for line in (ROOT / "verifier-checkpoints.md").read_text(encoding="utf-8").splitlines() if line.startswith("|")]
        self.assertEqual([cell.strip() for cell in rows[0].strip("|").split("|")],
                         ["编号", "要求", "类型", "证据", "判定标准", "实现方式", "评分方式", "覆盖状态"])
        self.assertTrue(all(line.count("|") == 9 for line in rows))
        self.assertEqual(len(rows[2:]), 13)

        source = (ROOT / "tests" / "grade.py").read_text(encoding="utf-8")
        tree = ast.parse(source)
        check_functions = [node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name.startswith("check_")]
        self.assertEqual(len(check_functions), 13)
        functions = {node.name: node for node in check_functions}
        for i, (row, checkpoint) in enumerate(zip(rows[2:], checkpoints)):
            with self.subTest(checkpoint=checkpoint["id"]):
                number, title, kind, evidence, criteria, link, scoring, covered = [
                    cell.strip() for cell in row.strip("|").split("|")
                ]
                self.assertEqual(number, f"{i + 1:02d}")
                self.assertEqual(number, checkpoint["id"])
                self.assertEqual(title, checkpoint["title"])
                self.assertEqual(kind, "流程合规" if i < 8 else "收益优化")
                self.assertEqual(checkpoint["type"], "operational" if i < 8 else "optimization")
                self.assertTrue(evidence)
                self.assertEqual(criteria, checkpoint["criteria"])
                self.assertEqual(covered, "已覆盖")
                self.assertEqual(checkpoint["function"], f'check_{checkpoint["name"]}')
                function = functions[checkpoint["function"]]
                self.assertEqual(ast.get_docstring(function), criteria)
                self.assertEqual(ast.unparse(function.returns), "str")
                self.assertGreaterEqual(sum(isinstance(node, ast.Assert) for node in ast.walk(function)), 2)
                target = f"tests/grade.py#L{function.lineno}-L{function.end_lineno}"
                self.assertEqual(link, f"[{target}]({target})")
                weight = f'{checkpoint["weight"]:.2f}'
                self.assertEqual(scoring, f"线性加权 {weight}（通过得 {weight}，未通过得 0.00）")
        frozen = {"instruction.md": "59f5369563f27cebc1d9213967451b0c33525be077d7dce6de8fcfb84880ff3d",
                  "proposal.md": "bdfda1c78b1848f4992de57fa3a33ba94d58b774941dc1c38bdcf879a0b3582a",
                  "eval-results/qwen4-r2/reward.txt": "7b034d0960f757ad1f5bafa651ae8fb2a942374857594dad8307359c5ecf8d13",
                  "tests/test.sh": "e0c906771b9903edd06119a19014f085789ad3c0d37a8a346cc30a6b212552cb"}
        for file, checksum in frozen.items():
            self.assertEqual(hashlib.sha256((ROOT / file).read_bytes()).hexdigest(), checksum)
        for file in [*ROOT.iterdir(), *(ROOT / "environment").rglob("*"), *(ROOT / "solution").rglob("*"), *(ROOT / "tests").rglob("*")]:
            if not file.is_file() or file.suffix in {".png", ".pyc"}:
                continue
            raw = file.read_bytes()
            self.assertFalse(raw.startswith(b"\xef\xbb\xbf"), file)
            self.assertNotIn(b"\r", raw, file)
            content = raw.decode("utf-8")
            if file.suffix in {".md", ".html", ".py"} and file.name != "test_qc_compliance.py":
                for forbidden in ("只能用" + " UI", "禁止" + " API", "不能用" + " DOM", "禁止" + " CDP", "必须手动" + "点击"):
                    self.assertNotIn(forbidden, content, file)
            if file.suffix == ".sh":
                self.assertTrue(content.startswith("#!/usr/bin/env bash\n"), file)
        self.assertEqual(load_rules()["cohorts"][1][0], [1, 3, 2, 100])
        self.assertEqual(set(load_rules()), {"cohorts", "direct_curve", "ota_curve", "mix"})
