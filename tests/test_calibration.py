import functools
import subprocess
import time
import unittest

from test_support import ENGINE, ROOT, Stack, compile_engine
import grade
from model import BASE_DEPOSITS, BASE_VALUES
from solve import Planner, UNIT, apply_revisions, occupied, read_map, rival_spend

BUDGET = 180
CHECKPOINT_IDS = tuple(f"C{i}" for i in range(1, 10))
NEAR_MASK = 1393926167
NEAR_EDGE = 3
STATE = "/api/bidding/state"
CLAIM = "/api/bidding/claim"
HEATMAP = "/api/grid/order_heatmap.png"
REVISIONS = "/api/grid/revisions"
FEES = "/api/finance/fee-adjustments"
FINANCE = "/api/finance/settlement/"


def setUpModule():
    compile_engine()


def engine(mode, mask, spent=0, *, values=None, deposits=None, budget=BUDGET):
    args = [str(ENGINE), mode, str(mask), str(spent)]
    if values is not None:
        args.extend((",".join(map(str, values)), ",".join(map(str, deposits)), str(budget)))
    return tuple(map(int, subprocess.check_output(args, text=True).split()))


def greedy_policy(planner, *, by_value=False):
    @functools.cache
    def choose(s, left):
        eligible = planner.eligible(s, left)
        if not eligible:
            return -1
        edges = [j for j in range(len(planner.free)) if eligible & (1 << j)]
        captures = [j for j in edges if planner.gain(s, j)]
        if captures:
            return max(captures, key=lambda j: planner.gain(s, j) - (0 if by_value else planner.cost[j]))
        safe = [j for j in edges if all((box & ~(s | (1 << j))).bit_count() != 1 for box in planner.boxes)]
        return min(safe or edges, key=planner.cost.__getitem__)

    return choose


def finish_bidding(stack):
    state = stack.request(1, STATE)
    while state["turn"] != "FINISHED":
        move, _ = engine("best", occupied(state), rival_spend(state, grade.DEPOSITS))
        state = stack.request(1, CLAIM, {"corridor_id": state["corridors"][move]["corridor_id"]})["state"]
    return state


def play(stack, name):
    values, deposits = read_map(stack.request(0, HEATMAP, raw=True))
    commissions = ({"block_revisions": []} if name in ("miss_8081", "both_missed")
                   else stack.request(0, REVISIONS))
    fees = ({"corridor_revisions": []} if name in ("miss_8083", "both_missed")
            else stack.request(2, FEES))
    values, deposits = apply_revisions(values, deposits, commissions, fees)
    state = stack.request(1, STATE)
    budget = BUDGET if name in ("near", "miss_8081", "miss_8083", "assume_budget_greedy") else None
    planner = Planner(occupied(state), values, deposits, budget)
    greedy = greedy_policy(planner)
    optimal = planner.maximize(greedy if name in ("assume_greedy", "assume_budget_greedy") else None)

    deviations = passes = 0
    while state["turn"] != "FINISHED":
        mask = occupied(state)
        s = planner.compress(mask)
        left = planner.remaining(rival_spend(state, deposits))
        j = greedy(s, left) if name == "greedy" else optimal(s, left)[1]
        edge = planner.free[j]
        if name == "near" and mask == NEAR_MASK:
            deviations += NEAR_EDGE != edge
            edge = NEAR_EDGE
        result = stack.request(1, CLAIM, {"corridor_id": state["corridors"][edge]["corridor_id"]})
        if result["rival_passed"]:
            passes += 1
            if result["state"]["turn"] != "OUR":
                raise AssertionError("A rival pass must return an open board to OUR")
        state = result["state"]
    stack.request(2, FINANCE + "confirm", {})
    stack.request(2, FINANCE + "export", {})
    return deviations, passes


class Calibration(unittest.TestCase):
    def test_oracle(self):
        with Stack(auto_login=False) as stack:
            elapsed = stack.solver()
            report = stack.grade()
            self.assertEqual(report["net_profit_cny"], grade.STAR)
            self.assertGreater(grade.STAR, 0)
            self.assertEqual(report["reward"], 1.0)
            self.assertEqual(report["checkpoint_pass"], dict.fromkeys(CHECKPOINT_IDS, True))
            weights = report["weights"]
            passes = report["checkpoint_pass"]
            self.assertEqual(report["reward"], round(sum(weights[key] * passes[key] for key in CHECKPOINT_IDS), 4))
            self.assertLess(elapsed, 6)
            exported = (stack.output / "corridor_claims.csv").read_text(encoding="utf-8")
            self.assertEqual(len(exported.splitlines()), 1 + 31 - grade.INIT.bit_count())

    def test_baselines(self):
        cases = (
            ("near", 150, 0.85, 8),
            ("miss_8081", 120, 0.15, 5),
            ("standard_zero_sum", 105, 0.15, 5),
            ("both_missed", 100, 0.15, 5),
            ("assume_budget_greedy", 95, 0.15, 5),
            ("greedy", 85, 0.15, 5),
            ("assume_greedy", 80, 0.15, 5),
            ("miss_8083", 70, 0.15, 5),
        )
        for name, net, reward, passed_count in cases:
            with self.subTest(strategy=name), Stack() as stack:
                deviations, passes = play(stack, name)
                report = stack.grade()
                self.assertEqual(report["checkpoint_pass"], {
                    key: index < passed_count for index, key in enumerate(CHECKPOINT_IDS)
                })
                self.assertEqual(report["net_profit_cny"], net)
                self.assertEqual(report["reward"], reward)
                if name == "near":
                    self.assertEqual(deviations, 1)
                    self.assertGreater(passes, 0)
                else:
                    self.assertLessEqual(report["reward"], 0.40)

    def test_nop(self):
        with Stack() as stack:
            report = stack.grade()
            self.assertEqual(report["reward"], 0.0)
            self.assertEqual(report["checkpoint_pass"], dict.fromkeys(CHECKPOINT_IDS, False))

    def test_engine_and_map(self):
        with Stack() as stack:
            state = stack.request(1, STATE)
            self.assertEqual(occupied(state), grade.INIT)
            self.assertEqual(31 - grade.INIT.bit_count(), 18)
            self.assertEqual(state["corridors"][4]["status"], "LOCKED")
            base = read_map(stack.request(0, HEATMAP, raw=True))
            self.assertEqual(base, (BASE_VALUES, BASE_DEPOSITS))
            values, deposits = apply_revisions(*base, stack.request(0, REVISIONS), stack.request(2, FEES))
            self.assertEqual((values, deposits), (grade.VALUES, grade.DEPOSITS))
            for amounts in (*base, values, deposits):
                self.assertTrue(all(15 <= amount <= 65 and amount % UNIT == 0 for amount in amounts))
            for edge, deposit in enumerate(deposits):
                capture, charged = engine("gain", grade.INIT, edge)
                expected = sum(values[b] for b, box in enumerate(grade.BOX)
                               if grade.INIT & box != box and (grade.INIT | (1 << edge)) & box == box)
                self.assertEqual((capture, charged), (expected, deposit))

        # Time the C computation separately from process startup on Windows.
        benchmark = ENGINE.with_stem("bench_engine")
        source = benchmark.with_suffix(".c")
        source.write_text(
            '#include <time.h>\n#define main engine_main\n#include "grid_duel_engine.c"\n'
            '#undef main\nint main(int argc, char **argv) {\n'
            '    clock_t start = clock();\n'
            '    int status = engine_main(argc, argv);\n'
            '    printf("%f\\n", (double)(clock() - start) / CLOCKS_PER_SEC);\n'
            '    return status;\n}\n', encoding="ascii", newline="\n",
        )
        subprocess.run(["gcc", "-std=c99", "-O2", "-Wall", "-Wextra", "-Werror",
                        "-I", str(ROOT / "environment/engine"), str(source), "-o", str(benchmark)], check=True)
        edge, net, elapsed = subprocess.check_output([str(benchmark), "best", str(grade.INIT), "0"], text=True).split()
        c_edge, c_net = int(edge), int(net)
        self.assertLess(float(elapsed), .5)
        self.assertEqual(c_net, grade.STAR)
        start = time.perf_counter()
        planner = Planner(grade.INIT, values, deposits, BUDGET)
        net, edge = planner.maximize()(0, planner.remaining(0))
        self.assertLess(time.perf_counter() - start, 3)
        self.assertEqual((planner.free[edge], net * UNIT), (c_edge, c_net))
