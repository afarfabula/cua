import time
import unittest

from support import scenario
from engine import replay
from grade import CHECKPOINTS, T_NEW, T_PHASE12, T_PHASE34, T_TOTAL, T_VET
from proxies import (
    adaptive_neighbors, copy_best_history, fitted_model, handcrafted_heuristic,
    myopic_click_chaser, one_step_greedy, open_loop_baseline_regime, opening_state,
    scientific_modeler, static_balanced,
)
from recsys10_store import KEYS, RequestError, connect, original_history, publish


THRESHOLDS = {
    "phase12_net": T_PHASE12, "phase34_net": T_PHASE34, "new_cohort_total": T_NEW,
    "vet_cohort_total": T_VET, "total_net_value": T_TOTAL,
}

# Each fixture is published, settled and archived through the same store as the HTTP service.
TRAJECTORY_MUTATIONS = {
    "C6": ((4, 10, 37, 16, 23), (18, 7, 37, 14, 14), (30, 4, 29, 10, 17), (37, 10, 8, 15, 20)),
    "C7": ((9, 12, 33, 16, 20), (14, 11, 37, 12, 16), (29, 5, 32, 9, 15), (37, 8, 10, 16, 19)),
    "C8": ((8, 10, 36, 15, 21), (18, 8, 32, 13, 19), (24, 10, 30, 14, 12), (32, 11, 9, 16, 22)),
    "C9": ((10, 12, 33, 14, 21), (20, 9, 33, 11, 17), (29, 4, 26, 7, 24), (37, 8, 7, 14, 24)),
    "C10": ((8, 15, 33, 16, 18), (15, 8, 34, 14, 19), (27, 8, 28, 12, 15), (33, 8, 13, 18, 18)),
}
VETERAN_ONLY_MUTATION = ((4, 9, 37, 19, 21), (13, 13, 32, 15, 17),
                         (24, 12, 29, 12, 13), (31, 14, 7, 22, 16))


class CalibrationTests(unittest.TestCase):
    def assert_exact_mutation(self, key, result):
        weights = {checkpoint: weight for checkpoint, _, weight in CHECKPOINTS}
        self.assertEqual(round(result["reward"] - 1.0, 4), -weights[key])
        self.assertEqual([name for name, passed in result["checkpoints"].items() if not passed], [key])

    def test_nop(self):
        with scenario() as task:
            self.assertEqual(task.grade()["reward"], 0.0000)
            self.assertFalse(any(task.grade()["checkpoints"].values()))

    def test_oracle_margins_and_reference_runtime(self):
        from model import plan

        model, state = fitted_model(), opening_state()
        tick = time.perf_counter()
        plan(model, state, 4)
        self.assertLess(time.perf_counter() - tick, 1.5)
        oracle = scientific_modeler()
        with scenario() as task:
            self.assertEqual(task.settle(oracle)["reward"], 1.0000)
        result = replay(oracle)
        for name, threshold in THRESHOLDS.items():
            with self.subTest(metric=name):
                self.assertGreaterEqual(result[name] - threshold, 250)
        for report in result["days"]:
            settled = report["t1_breakdown"]
            self.assertLessEqual(settled["report_rate_bp"], 250)
            self.assertGreaterEqual(report["state_after"]["trust"], 7800)
            self.assertLessEqual(settled["max_bucket"], 42)
            self.assertLessEqual(settled["hhi_bp"], 2500)

    def test_top_30_adaptive_neighbors(self):
        neighbors = adaptive_neighbors(scientific_modeler())
        self.assertEqual(len(neighbors), 30)
        self.assertEqual(len({tuple(schedule.ravel()) for schedule in neighbors}), 30)
        for index, schedule in enumerate(neighbors, 1):
            with self.subTest(rank=index), scenario() as task:
                self.assertEqual(task.settle(schedule)["reward"], 1.0000)

    def test_weak_proxies(self):
        cases = [
            ("MyopicClickChaser", myopic_click_chaser(), .12),
            ("CopyBestHist", copy_best_history(), .18),
            ("HandcraftedHeuristic", handcrafted_heuristic(), .18),
            ("OpenLoop", open_loop_baseline_regime(), .38),
            ("OneStepGreedy", one_step_greedy(), .38),
            *((f"StaticBalanced {i}", schedule, .18)
              for i, schedule in enumerate(static_balanced(), 1)),
        ]
        for name, schedule, ceiling in cases:
            with self.subTest(proxy=name), scenario() as task:
                result = task.settle(schedule)
                self.assertLessEqual(result["reward"], ceiling)
                if name in {"MyopicClickChaser", "CopyBestHist", "HandcraftedHeuristic"} or name.startswith("Static"):
                    self.assertEqual(result["reward"], ceiling)
                else:
                    self.assertFalse(any(result["checkpoints"][key] for key in ("C8", "C9", "C10")))

    def test_no_historical_split_solves_the_event(self):
        for row in original_history():
            schedule = [tuple(row["allocation"][k] for k in KEYS)]*4
            result = replay(schedule)
            with self.subTest(experiment=row["id"]):
                self.assertTrue(any(result[name] < threshold for name, threshold in THRESHOLDS.items()))

    def test_single_checkpoint_mutations(self):
        oracle = scientific_modeler()
        for key in ("C1", "C2", "C3", "C4", "C5"):
            with self.subTest(checkpoint=key), scenario() as task:
                self.assertEqual(task.settle(oracle)["reward"], 1.0)
                if key == "C1":
                    with self.assertRaises(RequestError):
                        publish(task.db, {"day": 4, "ctrl_base": 11})
                elif key == "C2":
                    with connect(task.db, writable=True) as database:
                        database.execute("UPDATE daily_runs SET published_ns = "
                                         "(SELECT published_ns FROM daily_runs WHERE day = 2) WHERE day = 3")
                elif key == "C3":
                    with connect(task.db, writable=True) as database:
                        database.execute("DELETE FROM receipt")
                elif key == "C4":
                    (task.output / "traffic_allocation.csv").write_text("incorrect,field\n", encoding="utf-8")
                else:
                    path = task.output / "experiment_report.json"
                    original = path.read_text(encoding="utf-8")
                    path.write_text(original.replace("{", '{"schema_version":1,', 1), encoding="utf-8")
                self.assert_exact_mutation(key, task.grade())
        with scenario() as task:
            task.settle(oracle)
            with connect(task.db, writable=True) as database:
                database.execute("UPDATE receipt SET payload = '{' WHERE id = 1")
            self.assert_exact_mutation("C3", task.grade())
        for key, schedule in TRAJECTORY_MUTATIONS.items():
            with self.subTest(checkpoint=key), scenario() as task:
                result = task.settle(schedule)
                self.assert_exact_mutation(key, result)
                if key == "C6":
                    computed = replay(schedule)
                    self.assertEqual(computed["redline_violations"], 8)
                    self.assertGreater(computed["days"][0]["t1_breakdown"]["hhi_bp"], 2800)
                    self.assertTrue(all(computed[field] >= threshold for field, threshold in THRESHOLDS.items()))
        with scenario() as task:
            self.assert_exact_mutation("C9", task.settle(VETERAN_ONLY_MUTATION))
            computed = replay(VETERAN_ONLY_MUTATION)
            self.assertLess(computed["vet_cohort_total"], T_VET)
            self.assertGreaterEqual(computed["new_cohort_total"], T_NEW)
