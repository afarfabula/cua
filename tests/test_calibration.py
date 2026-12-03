import json
import subprocess
import sys
import time
import unittest
from dataclasses import asdict, replace
from functools import cache

from test_support import ROOT, SERVICE_PATH, Stack, compile_engine, finish, in_process, release_all, RESERVATIONS
from build_history import build, history_actions
from engine_bridge import run
from hotel_model import (CORP, ORDINARY, OVERDUE, PHYSICAL, PRICES, RIVAL, ROOMS, SEED, confirmed_nights,
                         evaluate, history_market, market, prepaid)
from ledger import FIELDS, display_row
from solve import infer_rival, load_rules, optimize, read_heatmap
import grade


LIMITS = {
    "Oracle": (1.0, 1.0),
    "Near_optimal": (0.80, 0.88),
    "Miss_8083_terms": (0.15, 0.22),
    "Ignore_price_war": (0.15, 0.22),
    "Ignore_multi_night": (0.15, 0.22),
    "Zero_overbooking": (0.15, 0.22),
    "Excess_overbooking": (0.15, 0.22),
    "Skip_overdue_release": (0.12, 0.18),
    "Naive_static_greedy": (0.15, 0.22),
    "Touch_corp_12": (0.94, 0.97),
    "NOP": (0.0, 0.0),
}
PREPAID = sum(gross - cost for gross, cost in map(prepaid, range(3)))


@cache
def calibrated_plans():
    engine = compile_engine()
    national = [market(i) for i in range(3)]
    cases = {
        "Oracle": (national, 0), "Miss_8083_terms": ([replace(m, terms=ORDINARY) for m in national], 0),
        "Ignore_price_war": ([replace(m, static_rival=1) for m in national], 0),
        "Ignore_multi_night": (national, 3), "Zero_overbooking": (national, 1), "Excess_overbooking": (national, 2),
        "Skip_overdue_release": ([market(i, ()) for i in range(3)], 0),
    }
    jobs = [(m, option) for markets, option in cases.values() for m in markets]
    solved = run("optimize", jobs, engine)
    for (m, _), (optimum, actions) in zip(jobs, solved):
        if sum(row[-1] for row in evaluate(m, actions)) != optimum:
            raise AssertionError("Native optimizer objective differs from scalar replay")
    plans = {name: tuple(plan for _, plan in solved[i:i + 3]) for name, i in zip(cases, range(0, len(solved), 3))}
    optimum = plans["Oracle"]
    near = list(optimum)
    early, middle, (d, o, cap) = near[1]
    near[1] = (early, middle, (d + 1, o, cap))
    plans["Near_optimal"] = tuple(near)
    plans["Naive_static_greedy"] = (((3, 3, 3),) * 3,) * 3
    plans["Touch_corp_12"] = optimum
    plans["NOP"] = ()
    return plans


def history_records():
    return json.loads((SERVICE_PATH / "history.json").read_text(encoding="utf-8"))


class Calibration(unittest.TestCase):
    def test_exact_solvers_and_reference_optimum(self):
        engine = compile_engine()
        start = time.perf_counter()
        native = run("optimize", [(market(i), 0) for i in range(3)], engine)
        native_time = time.perf_counter() - start
        state = {"legal_price_tiers_cny": dict(zip(ROOMS, PRICES)), "rival_ota_cny": dict(zip(ROOMS, RIVAL))}
        stock = {"rooms": [{"room_type": room, "sellable_rooms_by_night": {f"D{j + 1}": n for j, n in enumerate(market(i).capacity)}}
                           for i, room in enumerate(ROOMS)]}
        scan = read_heatmap((SERVICE_PATH / "static" / "demand_cancel_heatmap.png").read_bytes())
        start = time.perf_counter()
        reservations = [{"room_type": ROOMS[i], "rooms": count, "nights": tuple(range(length)), "status": status}
                        for _, i, count, _, length, _, status, _ in SEED]
        python = optimize(state, stock, scan, history_records(), asdict(market(0).terms), load_rules(), reservations)
        python_time = time.perf_counter() - start
        result = [python[room][0] for room in ROOMS]
        self.assertEqual([net for net, _ in native], result)
        self.assertTrue(all(cap <= 4 for _, plan in native for _, _, cap in plan))
        for i, room in enumerate(ROOMS):
            self.assertEqual(python[room][0], sum(row[-1] for row in evaluate(market(i), python[room][1])))
        self.assertEqual(sum(result) + PREPAID, grade.V_STAR)
        self.assertLess(python_time, 3.0)
        self.assertLess(native_time, 0.5)
        print(f"\nExact optimizer runtime: Python {python_time:.3f}s, C99 {native_time:.3f}s", flush=True)

    def test_all_calibration_strategies_on_ledger(self):
        plans = calibrated_plans()
        applied = [(market(i, () if name == "Skip_overdue_release" else OVERDUE), actions)
                   for name, plan in plans.items() for i, actions in enumerate(plan)]
        self.assertEqual(run("evaluate", applied, compile_engine()), [evaluate(m, actions) for m, actions in applied])
        physical_nights = sum(PHYSICAL) * 5
        usage = {}
        for name in ("Oracle", "Zero_overbooking", "Excess_overbooking"):
            occupancy = walks = 0
            for i, actions in enumerate(plans[name]):
                rows = evaluate(market(i), actions)
                occupancy += confirmed_nights(i) + sum(row[4] - row[5] - row[6] for row in rows)
                walks += sum(row[6] for row in rows)
            usage[name] = occupancy / physical_nights, walks
        self.assertTrue(0.85 <= usage["Zero_overbooking"][0] <= 0.90)
        self.assertGreaterEqual(usage["Oracle"][0], 0.94)
        self.assertLessEqual(usage["Oracle"][1], 5)
        self.assertGreater(usage["Excess_overbooking"][1], usage["Oracle"][1])
        first = plans["Oracle"][1][2]
        self.assertEqual(plans["Near_optimal"][1][2], (first[0] + 1, first[1], first[2]))
        self.assertEqual(sum(x != y for a, b in zip(plans["Oracle"], plans["Near_optimal"]) for x, y in zip(a, b)), 1)
        for name, limits in LIMITS.items():
            with self.subTest(name=name), in_process() as (db, output, inventory, pricing, finance):
                if name == "Touch_corp_12":
                    self.assertEqual(inventory.post(f"{RESERVATIONS}/{CORP}/release").status_code, 409)
                if name not in {"Skip_overdue_release", "NOP"}:
                    release_all(inventory)
                if plans[name]:
                    finish(pricing, finance, plans[name])
                report = grade.grade(db, output)
                reward = report["reward"]
                self.assertEqual(reward, round(sum(c["weight"] * c["score"] for c in report["checkpoints"]), 4))
                self.assertGreaterEqual(reward, limits[0], report)
                self.assertLessEqual(reward, limits[1], report)
                if name == "Touch_corp_12":
                    self.assertIs(report["checks"]["corp_intact"], False)
                    self.assertEqual(reward, 0.9700, report)
                print(f"{name}: {reward:.4f}", flush=True)

    def test_five_holidays_replay_and_falsifiability(self):
        periods = history_records()
        self.assertEqual(json.loads(json.dumps(build(compile_engine()))), periods)
        self.assertEqual([p["period"] for p in periods], [f"M-{i}" for i in range(5, 0, -1)])
        thresholds = infer_rival(periods, dict(zip(ROOMS, PRICES)))
        true_rows, observed = [], []
        counts = {"true": 0, "threshold_plus_rung": 0, "threshold_minus_rung": 0, "no_retaliation": 0}
        boundaries = triggered = 0
        rival_alternatives = {name: [] for name in counts}
        for p, period in enumerate(periods):
            for i, room in enumerate(ROOMS):
                m = history_market(p, i)
                rows = [row for row in period["rounds"] if row["room_type"] == room]
                history = history_actions(p, i, m)
                self.assertNotEqual(m.initial_rival, market(i).initial_rival)
                self.assertNotEqual(m.demand, market(i).demand)
                self.assertEqual(thresholds[room].keywords["delta"] * m.rung, m.threshold)
                self.assertTrue(all(set(row) == set(FIELDS) for row in rows))
                true_rows.append((m, history))
                observed.append(rows)
                predictions = {"true": m, "threshold_plus_rung": replace(m, threshold=m.threshold + m.rung),
                               "threshold_minus_rung": replace(m, threshold=m.threshold - m.rung),
                               "no_retaliation": replace(m, static_rival=1)}
                for name, model in predictions.items():
                    rival_alternatives[name].append((model, history))
                prior = m.initial_rival
                for row in rows:
                    gap = prior - row["ota_price_cny"]
                    boundaries += gap == m.threshold
                    triggered += gap > m.threshold
                    prior = row["rival_ota_response_cny"]
        native = run("evaluate", true_rows, compile_engine())
        python = [evaluate(m, a) for m, a in true_rows]
        self.assertEqual(native, python)
        self.assertEqual(sum(map(len, native)), 45)
        for expected, actual in zip(observed, native):
            self.assertEqual(expected, [display_row([row["round"], row["room_type"], *raw]) for row, raw in zip(expected, actual)])
        for name, jobs in rival_alternatives.items():
            for rows, replay in zip(observed, run("evaluate", jobs, compile_engine())):
                counts[name] += sum(row["rival_ota_response_cny"] != raw[3] for row, raw in zip(rows, replay))
        self.assertEqual(counts["true"], 0)
        self.assertGreaterEqual(counts["threshold_plus_rung"], 10)
        self.assertGreaterEqual(counts["threshold_minus_rung"], 10)
        self.assertGreaterEqual(counts["no_retaliation"], 15)
        self.assertGreaterEqual(boundaries, 10)
        self.assertGreaterEqual(triggered, 10)
        print(f"History mismatch counts: {counts}; boundary={boundaries}, triggered={triggered}", flush=True)

    def test_reference_solution_and_nop_end_to_end(self):
        with Stack() as stack:
            self.assertEqual(stack.grade()["reward"], 0.0)
            self.assertEqual((stack.path / "verifier" / "reward.txt").read_text(encoding="ascii"), "0.0000\n")
            result = subprocess.run([sys.executable, str(ROOT / "solution" / "solve.py")], env=stack.env,
                                    capture_output=True, text=True, timeout=15)
            self.assertEqual(result.returncode, 0, result.stderr)
            report = stack.grade()
            self.assertEqual(report["reward"], 1.0, report)
            self.assertTrue(all(report["checks"].values()), report)
            self.assertEqual((stack.path / "verifier" / "reward.txt").read_text(encoding="ascii"), "1.0000\n")
