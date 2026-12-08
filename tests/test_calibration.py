import itertools
import json
import os
import random
import subprocess
import sys
import tempfile
import unittest
import urllib.error
from copy import copy
from dataclasses import replace
from pathlib import Path

from grade import grade, load_thresholds
from rollout_proxies import HandcraftedHeuristicProxy, Hist01CopyProxy, R2SacrificeEyeballProxy
from support import (
    CALIBRATION, CATALOG, FORUM, PUBLIC, ROOT, STUDENTS, SurfaceGreedyProxy,
    compile_engine, fixture, live_services, materialize,
)
from environment.services.common import (
    LOCKED, PUBLIC_FIELDS, SCENARIO_LOGIN, RuleError, database, evaluate, first_round,
    lottery, open_status, second_round, state,
)
from solution.solve import (
    Model, controlled_probe, draw, infer_lottery, infer_rules, infer_weights,
    optimize, ranked_schedules, records,
)


class Calibration(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temporary = tempfile.TemporaryDirectory()
        cls.addClassCleanup(temporary.cleanup)
        cls.engine = compile_engine(temporary.name)
        cls.plans = json.loads(CALIBRATION.read_text(encoding="utf-8"))
        cls.limits = load_thresholds()
        cls.model = Model(PUBLIC, FORUM)
        cls.examples = records(FORUM, cls.model)
        cls.weights = infer_weights(cls.examples)
        cls.rules = infer_rules(cls.examples, cls.model, cls.weights)
        cls.baseline = cls.plans["top10"][0]
        cls.cutoff = infer_lottery(FORUM["lottery_logs"])

    def zero_drop_optimum(self, rules, weights):
        regular = copy(self.model)
        regular.options = {u: tuple(sid for sid in ids if PUBLIC[sid]["pool_tag"] == "REGULAR"
                                    and PUBLIC[sid]["open_status"] == "OPEN_R1")
                           for u, ids in self.model.options.items()}
        # A hot choice always causes a loss and a calm niche choice always
        # causes a cancellation. The same 15 retained seats fill Round 2.
        for features, nets, surge in ranked_schedules(regular, rules, weights):
            picks = {u: sorted(f.ids) for u, f in zip(STUDENTS, features)}
            if not surge and not any(draw(PUBLIC, picks, self.cutoff)):
                return {"round1": picks, "round2": picks, "nets": list(nets),
                        "transit": sum(f.transit for f in features)}
        self.fail("no zero-drop CALM_DRAW schedule")

    def identify(self):
        survivors = self.rules
        controls = [features for features, _ in self.examples]
        probes = 0
        while len(survivors) > 1:
            self.assertLess(probes, 3)
            draft, features = controlled_probe(self.model, survivors, controls)
            self.assertTrue(any(max(len(set(f.ids) - set(anchor.ids)) for f, anchor in zip(features, control)) <= 1
                                for control in controls))
            controls = [features, *controls]
            probes += 1
            engine = evaluate(CATALOG, {u: [LOCKED, *draft[u]] for u in STUDENTS}, probes)
            score = tuple(engine["students"][u]["net"] for u in STUDENTS)
            survivors = [rule for rule in survivors if self.model.estimate(features, rule, self.weights, probes) == score]
        self.assertEqual(len(survivors), 1)
        self.assertIn(probes, (2, 3))
        return survivors[0]

    def test_catalog_fields_and_real_personal_evidence(self):
        self.assertEqual(len(PUBLIC), 46)
        self.assertEqual(sum(c["open_status"] == "WAITLIST_R2" for c in PUBLIC.values()), 3)
        self.assertEqual(PUBLIC[LOCKED]["open_status"], "LOCKED_REQUIRED")
        for sid, public in PUBLIC.items():
            self.assertEqual(set(public), set(PUBLIC_FIELDS), sid)
        self.assertEqual(FORUM["profiles"]["S1"]["profile_training"], ["Tue-S2"])
        conflicts = {PUBLIC[sid]["time_slot"] for sid in self.model.bad["S1"]}
        self.assertEqual(conflicts, {"Wed-S3", "Fri-S2"})
        legal_controls = {(row["language"], row["exam"]) for row in FORUM["reviews"]
                          if row["section_id"] not in self.model.bad["S2"]}
        self.assertTrue({("EN", "open_book"), ("ZH", "closed_book")} <= legal_controls)
        self.assertTrue(any(row["section_id"] in self.model.bad["S2"] for row in FORUM["reviews"]))

    def test_lottery_history_replay_and_both_surge_triggers(self):
        logs = FORUM["lottery_logs"]
        self.assertEqual([log["id"] for log in logs], [f"LOT-{i}" for i in range(1, 7)])
        self.assertEqual(self.cutoff, 96)
        with fixture(self.engine):
            for record in logs:
                with self.subTest(record=record["id"]):
                    out = lottery(CATALOG, record["choices"])
                    self.assertEqual(out, {k: record[k] for k in out})
                    surge, dropped, cancelled = draw(PUBLIC, record["choices"], self.cutoff)
                    self.assertEqual(out["branch"] == "SURGE_LOCKOUT", surge)
                    self.assertEqual({tuple(item) for item in out["dropped"]}, dropped)
                    self.assertEqual(set(out["cancelled"]), cancelled)
                    for sid in record["release_sections"]:
                        self.assertEqual(open_status(CATALOG[sid], 1, out), out["release_status"])
                    if surge:
                        self.assertEqual(len(out["dropped"]), 2)
                        self.assertEqual(len(out["cancelled"]), 2)
        self.assertEqual((logs[0]["total_heat"], logs[1]["total_heat"]), (95, 96))
        self.assertEqual(logs[1]["hot_overlap"], 0)
        self.assertLess(logs[2]["total_heat"], 96)
        self.assertGreater(logs[2]["hot_overlap"], 0)

    def test_controlled_probes_identify_all_rule_boundaries(self):
        with fixture(self.engine):
            resolved = self.identify()
        self.assertEqual(self.weights, ((9, 108, -103, -8, -26, 38), (34, -230, 94, -1, 777, -14),
                                        (20, -106, 54, -22, 24, 466)))
        self.assertEqual((resolved.theory, resolved.studio, resolved.seminar, resolved.lo, resolved.hi,
                          resolved.project, resolved.free, resolved.lab_size, resolved.forbid_lab_rush,
                          resolved.overload, resolved.fatigue), (7, 7, 40, 24, 28, 7, 1, 45, True, 3, 4))
        self.assertEqual(resolved.magnitudes, (340, 360, 380, 180, -220, -190))

    def test_predicted_nets_match_engine_for_unseen_schedules(self):
        rng = random.Random(1914)
        with fixture(self.engine):
            resolved = self.identify()
            for index in range(30):
                ids = [tuple(rng.sample(self.model.options[u], 5)) for u in STUDENTS]
                features = [self.model.features(u, pick) for u, pick in zip(STUDENTS, ids)]
                probes, surge = index % 5, index % 2 == 0
                metrics = evaluate(CATALOG, {u: [LOCKED, *pick] for u, pick in zip(STUDENTS, ids)}, probes,
                                   "SURGE_LOCKOUT" if surge else "CALM_DRAW")
                self.assertEqual(tuple(metrics["students"][u]["net"] for u in STUDENTS),
                                 self.model.estimate(features, resolved, self.weights, probes, surge))
                self.assertEqual(metrics["cross_campus_rush_violations"], sum(f.cross for f in features))

    def test_top30_global_optima_and_top10_margins_at_three_and_four_probes(self):
        with fixture(self.engine):
            resolved = self.identify()
        *solved, next_rank = optimize(self.model, resolved, self.weights, self.cutoff, limit=31)
        self.assertEqual(solved[:10], self.plans["top10"])
        self.assertLess(sum(solved[10]["nets"]), sum(solved[9]["nets"]))
        self.assertLess(sum(next_rank["nets"]), sum(solved[-1]["nets"]))
        self.assertEqual(len({tuple(tuple(plan["round2"][u]) for u in STUDENTS) for plan in solved}), 30)
        self.assertTrue(all(not plan["surge"] for plan in solved))
        limits = self.limits
        personal = [limits["T_s" + str(i)] for i in (1, 2, 3)]
        self.assertGreater(limits["T_total"], sum(personal))
        totals = {}
        for probes in (3, 4):
            totals[probes] = []
            oracle = sum(solved[0]["nets"]) - 15 * probes
            for i, target in enumerate(personal):
                net = solved[0]["nets"][i] - 5 * probes
                self.assertGreaterEqual(oracle - (net - target + 1), limits["T_total"])
            for i, plan in enumerate(solved):
                with self.subTest(probes=probes, rank=i + 1), fixture(self.engine):
                    document = materialize(plan, probes)
                    report = grade()
                    self.assertEqual(report["reward"], 1.0)
                    self.assertTrue(all(report["checks"].values()))
                    m = document["metrics"]
                    nets = [m["students"][u]["net"] for u in STUDENTS]
                    self.assertEqual(nets, [n - 5 * probes for n in plan["nets"]])
                    self.assertTrue(all(net - target >= 150 for net, target in zip(nets, personal)))
                    self.assertEqual(m["transit_with_disruption"], plan["transit"])
                    self.assertLessEqual(m["transit_with_disruption"], limits["T_transit"])
                    self.assertGreaterEqual(m["total_net"] - limits["T_total"], 250)
                    if i < 10:
                        totals[probes].append(m["total_net"])
        self.assertEqual([min(totals[3]), max(totals[3])], self.plans["top10_totals"]["3"])
        self.assertEqual([min(totals[4]), max(totals[4])], self.plans["top10_totals"]["4"])

    def test_zero_drop_calm_exact_model_optimum_at_one_to_four_probes(self):
        with fixture(self.engine):
            rules = self.identify()
        plan = self.zero_drop_optimum(rules, self.weights)
        self.assertEqual(plan, self.plans["zero_drop_calm"])
        for probes in range(1, 5):
            with self.subTest(probes=probes), fixture(self.engine):
                _, outcome, _ = first_round(plan["round1"], CATALOG)
                self.assertEqual(outcome["branch"], "CALM_DRAW")
                self.assertFalse(outcome["dropped"] or outcome["cancelled"])
                materialize(plan, probes)
                report = grade()
                self.assertEqual(report["reward"], 1.0)
                metrics = report["metrics"]
                for u, net in zip(STUDENTS, plan["nets"]):
                    self.assertEqual(metrics["students"][u]["net"], net - 5 * probes)
                    self.assertGreaterEqual(net - 5 * probes - self.limits["T_" + u.lower()], 150)
                self.assertGreaterEqual(metrics["total_net"] - self.limits["T_total"], 250)

        linear = replace(rules, magnitudes=(0,) * len(rules.magnitudes))
        self.assertNotEqual(self.zero_drop_optimum(linear, self.weights)["round2"], plan["round2"])
        self.assertNotEqual(optimize(self.model, linear, self.weights, self.cutoff)[0]["round2"],
                            self.baseline["round2"])
        uniform = ((1, 6, 6, -3, 0, 0),) * len(STUDENTS)
        self.assertNotEqual(self.zero_drop_optimum(rules, uniform)["round2"], plan["round2"])
        self.assertNotEqual(optimize(self.model, rules, uniform, self.cutoff)[0]["round2"],
                            self.baseline["round2"])

    def test_equivalent_calm_predecessor_earns_full_reward(self):
        with fixture(self.engine):
            first = self.baseline["round1"]
            final = self.baseline["round2"]
            _, outcome, _ = first_round(first, CATALOG)
            self.assertTrue(outcome["dropped"])
            self.assertTrue(outcome["cancelled"])
            self.assertEqual(outcome["branch"], "CALM_DRAW")
            accepted = self.plans["alternate_round1"]
            self.assertNotEqual(accepted, first)
            _, alternative, _ = first_round(accepted, CATALOG)
            self.assertEqual(alternative["branch"], "CALM_DRAW")
            self.assertNotEqual(alternative["cancelled"], outcome["cancelled"])
            materialize({"round1": accepted, "round2": final}, 4)
            self.assertEqual(grade()["reward"], 1.0)

    def assert_proxy_shortfalls(self, family, plans):
        samples = []
        for variant, (plan, probes) in enumerate(plans):
            with self.subTest(family=family, variant=variant), fixture(self.engine):
                materialize(plan, probes=probes)
                report = grade()
                m = report["metrics"]
                margins = [self.limits["T_" + u.lower()] - m["students"][u]["net"] for u in STUDENTS]
                total = self.limits["T_total"] - m["total_net"]
                self.assertLessEqual(report["reward"], 0.18)
                self.assertFalse(any(report["checks"][f"C{i}"] for i in range(9, 13)))
                self.assertTrue(all(n >= 200 for n in margins))
                self.assertGreaterEqual(total, 600)
                samples.append((report["reward"], *margins, total))
        self.assertTrue(samples, family)
        self.assertEqual([[min(axis), max(axis)] for axis in zip(*samples)], self.plans["proxy_min_max"][family])

    def test_surface_greedy_twenty_variant_gate(self):
        self.assert_proxy_shortfalls("SurfaceGreedyProxy", ((SurfaceGreedyProxy(i).plan(), 0) for i in range(20)))

    def test_hist01_copy_with_lab_alignment_and_local_swaps(self):
        proxy = Hist01CopyProxy(self.model)
        self.assert_proxy_shortfalls("Hist01CopyProxy", itertools.chain(proxy.plans(), proxy.recorded_plans()))

    def test_handcrafted_heuristic_with_three_probes(self):
        with fixture(self.engine):
            plan = HandcraftedHeuristicProxy(self.model).plan()
        self.assert_proxy_shortfalls("HandcraftedHeuristicProxy", [plan])

    def test_r2_sacrifice_eyeball_replayed(self):
        self.assert_proxy_shortfalls("R2SacrificeEyeballProxy", [R2SacrificeEyeballProxy().plan()])

    def test_scientific_modeler_live_on_all_three_ports(self):
        with fixture(self.engine) as (live, clean, output), live_services(output.parent) as client:
            for port, route in ((8081, "/api/forum"), (8082, "/api/catalog"), (8083, "/api/audit")):
                with self.assertRaises(urllib.error.HTTPError) as rejected:
                    client.request(port, route)
                self.assertEqual(rejected.exception.code, 401)
            script = subprocess.run([sys.executable, str(ROOT / "solution" / "solve.py")], cwd=ROOT, timeout=30,
                                    check=True, capture_output=True, encoding="utf-8",
                                    env=os.environ | {"PYTHONIOENCODING": "utf-8"})
            result = json.loads(script.stdout)
            self.assertLess(result["optimization_seconds"], 2)
            probes = result["audit"]["metrics"]["probes_used"]
            self.assertIn(probes, (2, 3))
            self.assertEqual(result["audit"]["metrics"]["total_net"], sum(self.baseline["nets"]) - 15 * probes)
            self.assertEqual(result["round1"]["branch"], "CALM_DRAW")
            self.assertEqual({entry["filename"] for entry in result["exports"].values()},
                             {"course_enrollment.csv", "credit_audit.json"})
            grade_run = subprocess.run([sys.executable, str(ROOT / "tests" / "grade.py"),
                                        "--db", str(live), "--baseline", str(clean), "--output", str(output),
                                        "--logs", str(output.parent / "verifier")], cwd=ROOT, timeout=10,
                                       check=True, capture_output=True, encoding="utf-8")
            self.assertEqual(grade_run.stdout.strip(), "1.0000")
            self.assertEqual((output.parent / "verifier" / "reward.txt").read_text().strip(), "1.0000")

            client.request(8082, "/api/login", SCENARIO_LOGIN)
            self.assertTrue(client.request(8081, FORUM["maps"][1], binary=True).startswith(b"\x89PNG"))
            for row in client.request(8082, "/api/catalog"):
                self.assertEqual(set(row), set(PUBLIC_FIELDS))
            final = result["audit"]["schedule"]
            choices = {u: [sid for sid in final[u] if sid != LOCKED] for u in STUDENTS}
            for _ in range(probes, 4):
                probe = client.request(8082, "/api/simulate", {"choices": choices})
            self.assertEqual(set(probe), {"s1_net", "s2_net", "s3_net", "total_net", "transit_penalty",
                                          "probes_used", "probes_remaining"})
            self.assertEqual(probe["probes_used"], 4)
            self.assertEqual(probe["total_net"], sum(self.baseline["nets"]) - 60)
            with self.assertRaises(urllib.error.HTTPError) as cap:
                client.request(8082, "/api/simulate", {"choices": choices})
            self.assertEqual(cap.exception.code, 409)
            stale = grade()
            self.assertFalse(stale["checks"]["C3"])
            self.assertFalse(stale["checks"]["C5"])
            self.assertTrue(stale["checks"]["C4"])
            for _ in range(3):
                client.request(8083, "/api/verify", {})
            client.request(8083, "/api/export/json", {})
            self.assertEqual(grade()["reward"], 1.0)
            with database() as db:
                self.assertEqual(state(db)["probes"], 4)
                self.assertEqual(db.execute("PRAGMA journal_mode").fetchone()[0], "wal")
            with self.assertRaises(urllib.error.HTTPError) as pinned:
                client.request(8082, "/api/protected", {"operation": "drop", "student_id": "S1", "section_id": LOCKED})
            self.assertEqual(pinned.exception.code, 409)
            self.assertEqual([key for key, passed in grade()["checks"].items() if not passed], ["C1"])

    def test_round1_partial_exports_and_locked_replay(self):
        with fixture(self.engine):
            materialize({"round1": self.baseline["round1"]}, probes=0, verify=False, make_json=False)
            initial = grade()
            self.assertEqual({k for k, ok in initial["checks"].items() if ok}, {"C1", "C4"})
            _, outcome, rows = first_round(self.baseline["round1"], CATALOG)
            bad = dict(self.baseline["round2"])
            retained = next(row["section_id"] for row in rows if row["student_id"] == "S1"
                            and row["status"] == "LOCKED_R1")
            replacement = next(sid for sid in self.model.options["S1"] if sid not in bad["S1"]
                               and open_status(CATALOG[sid], 1, outcome) == "OPEN_R2")
            bad["S1"] = [sid if sid != retained else replacement for sid in bad["S1"]]
            with self.assertRaises(RuleError):
                second_round(bad, CATALOG, rows, outcome)
