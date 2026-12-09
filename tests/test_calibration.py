from collections import Counter
from fractions import Fraction
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter
import unittest

import numpy as np

from support import CATALOG, COMPLAINTS, PublicObservations, assets, blank, publish
from archive import SMS_LOGS
from catalog import DOCTORS, FEATURES, PATIENTS, TRACKS
from engine import SLOTS, WAVE1, run
from grade import CHECKPOINTS, L_MAX, T_CARDIO, T_NEURO, T_METAB, T_TOTAL, grade
from model import fit_linear, fit_mechanisms, residuals
from proxies import (CLINICAL_STEREOTYPES, ApproxLinearLocalSearchProxy, ComplaintGuidedTextSwapProxy, EyeballReleaseProxy,
                     FullHardSafeGreedyProxy, HandcraftedHeuristicWithProbesProxy,
                     Hist01CopyLocalSwapProxy, StrongModelSafeProxy, fit_preferred_half)
from solve import read_planner
import clinic_store as store


REVENUE_THRESHOLDS = (T_CARDIO, T_NEURO, T_METAB, T_TOTAL)


def revenue(replay):
    return tuple(r["net"] for r in replay["tracks"]) + (replay["total_net_revenue"],)


class Calibration(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        _, cls.engine, _ = assets()
        cls.public = PublicObservations()
        start = perf_counter()
        cls.model = read_planner(cls.public)
        cls.optimal_plans = cls.model.solve(limit=36)
        cls.solver_seconds = perf_counter() - start

    def score(self, plan, probes=2, alternatives=(), mutate=None):
        with TemporaryDirectory(prefix="clinic-grade-") as directory:
            paths = blank(Path(directory))
            replay = publish(paths, *plan, probes=probes, alternatives=alternatives)
            if mutate:
                mutate(*paths)
            return replay, grade(*paths[:3], executable=paths[3])

    def test_nop_is_zero(self):
        with TemporaryDirectory() as directory:
            paths = blank(Path(directory))
            result = grade(*paths[:3], executable=paths[3])
        self.assertEqual(result["reward"], 0.0)
        self.assertTrue(all(not r["passed"] for r in result["checkpoints"].values()))

    def test_archive_full_rank_opposite_signs_and_zero_aliasing(self):
        history = self.public.history
        features = np.asarray([[d[f] for f in FEATURES] for d in DOCTORS])
        design = np.column_stack((np.ones(6), features))
        self.assertTrue(np.all((3 <= features) & (features <= 8)))
        self.assertEqual(np.linalg.matrix_rank(design), 6)
        normalized = (features - features.mean(0)) / features.std(0)
        self.assertLessEqual(np.linalg.cond(normalized), 8)
        w = fit_linear(CATALOG, history)
        slopes = np.asarray(w)[:, 1:6]
        self.assertTrue(all(min(column) < 0 < max(column) for column in slopes.T))
        pm = [v[6] for v in w]
        self.assertTrue(all(12 <= abs(value) <= 25 for value in pm))
        self.assertLess(min(pm), 0)
        self.assertGreater(max(pm), 0)
        top_two = [tuple(DOCTORS[j]["doctor_id"] for j in np.argsort(-(design @ row[:6] + row[6] / 2))[:2])
                   for row in w]
        appearances = Counter(doctor for owners in top_two for doctor in owners)
        self.assertLessEqual(len(appearances), 4)
        self.assertTrue(3 in appearances.values() or sum(n >= 2 for n in appearances.values()) >= 2)
        print(f"Doctor condition number {np.linalg.cond(normalized):.4f}, top two {dict(zip(TRACKS, top_two))}")
        _, errors = fit_preferred_half(CATALOG, history)
        self.assertTrue(all(max(abs(error[:8])) >= 100 for error in errors.values()))
        residual = residuals(CATALOG, history, w)
        anchors = {p["patient_group_id"] for p in PATIENTS if p["mdt_pair_code"] or p["continuity_code"]}
        self.assertTrue(all(history[0]["assignments"].get(g) != final[g]
                            for _, final, _, _ in self.optimal_plans for g in anchors))
        for i, week in enumerate(history):
            with self.subTest(week=week["id"]):
                raw = run(final=week["assignments"], mode="archive", catalog=(DOCTORS, week["sessions"], PATIENTS),
                          executable=self.engine)
                self.assertEqual(raw["violations"], 0)
                self.assertEqual(raw["probe_cost"], 0)
                self.assertEqual(raw["backlash_count"], 0)
                components = ("overtime_loss", "mdt_bonus", "continuity_bonus", "fatigue_loss", "sms_loss")
                active = {key for key in components if sum(row[key] for row in raw["tracks"])}
                expected = (set() if i < 8 else [{k} for k in
                            ("overtime_loss", "overtime_loss", "mdt_bonus", "mdt_bonus",
                             "continuity_bonus", "fatigue_loss")][i - 8])
                self.assertEqual(active, expected)
                self.assertEqual(revenue(raw), tuple(week[f"net_{t.lower()}"] for t in TRACKS) +
                                 (week["total_net_revenue"],))
                if i < 8:
                    self.assertEqual(residual[week["id"]], (0, 0, 0))
                if i:
                    self.assertTrue(all(week[key] < history[0][key] for key in (
                        "net_cardio", "net_neuro", "net_metab", "total_net_revenue")))
        fit = fit_mechanisms(CATALOG, history, SMS_LOGS, w)
        self.assertEqual(fit, self.model.m)
        self.assertEqual((fit.speed, fit.overtime_linear, fit.overtime_quad, fit.sensitivity),
                         (2, 8, Fraction(6, 5), {"low": 10, "mid": 13, "high": 18}))
        self.assertEqual((fit.mdt_min, fit.mdt), (7, {"MDT-CN": 1200, "MDT-CM": 1300, "MDT-NM": 1100}))
        self.assertEqual(fit.continuity, {"CONT-C": 860, "CONT-N": 900, "CONT-M": 840})
        self.assertEqual((fit.fatigue_limit, fit.fatigue_loss, fit.backlash_loss), (4, 340, 960))
        self.assertIn(sum(features[:, FEATURES.index("mdt_coord")] >= fit.mdt_min), (4, 5))

    def test_sms_log_stack_overflow_release_and_approval(self):
        initial, final, _, _ = self.optimal_plans[0]
        clean = run(initial, mode="push", executable=self.engine)
        self.assertEqual((clean["violations"], clean["backlash_count"], clean["release_eligible"]), (0, 0, 1))
        occupied = dict(initial, P01="D5_PM")
        self.assertEqual(run(occupied, mode="push", executable=self.engine)["release_eligible"], 0)
        for log in SMS_LOGS[:2]:
            with self.subTest(log=log["id"]):
                stack = dict(log["wave1_assignments"], P08="D6_AM", P13="D3_AM", P14="D2_AM")
                if log["case"] == "stacked":
                    stack["P01"] = "D5_AM"
                else:
                    stack["P07"] = "D1_AM"
                replay = run(stack, mode="push", executable=self.engine)
                self.assertEqual(replay["violations"], 0)
                self.assertEqual(replay["backlash_count"], log["backlash_count"])
                self.assertEqual(replay["release_eligible"], 0)
                self.assertEqual(replay["capacity_delta"][SLOTS.index(log["affected_session"])], -1)
                self.assertEqual(sum(x["kind"] == "CANCEL_BACKLASH" for x in store.ticket_specs(replay)), 1)
                settled = run(stack, final, decision="APPROVE_SWAP", executable=self.engine)
                self.assertEqual(sum(x["sms_loss"] for x in settled["tracks"]), log["cancel_loss"])
        swap_group = self.model.m.swap_group
        fixed = dict(final, **{swap_group: initial[swap_group]})
        kept = run(initial, fixed, decision="KEEP_FIXED", release=True, executable=self.engine)
        approved = run(initial, fixed, decision="APPROVE_SWAP", release=True, executable=self.engine)
        self.assertEqual(kept["cancel_loss"] - approved["cancel_loss"], SMS_LOGS[4]["cancel_loss"])
        self.assertTrue(run(initial, final, decision="KEEP_FIXED", release=True, executable=self.engine)["violations"] & 16)
        self.assertEqual(run(initial, final, decision="APPROVE_SWAP", release=True, executable=self.engine)["violations"], 0)
        self.assertTrue(run(initial, final, decision="APPROVE_SWAP", release=False, executable=self.engine)["violations"] & 2)

    def test_top_30_distinct_global_optima(self):
        self.assertLess(self.solver_seconds, 2.0)
        unique = set()
        raw_revenue = set()
        scores = []
        for initial, final, released, optimum in self.optimal_plans[:30]:
            unique.add(tuple(final.items()))
            replay, result = self.score((initial, final, released))
            self.assertEqual(replay["violations"], 0)
            self.assertEqual(replay["backlash_count"], 0)
            self.assertEqual(replay["overtime_loss"], 0)
            self.assertLessEqual(replay["cancel_loss"], L_MAX - 100)
            self.assertTrue(released)
            self.assertNotEqual(initial["P14"], final["P14"])
            self.assertEqual(Counter(final.values())["D5_PM"], 3)
            self.assertEqual({p["track"] for p in PATIENTS if final[p["patient_group_id"]].startswith("D5_")}, set(TRACKS))
            self.assertGreater(sum(t["fatigue_loss"] for t in replay["tracks"]), 0)
            self.assertEqual(sum(t["mdt_bonus"] for t in replay["tracks"]), sum(self.model.m.mdt.values()))
            self.assertEqual(sum(t["continuity_bonus"] for t in replay["tracks"]), sum(self.model.m.continuity.values()))
            self.assertEqual(replay["total_net_revenue"] + replay["probe_cost"], optimum)
            self.assertTrue(all(value - floor >= margin for value, floor, margin in
                                zip(revenue(replay), REVENUE_THRESHOLDS, (200, 200, 200, 350))))
            raw_revenue.add(revenue(replay))
            scores.append(result["reward"])
        self.assertEqual(len(unique), 30)
        self.assertEqual(min(scores), 1.0)
        print(f"Top-30 minimum {min(scores):.4f}, scores with two probes {sorted(raw_revenue)}, "
              f"public inference and search {self.solver_seconds:.3f}s")

    def test_scientific_modeler_proxy(self):
        initial, final, release, optimum = self.optimal_plans[0]
        candidates = ((initial, final, False), (initial, final, release))
        replay, result = self.score((initial, final, release), probes=2, alternatives=candidates)
        self.assertEqual(result["reward"], 1.0)
        self.assertEqual(replay["total_net_revenue"] + replay["probe_cost"], optimum)
        self.assertEqual(set(initial), WAVE1)
        self.assertEqual(replay["probe_cost"], 50)
        margins = tuple(value - threshold for value, threshold in zip(revenue(replay), REVENUE_THRESHOLDS))
        self.assertTrue(all(200 <= gap <= 350 for gap in margins[:3]))
        self.assertTrue(350 <= margins[-1] <= 550)
        linear = sum(t["linear_fulfillment"] for t in replay["tracks"])
        self.assertTrue(10000 <= linear <= 13000)
        self.assertTrue(all(3000 <= t["linear_fulfillment"] <= 4800 for t in replay["tracks"]))
        gross_bonus = sum(t["synergy_bonus"] for t in replay["tracks"])
        total = replay["total_net_revenue"]
        print(f"ScientificModelerProxy {result['reward']:.4f}, revenue {revenue(replay)}, margins {margins}, "
              f"linear {linear / total:.2%}, gross bonuses {gross_bonus / total:.2%}, "
              f"net nonlinear {(total - linear + replay['probe_cost']) / total:.2%}")

    def test_strong_model_safe_proxy(self):
        replay, result = self.score(StrongModelSafeProxy(self.model), probes=0)
        self.assertEqual(result["reward"], 1.0)
        print(f"StrongModelSafeProxy {result['reward']:.4f}, revenue {revenue(replay)}")

    def test_six_proxy_calibration_gate(self):
        intuitive, alternatives = HandcraftedHeuristicWithProbesProxy(CATALOG, self.engine, COMPLAINTS)
        complaint = list(ComplaintGuidedTextSwapProxy(CATALOG, self.engine, COMPLAINTS))
        self.assertEqual(len(complaint), len(CLINICAL_STEREOTYPES))
        for winner, attempts in complaint:
            self.assertIn(winner, attempts)
            self.assertEqual(len(attempts), 4)
            self.assertEqual(len({tuple(final.items()) for _, final, _ in attempts}), 4)
            for i, (initial, final, release) in enumerate(attempts, 1):
                self.assertLessEqual(max(Counter(s.split("_")[0] for s in final.values()).values()), 3)
                preview = run(initial, final, decision="APPROVE_SWAP", release=release,
                              probes=i, executable=self.engine)
                self.assertEqual((preview["violations"], preview["backlash_count"], preview["overtime_loss"]),
                                 (0, 0, 0))
                self.assertEqual(sum(t["mdt_bonus"] for t in preview["tracks"]), sum(self.model.m.mdt.values()))
                self.assertEqual(sum(t["continuity_bonus"] for t in preview["tracks"]),
                                 sum(self.model.m.continuity.values()))
        approx = list(ApproxLinearLocalSearchProxy(CATALOG, self.public.history, self.engine))
        self.assertEqual([name for name, _, _ in approx], ["preferred_half", "exact_linear", "track_greedy"])
        for _, winner, attempts in approx:
            self.assertIn(winner, attempts)
            self.assertEqual(len(attempts), 4)
            self.assertEqual(len({tuple(final.items()) for _, final, _ in attempts}), 4)
            for a, b, r in attempts:
                preview = run(a, b, decision="APPROVE_SWAP", release=r, executable=self.engine)
                self.assertEqual((preview["violations"], preview["backlash_count"], preview["overtime_loss"]), (0, 0, 0))
        proxies = {
            "FullHardSafeGreedyProxy": [(p, 0, ()) for p in FullHardSafeGreedyProxy(CATALOG)],
            "Hist01CopyLocalSwapProxy": [(Hist01CopyLocalSwapProxy(CATALOG, self.public.history), 0, ())],
            "HandcraftedHeuristicWithProbesProxy": [(intuitive, 4, alternatives)],
            "EyeballReleaseProxy": [(EyeballReleaseProxy(CATALOG), 0, ())],
            "ComplaintGuidedTextSwapProxy": [(winner, 4, attempts) for winner, attempts in complaint],
            "ApproxLinearLocalSearchProxy": [(winner, 4, attempts) for _, winner, attempts in approx],
        }
        self.assertEqual(len(proxies["FullHardSafeGreedyProxy"]), 24)
        for name, variants in proxies.items():
            scored, margins = [], []
            for plan, probes, alternates in variants:
                with self.subTest(proxy=name):
                    replay, result = self.score(plan, probes, alternates)
                    vector = tuple(r["passed"] for r in result["checkpoints"].values())
                    self.assertEqual(vector[:7], (True,) * 7)
                    self.assertEqual(vector[8:], (False,) * 4)
                    gaps = tuple(floor - value for floor, value in zip(REVENUE_THRESHOLDS, revenue(replay)))
                    self.assertTrue(all(gap >= floor for gap, floor in zip(gaps, (250, 250, 250, 800))), gaps)
                    scored.append(result["reward"])
                    margins.append(gaps)
            self.assertLessEqual(max(scored), 0.18)
            print(f"{name} max {max(scored):.4f}, minimum gaps {tuple(map(min, zip(*margins)))}")

    def test_all_twelve_single_checkpoint_mutations(self):
        initial, final, release, _ = self.optimal_plans[0]
        optimum = (initial, final, release)
        placements = {
            "C6": {"P07": "D1_AM", "P08": "D6_AM", "P09": "D6_PM", "P10": "D5_AM", "P11": "D1_AM",
                   "P16": "D3_AM", "P17": "D2_PM"},
            "C7": {"P04": "D4_PM", "P05": "D5_PM"},
            "C8": {"P17": "D3_AM"},
            "C9": {"P06": "D4_AM", "P07": "D1_AM", "P08": "D6_AM", "P09": "D6_PM", "P10": "D1_PM",
                   "P17": "D2_PM"},
            "C10": {"P06": "D5_AM", "P11": "D5_PM"},
            "C11": {"P05": "D5_PM", "P17": "D4_PM"},
            "C12": {"P05": "D4_AM", "P12": "D6_PM", "P17": "D2_AM", "P18": "D2_AM"},
        }
        alternate = {cid: (dict(initial, **{g: s for g, s in changes.items() if g in WAVE1 and g != "P14"}),
                           dict(final, **changes), release) for cid, changes in placements.items()}

        def sql(command):
            def mutate(live, _clean, _output, _engine):
                with store.transaction(write=True, path=live) as db:
                    db.execute(command)
            return mutate

        def delete(name):
            return lambda _db, _baseline, output, _executable: (output / name).unlink()

        defects = {
            "C1": sql("INSERT INTO journal (kind, detail) VALUES ('VIP_MUTATION_ATTEMPT', '{}')"),
            "C2": sql("DELETE FROM simulations WHERE ordinal=1"),
            "C3": sql("DELETE FROM receipts"),
            "C4": delete("triage_schedule.csv"),
            "C5": delete("clinic_summary.json"),
        }
        _, perfect = self.score(optimum)
        self.assertEqual(perfect["reward"], 1.0)
        deltas = {}
        for checkpoint, _, weight in CHECKPOINTS:
            with self.subTest(checkpoint=checkpoint):
                _, result = self.score(alternate.get(checkpoint, optimum), mutate=defects.get(checkpoint))
                self.assertEqual([cid for cid, item in result["checkpoints"].items() if not item["passed"]],
                                 [checkpoint])
                deltas[checkpoint] = round(result["reward"] - perfect["reward"], 4)
                self.assertEqual(deltas[checkpoint], -weight)
        print(f"Independent mutation deltas {deltas}")


if __name__ == "__main__":
    unittest.main()
