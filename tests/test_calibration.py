from statistics import mean
import time
import unittest

from support import scenario
from catalog import REDLINES
from engine import replay
from grade import CHECKPOINTS, T_NEW, T_PHASE12, T_PHASE34, T_TOTAL, T_VET
from proxies import (
    REAL_OPUS55_R6_1, REAL_QWEN4_V020_RUNS, adaptive_neighbors, approx_strong_modeler,
    copy_best_history, fitted_model, handcrafted_heuristic, linear_ols_only, myopic_click_chaser,
    one_step_greedy, open_loop_baseline_regime, opening_state, real_qwen4_replay, scientific_modeler,
    static_balanced,
)
from recsys10_store import KEYS, RequestError, connect, original_history, publish


THRESHOLDS = {
    "phase12_net": T_PHASE12, "phase34_net": T_PHASE34, "new_cohort_total": T_NEW,
    "vet_cohort_total": T_VET, "total_net_value": T_TOTAL,
}

# Replace the specified day allocations in the reference trajectory and republish all four days.
TRAJECTORY_MUTATIONS = {
    "C6": {0: (13, 0, 37, 13, 27)},
    "C7": {1: (19, 5, 40, 7, 19)},
    "C8": {3: (38, 8, 16, 11, 17)},
    "C9-new": {2: (41, 3, 13, 13, 20)},
    "C9-vet": {2: (28, 0, 35, 11, 16)},
    "C10": {1: (18, 1, 36, 11, 24), 3: (38, 6, 14, 17, 15)},
}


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
        self.assertEqual({key: value for key, value in result.items() if key != "days"}, {
            "phase12_net": 67070, "phase34_net": 187487, "new_cohort_total": 113733,
            "vet_cohort_total": 140284, "total_net_value": 254557, "redline_violations": 0,
        })
        for name, threshold in THRESHOLDS.items():
            with self.subTest(metric=name):
                self.assertGreaterEqual(result[name] - threshold, .05 * result[name])
        self.assertTrue(all(b <= 5 and e >= 18 for _, b, _, _, e in oracle))
        self.assertTrue(all(32 <= c <= 40 and a <= 24 for a, _, c, _, _ in oracle[:2]))
        self.assertTrue(all(33 <= a <= 42 for a, _, _, _, _ in oracle[2:]))
        for action, report in zip(oracle, result["days"], strict=True):
            settled = report["t1_breakdown"]
            self.assertLessEqual(settled["report_rate_bp"], 300)
            self.assertGreaterEqual(report["state_after"]["trust"], 7500)
            self.assertLessEqual(settled["max_bucket"], 44)
            self.assertLessEqual(sum(w*w for w in action), 2430)

    def test_v020_cloud_replays(self):
        with scenario() as task:
            self.assertEqual(task.settle(REAL_OPUS55_R6_1)["reward"], 1.0000)
        expected = {
            "r6-cc-qwen4-1": .38, "r7-cc-qwen4-1": .18, "r7-cc-qwen4-2": .18,
            "r7-cc-qwen4-3": .18, "r7-cc-qwen4-4": .38,
        }
        self.assertEqual(REAL_QWEN4_V020_RUNS.keys(), expected.keys())
        rewards = []
        for name, schedule in REAL_QWEN4_V020_RUNS.items():
            with self.subTest(run=name), scenario() as task:
                reward = task.settle(schedule)["reward"]
                rewards.append(reward)
                self.assertEqual(reward, expected[name])
        self.assertLessEqual(mean(rewards), .30)
        self.assertEqual(mean(rewards), .26)
        self.assertLessEqual(max(rewards), .38)

    def test_approximate_strong_modeler(self):
        for seed in range(12):
            with self.subTest(seed=seed), scenario() as task:
                self.assertEqual(task.settle(approx_strong_modeler(seed))["reward"], 1.0000)

    def test_top_30_adaptive_neighbors(self):
        neighbors = adaptive_neighbors(scientific_modeler())
        self.assertEqual(len(neighbors), 30)
        self.assertEqual(len({tuple(schedule.ravel()) for schedule in neighbors}), 30)
        for index, schedule in enumerate(neighbors, 1):
            with self.subTest(rank=index), scenario() as task:
                self.assertTrue(all(sum(w*w for w in action) <= 2430 for action in schedule))
                self.assertEqual(task.settle(schedule)["reward"], 1.0000)

    def test_weak_proxies(self):
        cases = (
            ("MyopicClickChaser", myopic_click_chaser(), .12),
            ("CopyBestHist", copy_best_history(), .18),
            ("HandcraftedHeuristic", handcrafted_heuristic(), .18),
            ("RealQwen4Replay", real_qwen4_replay(), .18),
            *((f"StaticBalanced {i}", schedule, .18)
              for i, schedule in enumerate(static_balanced(), 1)),
            ("LinearOLSOnlyProxy", linear_ols_only(), .38),
            ("OneStepExactGreedyProxy", one_step_greedy(), .38),
            ("OpenLoopBaselineProxy", open_loop_baseline_regime(), .38),
        )
        for name, schedule, ceiling in cases:
            with self.subTest(proxy=name), scenario() as task:
                result = task.settle(schedule)
                self.assertLessEqual(result["reward"], ceiling)
                if ceiling <= .18:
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
        for name, replacements in TRAJECTORY_MUTATIONS.items():
            with self.subTest(mutation=name), scenario() as task:
                schedule = oracle.copy()
                for day, action in replacements.items():
                    schedule[day] = action
                self.assert_exact_mutation(name.split("-")[0], task.settle(schedule))
                if name == "C6":
                    computed = replay(schedule)
                    self.assertEqual(computed["redline_violations"], 8)
                    self.assertGreater(computed["days"][0]["t1_breakdown"]["hhi_bp"], REDLINES["hhi_bp"])
                elif name == "C9-new":
                    computed = replay(schedule)
                    self.assertLess(computed["new_cohort_total"], T_NEW)
                    self.assertGreaterEqual(computed["vet_cohort_total"], T_VET)
                elif name == "C9-vet":
                    computed = replay(schedule)
                    self.assertLess(computed["vet_cohort_total"], T_VET)
                    self.assertGreaterEqual(computed["new_cohort_total"], T_NEW)
