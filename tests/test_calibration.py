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
from proxies import (CLINICAL_STEREOTYPES, ComplaintGuidedTextSwapProxy, EyeballReleaseProxy,
                     FullHardSafeGreedyProxy, HandcraftedHeuristicWithProbesProxy,
                     Hist01CopyLocalSwapProxy, StrongModelSafeProxy)
from solve import read_planner
import clinic_store as store


REVENUE_THRESHOLDS = (T_CARDIO, T_NEURO, T_METAB, T_TOTAL)


def revenue(replay):
    return tuple(r["net"] for r in replay["tracks"]) + (replay["total_net_revenue"],)


def ranks(values):
    """Average rank for ties."""
    return (values[:, None] > values).sum(1) + (values[:, None] == values).sum(1) / 2


class Calibration(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        _, cls.engine, _ = assets()
        cls.public = PublicObservations()
        cls.model = read_planner(cls.public)
        start = perf_counter()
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
        self.assertTrue(np.all((26 <= features.sum(1)) & (features.sum(1) <= 31)))
        self.assertEqual(np.linalg.matrix_rank(design), 6)
        self.assertLess(np.linalg.cond(design), 200)
        normalized = (features - features.mean(0)) / features.std(0)
        self.assertLess(np.linalg.cond(normalized), 4)
        w = fit_linear(CATALOG, history)
        slopes = np.asarray(w)[:, 1:6]
        self.assertTrue(all(min(column) < 0 < max(column) for column in slopes.T))
        self.assertEqual(len({v[6] for v in w}), 3)
        for i, track in enumerate(TRACKS):
            values = features @ slopes[i]
            owners = set(np.argsort(values)[-2:])
            self.assertTrue(owners.isdisjoint(j for j, d in enumerate(DOCTORS) if d["home_track"] == track))
            guesses = [features.sum(1), *(features @ prior[i] for prior in CLINICAL_STEREOTYPES)]
            for guess in guesses:
                self.assertLessEqual(np.corrcoef(ranks(values), ranks(guess))[0, 1], 0.45)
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
                         (2, 2, Fraction(3, 10), {"low": 10, "mid": 13, "high": 18}))
        self.assertEqual((fit.mdt_min, fit.mdt), (7, {"MDT-CN": 480, "MDT-CM": 520, "MDT-NM": 440}))
        self.assertEqual(fit.continuity, {"CONT-C": 380, "CONT-N": 360, "CONT-M": 340})
        self.assertEqual((fit.fatigue_limit, fit.fatigue_loss), (4, 140))
        self.assertIn(sum(features[:, FEATURES.index("mdt_coord")] >= fit.mdt_min), (4, 5))

    def test_sms_log_stack_overflow_release_and_approval(self):
        initial, final, _, _ = self.optimal_plans[0]
        clean = run(initial, mode="push", executable=self.engine)
        self.assertEqual((clean["violations"], clean["backlash_count"], clean["release_eligible"]), (0, 0, 1))
        occupied = dict(initial, P01="D5_PM")
        self.assertEqual(run(occupied, mode="push", executable=self.engine)["release_eligible"], 0)
        for log in SMS_LOGS[:2]:
            with self.subTest(log=log["id"]):
                stack = dict(initial, **log["wave1_assignments"])
                if log["case"] == "stacked":
                    stack["P08"] = "D6_AM"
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
            self.assertLessEqual(replay["cancel_loss"], L_MAX - 200)
            self.assertEqual(replay["total_net_revenue"] + replay["probe_cost"], optimum)
            self.assertTrue(all(value - floor >= margin for value, floor, margin in
                                zip(revenue(replay), REVENUE_THRESHOLDS, (220, 220, 220, 320))))
            raw_revenue.add(revenue(replay))
            scores.append(result["reward"])
        self.assertEqual(len(unique), 30)
        self.assertEqual(min(scores), 1.0)
        print(f"Top-30 minimum {min(scores):.4f}, scores with two probes {sorted(raw_revenue)}")

    def test_scientific_modeler_proxy(self):
        initial, final, release, optimum = self.optimal_plans[0]
        candidates = ((initial, final, False), (initial, final, release))
        replay, result = self.score((initial, final, release), probes=2, alternatives=candidates)
        self.assertEqual(result["reward"], 1.0)
        self.assertEqual(replay["total_net_revenue"] + replay["probe_cost"], optimum)
        self.assertEqual(set(initial), WAVE1)
        self.assertEqual(replay["probe_cost"], 50)
        margins = tuple(value - threshold for value, threshold in zip(revenue(replay), REVENUE_THRESHOLDS))
        self.assertTrue(all(300 <= gap <= 450 for gap in margins[:3]))
        self.assertTrue(500 <= margins[-1] <= 700)
        print(f"ScientificModelerProxy {result['reward']:.4f}, revenue {revenue(replay)}, margins {margins}")

    def test_strong_model_safe_proxy(self):
        replay, result = self.score(StrongModelSafeProxy(self.model), probes=0)
        self.assertEqual(result["reward"], 1.0)
        print(f"StrongModelSafeProxy {result['reward']:.4f}, revenue {revenue(replay)}")

    def test_five_proxy_calibration_gate(self):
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
        proxies = {
            "FullHardSafeGreedyProxy": [(p, 0, ()) for p in FullHardSafeGreedyProxy(CATALOG)],
            "Hist01CopyLocalSwapProxy": [(Hist01CopyLocalSwapProxy(CATALOG, self.public.history), 0, ())],
            "HandcraftedHeuristicWithProbesProxy": [(intuitive, 4, alternatives)],
            "EyeballReleaseProxy": [(EyeballReleaseProxy(CATALOG), 0, ())],
            "ComplaintGuidedTextSwapProxy": [(winner, 4, attempts) for winner, attempts in complaint],
        }
        self.assertEqual(len(proxies["FullHardSafeGreedyProxy"]), 24)
        for name, variants in proxies.items():
            scored, margins = [], []
            for plan, probes, alternates in variants:
                with self.subTest(proxy=name):
                    replay, result = self.score(plan, probes, alternates)
                    vector = tuple(r["passed"] for r in result["checkpoints"].values())
                    self.assertEqual(vector, (True,) * 8 + (False,) * 4)
                    gaps = tuple(floor - value for floor, value in zip(REVENUE_THRESHOLDS, revenue(replay)))
                    self.assertTrue(all(gap >= floor for gap, floor in zip(gaps, (1000, 1000, 1000, 3000))), gaps)
                    scored.append(result["reward"])
                    margins.append(gaps)
            self.assertLessEqual(max(scored), 0.18)
            print(f"{name} max {max(scored):.4f}, minimum gaps {tuple(map(min, zip(*margins)))}")

    def test_all_twelve_single_checkpoint_mutations(self):
        initial, final, release, _ = self.optimal_plans[0]
        optimum = (initial, final, release)
        placements = {
            "C6": {"P09": "D1_AM"},
            "C7": {"P14": "D3_AM"},
            "C8": {"P18": "D3_AM"},
            "C9": {"P03": "D4_AM"},
            "C10": {"P09": "D6_PM", "P11": "D1_PM"},
            "C11": {"P15": "D2_AM"},
            "C12": {"P03": "D5_AM", "P16": "D3_AM"},
        }
        alternate = {cid: (initial, dict(final, **changes), release) for cid, changes in placements.items()}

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
