import functools
import subprocess
import time
import unittest

from test_support import ENGINE, ROOT, Stack, compile_engine
import grade
from solve import Planner, occupied, read_map

NEAR_MASK = 956950300
NEAR_EDGE = 11
STATE = "/api/bidding/state"
CLAIM = "/api/bidding/claim"
HEATMAP = "/api/grid/order_heatmap.png"
FINANCE = "/api/finance/settlement/"


def setUpModule():
    compile_engine()


def engine(mode, mask, initial=None, values=None, deposits=None):
    args = [str(ENGINE), mode, str(mask)]
    if initial is not None:
        args += [str(initial), ",".join(map(str, values)), ",".join(map(str, deposits))]
    return tuple(map(int, subprocess.check_output(args, text=True).split()))


def greedy_policy(planner):
    @functools.lru_cache(maxsize=None)
    def choose(s):
        edges = [j for j in range(len(planner.free)) if not s & (1 << j)]
        captures = [j for j in edges if planner.gain(s, j)]
        if captures:
            return max(captures, key=lambda j: planner.gain(s, j) - planner.cost[j])
        safe = [j for j in edges if all((box & ~(s | (1 << j))).bit_count() != 1 for box in planner.boxes)]
        return min(safe or edges, key=planner.cost.__getitem__)

    return choose


def finish_bidding(stack):
    state = stack.request(1, STATE)
    while state["turn"] != "FINISHED":
        move, _ = engine("best", occupied(state))
        state = stack.request(1, CLAIM, {"corridor_id": state["corridors"][move]["corridor_id"]})["state"]
    return state


def play(stack, name):
    values, deposits = read_map(stack.request(0, HEATMAP, raw=True))
    state = stack.request(1, STATE)
    initial = occupied(state)
    planner = Planner(initial, values, deposits)
    greedy = greedy_policy(planner)
    if name == "near":
        optimal = planner.maximize(planner.relative_move)

        def move(mask, s):
            if mask == NEAR_MASK:
                return planner.free.index(NEAR_EDGE)
            return optimal(s)[1]
    elif name == "ignore":
        unweighted = Planner(initial, values, [0] * len(deposits))

        def move(mask, s):
            return unweighted.relative_move(s, 1)
    elif name == "greedy":
        def move(mask, s):
            return greedy(s)
    else:
        assuming_greedy = planner.maximize(greedy)

        def move(mask, s):
            return assuming_greedy(s)[1]

    deviations = 0
    while state["turn"] != "FINISHED":
        mask = occupied(state)
        s = planner.compress(mask)
        edge = planner.free[move(mask, s)]
        if name == "near" and edge != planner.free[optimal(s)[1]]:
            deviations += 1
        state = stack.request(1, CLAIM, {"corridor_id": state["corridors"][edge]["corridor_id"]})["state"]
    stack.request(2, FINANCE + "confirm", {})
    stack.request(2, FINANCE + "export", {})
    return deviations


class Calibration(unittest.TestCase):
    def test_oracle(self):
        with Stack() as stack:
            elapsed = stack.solver()
            report = stack.grade()
            self.assertEqual(report["net_profit_cny"], grade.STAR)
            self.assertEqual(report["reward"], 1)
            self.assertTrue(all(report["gates"].values()))
            self.assertLess(elapsed, 5)
            exported = (stack.output / "corridor_claims.csv").read_text(encoding="utf-8")
            self.assertIn(exported.count(",OUR,"), range(9, 12))

    def test_baselines(self):
        cases = (
            ("near", 802, .7401, .72, .92),
            ("ignore", 748, .2774, 0, .30),
            ("greedy", grade.NAIVE, .1023, .10, .25),
            ("assume_greedy", 713, .1023, 0, .15),
        )
        for name, net, reward, lower, upper in cases:
            with self.subTest(strategy=name), Stack() as stack:
                deviations = play(stack, name)
                report = stack.grade()
                self.assertTrue(all(report["gates"].values()))
                self.assertEqual(report["net_profit_cny"], net)
                self.assertEqual(report["reward"], reward)
                self.assertGreaterEqual(report["reward"], lower)
                self.assertLessEqual(report["reward"], upper)
                if name == "near":
                    self.assertEqual(deviations, 1)

    def test_nop(self):
        with Stack() as stack:
            report = stack.grade()
            self.assertEqual(report["reward"], 0.0)
            self.assertFalse(report["gates"]["G2"])

    def test_engine_and_map(self):
        with Stack() as stack:
            state = stack.request(1, STATE)
            self.assertEqual(occupied(state), grade.INIT)
            self.assertIn(31 - grade.INIT.bit_count(), (18, 19))
            self.assertEqual(state["corridors"][4]["status"], "LOCKED")
            values, deposits = read_map(stack.request(0, HEATMAP, raw=True))
            self.assertEqual((values, deposits), (grade.VALUES, grade.DEPOSITS))
            self.assertTrue(all(15 <= deposit <= 70 for deposit in deposits))
            for edge, deposit in enumerate(deposits):
                args = [str(ENGINE), "gain", str(grade.INIT), str(edge)]
                capture, charged = map(int, subprocess.check_output(args, text=True).split())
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
        edge, net, elapsed = subprocess.check_output([str(benchmark), "best"], text=True).split()
        c_edge, c_net = int(edge), int(net)
        self.assertLess(float(elapsed), .5)
        self.assertEqual(c_net, grade.STAR)
        start = time.perf_counter()
        planner = Planner(grade.INIT, values, deposits)
        net, edge = planner.maximize(planner.relative_move)(0)
        self.assertLess(time.perf_counter() - start, 3)
        self.assertEqual((planner.free[edge], net), (c_edge, c_net))
