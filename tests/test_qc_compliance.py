"""Verify the frozen inputs, public contract, and verifier implementation."""

import ast
import hashlib
import json
import re
import subprocess
import tomllib
from decimal import Decimal
from unittest import TestCase

from PIL import Image

import grade
from environment.seed.init_db import booking_catalog, engine_input
from environment.services import common as data
from support import BOOKING, COMMUNITY, LOGIN, PLANS, ROOT, HTTPCase, WorkspaceCase

FROZEN = {
    "instruction.md": "f859dc5248f83e438795c266910770ba7c46a20ac00a0964f8e30617c64f750d",
    "proposal.md": "521d5f9cb3d478701e08a52bcdd1a3e86e1230101fe1df6fc5c6791dff0e0695",
}
PHOTO_HASHES = (
    "d30dc500a4494875d89ac13eaa6bc9878da76f70fc84fc47457fb0d7e925e49f",
    "fd4ca5c457ae24ecaf872e98e73f571bf6ca7d58ad299098fc81585f738ce3fa",
    "126ec7e4a00b1eb324aade15fd71051aeb569cc75e48640c631c9aa90f23ade7",
    "5711a01c666df1fc565d94a2e81aa4dd37b0306d5f824f587e176f60db874b85",
    "a1ed5705702310f0eabd471ee7d30f3b0f50cde9e1a13a5291682ce0249b7386",
    "a4e765b4374aa7eb2cb0aff1a68aff12478ae124c0aa9081a74f11635ba57e9b",
    "548db693c022b2e6ab5482063365873e95023b6272f741af0e153d2416eb3063",
    "0a9543f8e8a6bb187316d74b31cfbe490fc28b6b62f0856b817daa39ec343849",
)
PHOTOS = ROOT / "environment/services/static/photos"
PUBLIC_ITEM_FIELDS = {"id", "kind", "name", "zone", "stars", "description", "preferences", "capacity"}
HIDDEN_FIELDS = {
    "engine", "item_redlines", "wind_capacity", "wheelchair_ok", "boat_only", "has_stairs",
    "shellfish", "has_shellfish", "peanut", "has_peanut", "pork_alcohol", "nuts",
    "accessibility_violations", "boat_violations", "dietary_violations", "rooming_ok",
}


def tree(path):
    return ast.parse((ROOT / path).read_text(encoding="utf-8"))


def json_keys(value):
    if isinstance(value, dict):
        yield from value
        for entry in value.values():
            yield from json_keys(entry)
    elif isinstance(value, list):
        for entry in value:
            yield from json_keys(entry)


class EngineAndCatalogTests(WorkspaceCase):
    def test_repeat_visits_and_personal_zero_preference(self):
        plan = {1: {"am_spot": "SPOT-CLIFF", "lunch": "REST-HARBOR",
                    "pm_spot": "SPOT-CLIFF", "dinner": "REST-HARBOR"}}
        result = data.evaluate(self.catalog, plan, False, self.engine)
        self.assertEqual(result["accessibility_violations"], 2)
        self.assertEqual(result["dietary_violations"], 2)
        self.assertEqual(result["guest_pref"], [12, 21, 34, 24, 31, 42])
        self.assertFalse(result["open_schedule_ok"])
        self.assertFalse(result["rooming_ok"])

    def test_wind_capacity_cross_bridge_and_spa_round_trip(self):
        plan = {2: {"am_spot": "SPOT-WEST", "lunch": "REST-OLDMILL", "pm_spot": "SPOT-TIDE",
                    "dinner": "REST-FISH"}}
        calm = data.evaluate(self.catalog, plan, False, self.engine)
        wind = data.evaluate(self.catalog, plan, True, self.engine)
        # A->C changes from 25 to 50, plus C->B->C from 40 to 70.
        self.assertEqual(calm["guest_fatigue"], [26, 13, 13, 13, 13, 26])
        self.assertEqual(wind["guest_fatigue"], [48, 24, 24, 24, 24, 48])
        self.assertEqual(wind["dietary_violations"], 0)
        stable = {int(day): row for day, row in PLANS["strategies"]["ORACLE_REPLAN_DAY3"].items()}
        self.assertTrue(data.evaluate(self.catalog, stable, True, self.engine)["open_schedule_ok"])
        closed = {**stable, 2: {**stable[2], "am_spot": "SPOT-WEST"}}
        self.assertTrue(data.evaluate(self.catalog, closed, False, self.engine)["open_schedule_ok"])
        self.assertFalse(data.evaluate(self.catalog, closed, True, self.engine)["open_schedule_ok"])

    def test_hotel_change_and_rooming_rules(self):
        plan = {int(day): row for day, row in PLANS["strategies"]["ORACLE"].items()}
        oracle = data.evaluate(self.catalog, plan, True, self.engine)
        conflicted = {**plan, 1: {**plan[1], "rooms": [["G1", "G2"], ["G3", "G5"], ["G4", "G6"]]}}
        outcome = data.evaluate(self.catalog, conflicted, True, self.engine)
        self.assertFalse(outcome["rooming_ok"])
        self.assertEqual([a - b for a, b in zip(oracle["guest_pref"], outcome["guest_pref"])],
                         [0, 0, 0, 18, 0, 15])
        # Missing visit slots isolate the B->A transfer plus the per-guest luggage cost.
        hotels = {1: {"hotel": "HOTEL-BAY"}, 2: {"hotel": "HOTEL-WEST"}}
        self.assertEqual(data.evaluate(self.catalog, hotels, True, self.engine)["guest_fatigue"],
                         [11, 5, 5, 6, 5, 12])

    def test_c99_protocol_rejects_malformed_inputs(self):
        valid = engine_input(self.catalog, {})
        for invalid in ("TRAVEL10", valid + "extra", valid[:-8], valid.replace("30", "30\x00suffix", 1)):
            with self.subTest(payload=invalid[:10]):
                result = subprocess.run([str(self.engine)], input=invalid, encoding="ascii",
                                        capture_output=True, timeout=5)
                self.assertEqual(result.returncode, 2)
                self.assertEqual(result.stdout, "")

    def test_seed_only_exposes_current_public_catalog(self):
        calm = booking_catalog(self.catalog)
        windy = booking_catalog(self.catalog, True)
        self.assertFalse(calm["alerts"])
        self.assertTrue(windy["alerts"])
        self.assertNotIn("day2_wind_extra_minutes", calm["transit"])
        for catalog in (calm, windy):
            self.assertEqual(len(catalog["items"]), 30)
            self.assertTrue(all(set(item) == PUBLIC_ITEM_FIELDS for item in catalog["items"]))
            self.assertFalse(set(json_keys(catalog)) & HIDDEN_FIELDS)
        public = {item["id"]: item for item in calm["items"]}
        self.assertEqual(public["SPOT-WEST"]["capacity"], [1, 1, 1])
        self.assertEqual(public["HOTEL-WEST"]["capacity"], [5, 5, 0])


class PublicPortalTests(HTTPCase):
    def test_all_public_json_html_and_photo_contracts(self):
        client, db, _, _, _ = self.start_portals()
        login_status, _, login_html = client.request(COMMUNITY, "/login")
        self.assertEqual(login_status, 200)
        self.assertIn(b'name="password"', login_html)
        login_form = f"username={LOGIN['username']}&password={LOGIN['password']}".encode()
        self.assertEqual(client.request(COMMUNITY, "/login", method="POST", body=login_form,
                                        content_type="application/x-www-form-urlencoded")[0], 200)
        for base, required in (
            (COMMUNITY, ("成员资料卡", "同行群聊记录", "群相册")),
            (BOOKING, ("实时景区通知", "既定预约", "项目目录", "逐日预约与分房", "确认锁单与导出")),
        ):
            for path in ("/", "/docs", "/static/portal.js"):
                status, _, raw = client.request(base, path)
                self.assertEqual(status, 200)
                page = raw.decode("utf-8")
                for field in HIDDEN_FIELDS - {"engine"}:
                    self.assertIsNone(re.search(r"\b" + re.escape(field) + r"\b", page), path)
                if path == "/":
                    for title in required:
                        self.assertIn(title, page)
            schema = client.json(base, "/openapi.json")
            self.assertFalse(set(json_keys(schema)) & HIDDEN_FIELDS)
        public = ((COMMUNITY, "/api/profiles"), (COMMUNITY, "/api/messages"), (COMMUNITY, "/api/photos"),
                  (BOOKING, "/api/state"), (BOOKING, "/api/catalog"), (BOOKING, "/api/alerts"))
        for base, path in public:
            with self.subTest(path=path):
                self.assertFalse(set(json_keys(client.json(base, path))) & HIDDEN_FIELDS)
        self.assertEqual(len(client.json(COMMUNITY, "/api/messages")), 36)
        photos = client.json(COMMUNITY, "/api/photos")
        self.assertEqual([photo["name"] for photo in photos], [f"photo_{i:02}.png" for i in range(1, 9)])
        for photo in photos:
            status, headers, raw = client.request(COMMUNITY, photo["url"])
            self.assertEqual((status, headers["content-type"], raw),
                             (200, "image/png", (PHOTOS / photo["name"]).read_bytes()))
        self.assertEqual(client.request(BOOKING, "/api/profiles")[0], 404)
        self.assertEqual(client.request(COMMUNITY, "/api/catalog")[0], 404)
        invalid = client.json(BOOKING, "/api/days/1/submit", method="POST", status=422,
                              body={"wheelchair_ok": False, "wind_capacity": [1, 0, 0]})
        self.assertEqual(set(invalid), {"detail"})
        with data.database(db) as conn:
            self.assertEqual(data.snapshot(conn), data.read_baseline(conn, self.catalog))
        self.assertEqual(client.request(BOOKING, "/logout")[0], 200)
        self.assertEqual(client.request(COMMUNITY, "/api/messages")[0], 401)


class StaticComplianceTests(TestCase):
    def test_frozen_input_hashes_and_pngs(self):
        for path, sha in FROZEN.items():
            self.assertEqual(hashlib.sha256((ROOT / path).read_bytes()).hexdigest(), sha)
        candidates = sorted(PHOTOS.glob("*.png"))
        self.assertEqual([photo.name for photo in candidates], [f"photo_{i:02}.png" for i in range(1, 9)])
        for path, sha in zip(candidates, PHOTO_HASHES, strict=True):
            with self.subTest(photo=path.name):
                self.assertEqual(hashlib.sha256(path.read_bytes()).hexdigest(), sha)
                with Image.open(path) as img:
                    self.assertEqual(img.format, "PNG")
                    self.assertGreaterEqual(img.width, 768)
                    self.assertGreaterEqual(img.height, 512)
                    img.verify()

    def test_rubric_task_and_precise_d11_verifier_links(self):
        rubric = json.loads((ROOT / "rubric.json").read_bytes())
        config = tomllib.loads((ROOT / "task.toml").read_text(encoding="utf-8"))
        for version in (rubric["version"], config["task"]["version"]):
            self.assertEqual(version, "0.1.0")
        self.assertEqual(config["task"]["name"], "travel-ops/island-town-itinerary")
        self.assertEqual(config["schema_version"], "1.3")
        self.assertEqual(config["environment"]["network_mode"], "public")
        self.assertEqual(config["agent"]["timeout_sec"], 3600)
        self.assertEqual(rubric["subjective_items"], "无主观项")
        self.assertEqual(rubric["scoring_method"], "linear_additive")
        weights = rubric["weights"]
        expected_weights = (.03, .03, .02, .02, .02, .10, .10, .08, .15, .15, .15, .15)
        self.assertEqual(tuple(weights.values()), expected_weights)
        self.assertEqual(weights, {key: weight for key, _, weight in grade.CHECKPOINTS})
        self.assertEqual(sum(Decimal(str(weight)) for weight in weights.values()), Decimal("1.00"))
        self.assertEqual(rubric["total_weight"], 1.0)
        self.assertEqual(rubric["max_single_weight"], max(expected_weights))
        self.assertEqual(rubric["calibration_targets"], {
            "ORACLE": 1.0, "ORACLE_ALT_ROOMING": 1.0, "ORACLE_REPLAN_DAY3": 1.0, "NEAR_OPTIMAL": .85,
            "ONE_GROUP_BIASED": .70, "NO_REPLAN_AFTER_WIND": .40, "REDLINES_OK_NO_OPTIM": .40,
            "NO_PHOTO_BUT_CHAT_OK": .20, "PROFILE_ONLY_NO_CHAT": .12, "TEXT_ONLY_GREEDY": .12, "NOP": 0,
        })
        for doc in ("README.md", "solution/OPTIMALITY.md", "verifier-checkpoints.md"):
            self.assertIn("0.1.0", (ROOT / doc).read_text(encoding="utf-8"))
        lines = (ROOT / "verifier-checkpoints.md").read_text(encoding="utf-8").splitlines()
        table = [[column.strip() for column in row.strip("|").split("|")] for row in lines if row.startswith("|")]
        self.assertEqual(len(table), 14)
        self.assertTrue(all(len(row) == 8 for row in table))
        checks = {fn.name: (fn.lineno, fn.end_lineno) for fn in tree("tests/grade.py").body
                  if isinstance(fn, ast.FunctionDef) and fn.name.startswith("check_")}
        self.assertEqual(len(checks), 12)
        for row, meta, (cid, check, weight) in zip(table[2:], rubric["checkpoints"], grade.CHECKPOINTS, strict=True):
            self.assertEqual((row[0], meta["id"], meta["weight"]), (cid, cid, weight))
            name = "check_" + meta["name"]
            self.assertEqual(check.__name__, name)
            start, end = checks[name]
            self.assertEqual(row[5], f"[{name}](tests/grade.py#L{start}-L{end})")
            self.assertEqual(meta["verifier"], f"tests/grade.py::{name}")
            self.assertEqual(row[4], meta["criterion"])
            self.assertEqual(row[6], f"线性加权 {weight:.2f}")

    def test_verifier_ast_is_binary_linear_and_propagates_infrastructure_errors(self):
        nodes = list(ast.walk(tree("tests/grade.py")))
        self.assertGreaterEqual(sum(isinstance(node, ast.Assert) for node in nodes), 22)
        self.assertFalse(any(isinstance(inside, ast.Return)
                             for node in nodes if isinstance(node, ast.ExceptHandler)
                             for inside in ast.walk(node)))
        self.assertFalse(any(isinstance(node, ast.Pow) for node in nodes))
        names = [node.id.casefold() for node in nodes if isinstance(node, ast.Name)]
        self.assertFalse(set(names) & {"g_hard", "s_ops", "s_opt", "factor"})
        self.assertTrue(all("factor" not in name for name in names))
        self.assertFalse(any(isinstance(node, ast.Compare) and re.search(r"\b(?:confirms|exports)\b", ast.unparse(node))
                             for node in nodes))
        reward = next(node for node in nodes if isinstance(node, ast.Assign)
                      and any(isinstance(target, ast.Name) and target.id == "reward"
                              for target in node.targets) and isinstance(node.value, ast.Call)
                      and isinstance(node.value.func, ast.Name) and node.value.func.id == "round")
        required = ast.parse('round(sum(item["weight"] * item["score"] for item in checkpoints), 4)', mode="eval")
        self.assertEqual(ast.dump(reward.value), ast.dump(required.body))
        self.assertEqual(json.loads(grade.ANCHORS.read_bytes()),
                         {"T_fatigue": 72, "T_grp1": 632, "T_grp2": 595, "T_opt": 1270})

    def test_utf8_lf_container_scripts_and_visible_copy(self):
        tracked = [*ROOT.glob("*"), *ROOT.joinpath("environment").rglob("*"),
                   *ROOT.joinpath("solution").rglob("*"), *ROOT.joinpath("tests").rglob("*")]
        source = {".py", ".c", ".json", ".toml", ".sh", ".md", ".html", ".css", ".js"}
        for path in tracked:
            if path.is_file() and (path.suffix in source or path.name in {"Dockerfile", ".dockerignore", ".gitignore", ".gitattributes"}):
                with self.subTest(file=path.relative_to(ROOT)):
                    raw = path.read_bytes()
                    self.assertFalse(raw.startswith(b"\xef\xbb\xbf"))
                    self.assertNotIn(b"\r", raw)
                    self.assertTrue(raw.decode("utf-8"))
        dockerfile = (ROOT / "environment/Dockerfile").read_text(encoding="utf-8")
        self.assertIn("COPY workspace_init/ /workspace/", dockerfile)
        self.assertIn("chmod 0750 /opt/services/engine/travel_engine", dockerfile)
        self.assertTrue(dockerfile.rstrip().endswith('CMD ["sleep", "infinity"]'))
        self.assertTrue((ROOT / "environment/entrypoint.sh").read_text(encoding="utf-8").rstrip().endswith('exec "$@"'))
        self.assertTrue((ROOT / "tests/test.sh").read_text(encoding="utf-8").rstrip().endswith("exec python3 /tests/grade.py"))

    def test_hybrid_wording_and_no_calibration_leaks_in_visible_docs(self):
        workspace = ROOT / "environment/workspace_init"
        docs = [ROOT / "instruction.md", ROOT / "proposal.md", ROOT / "README.md",
                *workspace.rglob("*.md"), *ROOT.joinpath("environment/services/static").glob("*.html")]
        ban = re.compile(r"只能用\s*UI|禁止\s*API|不能用\s*DOM|\bCDP\b", re.IGNORECASE)
        threshold = re.compile(r"(?<![0-9])(?:72|632|595|1270|1316)(?![0-9])")
        coefficient = re.compile(r"\b(?:0\.03|0\.02|0\.08|0\.10|0\.15)\b")
        for path in docs:
            with self.subTest(doc=path.name):
                raw = path.read_text(encoding="utf-8")
                self.assertNotRegex(raw, ban)
                self.assertNotRegex(raw, threshold)
                self.assertNotRegex(raw, coefficient)
        principles = (workspace / "docs/transit_rules.md").read_text(encoding="utf-8")
        for phrase in ("独立维度", "线性累加", "互不连坐", "无隐藏乘数或整题归零门槛"):
            self.assertIn(phrase, principles)

    def test_reference_solver_uses_http_only(self):
        script = (ROOT / "solution/solve.py").read_text(encoding="utf-8")
        self.assertNotRegex(script, r"\b(?:subprocess|travel_engine|engine_input|read_catalog)\b")
        imported = {node.module for node in ast.walk(tree("solution/solve.py")) if isinstance(node, ast.ImportFrom)}
        self.assertTrue(any(module == "urllib.request" for module in imported))
        self.assertTrue(all(not module.startswith("environment") for module in imported))
