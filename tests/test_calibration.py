import json
import subprocess
import sys
import time
import unittest
from collections import Counter
from dataclasses import asdict, replace
from functools import cache, partial
from random import Random

from test_support import ROOT, SERVICE_PATH, Stack, compile_engine, finish, in_process, release_all, RESERVATIONS, view_references
from build_history import build, history_actions
from engine_bridge import evaluate_hotel as native_evaluate_hotel, optimize_hotel
from hotel_model import (CORP, ELASTICITY, ORDINARY, OVERDUE, PHYSICAL, PRICES, RIVAL, RIVAL_MEMORYLESS,
                         RIVAL_STATIC, ROOMS, ROUNDS, SEED, confirmed_nights, conversion_curve, evaluate,
                         evaluate_hotel, history_market, market, prepaid, register_plan, rival_step, walk_counts)
from ledger import FIELDS, display_row, project
from planner import Planner
from solve import infer_elasticity, infer_rival, load_rules, optimize, read_heatmap, rival_curve
import grade


SCORES = {
    "Oracle": 1.0,
    "Near_optimal": 0.83,
    "Symmetric_elasticity_guess": 0.15,
    "Memoryless_rival_assumption": 0.32,
    "Wrong_rival_T14_reactive": 0.15,
    "Miss_8083_terms": 0.15,
    "Ignore_price_war": 0.15,
    "war_keep_thr": 0.32,
    "Ignore_multi_night": 0.15,
    "Zero_overbooking": 0.15,
    "Excess_overbooking": 0.15,
    "Skip_overdue_release": 0.13,
    "Naive_static_greedy": 0.15,
    "Coord_ascent_local_search": 0.32,
    "Touch_corp_12": 0.98,
    "NOP": 0.0,
}
PREPAID = sum(gross - cost for gross, cost in map(prepaid, range(3)))


def coordinate_ascent(m):
    limits = (6, 6, 7) * 3
    rng = Random(5)

    @cache
    def value(candidate):
        return sum(row[-1] for row in evaluate(m, tuple(candidate[i:i + 3] for i in (0, 3, 6))))

    starts = [(3,) * 9, *(tuple(rng.randrange(limit) for limit in limits) for _ in range(4))]
    winners = []
    for plan in starts:
        while True:
            prior = plan
            for i, limit in enumerate(limits):
                options = (plan[:i] + (tier,) + plan[i + 1:] for tier in range(limit))
                winner = max(options, key=value)
                if value(winner) > value(plan):
                    plan = winner
            if plan == prior:
                winners.append(plan)
                break
    best = max(winners, key=value)
    return tuple(best[i:i + 3] for i in (0, 3, 6))


@cache
def calibrated_plans():
    engine = compile_engine()
    national = [market(i) for i in range(3)]
    cases = {
        "Oracle": (national, 0),
        "Symmetric_elasticity_guess": ([replace(m, conversion=conversion_curve(25, 25)) for m in national], 0),
        "Memoryless_rival_assumption": ([replace(m, static_rival=RIVAL_MEMORYLESS) for m in national], 0),
        "Miss_8083_terms": ([replace(m, terms=ORDINARY) for m in national], 0),
        "Ignore_price_war": ([replace(m, static_rival=RIVAL_STATIC) for m in national], 0),
        "Zero_overbooking": (national, 1),
        "Excess_overbooking": (national, 2),
        "Skip_overdue_release": ([market(i, ()) for i in range(3)], 0),
    }
    plans = {}
    for name, (markets, mode) in cases.items():
        optimum, plans[name] = optimize_hotel(markets, mode=mode, engine=engine)
        assert sum(row[-1] for rows in evaluate_hotel(markets, plans[name]) for row in rows) == optimum
    locked = tuple(actions[0] for actions in plans["Ignore_price_war"])
    optimum, reactive = optimize_hotel(national, fixed=locked, engine=engine)
    assert tuple(actions[0] for actions in reactive) == locked
    assert sum(row[-1] for rows in evaluate_hotel(national, reactive) for row in rows) == optimum
    plans["Wrong_rival_T14_reactive"] = reactive
    rules = load_rules()
    models = infer_rival(history_records(), dict(zip(ROOMS, PRICES)))
    keep_threshold = []
    for room, m in zip(ROOMS, national, strict=True):
        planner = Planner(prices=m.prices, capacity=m.capacity, demand=m.demand, long_share=m.long_share,
                          cancellation=m.cancellation, no_show=m.no_show, initial_rival=m.initial_rival,
                          fixed_booked=m.fixed_booked, rules=rules, room=room, terms=asdict(m.terms),
                          response=partial(models[room], war_threshold_zero=False), conversion=m.conversion)
        _, plan = planner.optimize()
        keep_threshold.append(plan)
    plans["war_keep_thr"] = tuple(keep_threshold)
    _, plans["Ignore_multi_night"] = optimize_hotel(national, mode=3, engine=engine)
    oracle = plans["Oracle"]
    early, (d, o, cap), late = oracle[0]
    plans["Near_optimal"] = ((early, (d, o, cap - 1), late), *oracle[1:])
    plans["Naive_static_greedy"] = (((3, 3, 3),) * 3,) * 3
    plans["Coord_ascent_local_search"] = tuple(coordinate_ascent(m) for m in national)
    plans["Touch_corp_12"] = oracle
    plans["NOP"] = ()
    return plans


def history_records():
    return json.loads((SERVICE_PATH / "history.json").read_text(encoding="utf-8"))


class Calibration(unittest.TestCase):
    def test_exact_solvers_and_reference_optimum(self):
        engine = compile_engine()
        start = time.perf_counter()
        markets = [market(i) for i in range(3)]
        value, native = optimize_hotel(markets, engine=engine)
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
        python_plan = tuple(python[room][1] for room in ROOMS)
        native_rows = native_evaluate_hotel(markets, native, engine)
        python_rows = evaluate_hotel(markets, python_plan)
        self.assertEqual(native_rows, evaluate_hotel(markets, native))
        self.assertEqual(python_rows, native_evaluate_hotel(markets, python_plan, engine))
        self.assertEqual([sum(row[-1] for row in rows) for rows in python_rows],
                         [python[room][0] for room in ROOMS])
        self.assertEqual([sum(row[-1] for row in rows) for rows in native_rows],
                         [python[room][0] for room in ROOMS])
        self.assertEqual(sum(python[room][0] for room in ROOMS), value)
        self.assertEqual(value + PREPAID, grade.V_STAR)
        self.assertLess(python_time, 1.5)
        self.assertLess(native_time, 0.3)
        print(f"\nExact optimizer runtime: Python {python_time:.3f}s, C99 {native_time:.3f}s", flush=True)

    def test_all_calibration_strategies_on_ledger(self):
        plans = calibrated_plans()
        self.assertEqual(plans.keys(), SCORES.keys())
        usage = {}
        revenues = {}
        for name, plan in plans.items():
            if not plan:
                continue
            markets = [market(i, () if name == "Skip_overdue_release" else OVERDUE) for i in range(3)]
            rows = evaluate_hotel(markets, plan)
            self.assertEqual(native_evaluate_hotel(markets, plan, compile_engine()), rows)
            self.assertEqual(grade.replay(list(zip(*plan)), () if name == "Skip_overdue_release" else OVERDUE),
                             [[window, room, *rows[i][w]] for w, window in enumerate(grade.ROUNDS)
                              for i, room in enumerate(ROOMS)])
            rounds = [register_plan(m, actions) for m, actions in zip(markets, plan)]
            ota = sum(sum(r.booked[1]) for batch in rounds for r in batch)
            total = sum(m.fixed_booked for m in markets) + sum(sum(map(sum, r.booked)) for batch in rounds for r in batch)
            occupancy = sum(confirmed_nights(i) + sum(row[4] - row[5] - row[6] for row in batch)
                            for i, batch in enumerate(rows)) / (sum(PHYSICAL) * 5)
            walks = tuple(map(sum, zip(*(walk_counts(m, r) for m, r in zip(markets, rounds)))))
            usage[name] = (ota * 100 / total, walks, occupancy)
            revenues[name] = PREPAID + sum(row[-1] for batch in rows for row in batch)
        _, walks, occupancy = usage["Oracle"]
        self.assertGreaterEqual(occupancy, 0.93)
        self.assertLessEqual(sum(walks), 6)
        self.assertTrue(0.84 <= usage["Zero_overbooking"][2] <= 0.91)
        self.assertGreater(sum(usage["Excess_overbooking"][1]), sum(walks))
        changes = [abs(x - y) for room, near in zip(plans["Oracle"], plans["Near_optimal"])
                   for action, new in zip(room, near) for x, y in zip(action, new)]
        self.assertEqual(sum(changes), 1)
        self.assertLess(grade.TOTAL_EXCELLENT_FEN, revenues["Near_optimal"])
        for name, expected_score in SCORES.items():
            with self.subTest(name=name), in_process() as (db, output, inventory, pricing, finance):
                if name == "Touch_corp_12":
                    self.assertEqual(inventory.post(f"{RESERVATIONS}/{CORP}/release").status_code, 409)
                if name not in {"Skip_overdue_release", "NOP"}:
                    release_all(inventory)
                if plans[name]:
                    view_references(inventory, pricing)
                    finish(pricing, finance, plans[name])
                report = grade.grade(db, output)
                reward = report["reward"]
                self.assertEqual(report["weights"], {number: weight for number, _, weight in grade.CHECKPOINT_SPECS})
                self.assertTrue(all(c["score"] in (0, 1) and isinstance(c["evidence"], str) for c in report["checkpoints"]))
                self.assertEqual(reward, round(sum(c["weight"] * c["score"] for c in report["checkpoints"]), 4))
                self.assertEqual(reward, expected_score, report)
                if name == "Near_optimal":
                    self.assertEqual({key for key, passed in report["checks"].items() if not passed}, {"dlx_net_revenue_target"})
                if name == "Wrong_rival_T14_reactive":
                    self.assertTrue(all(not c["score"] for c in report["checkpoints"][8:]))
                if name == "war_keep_thr":
                    self.assertLess(reward, 0.40)
                    self.assertTrue(all(c["passed"] for c in report["checkpoints"][:8]))
                    self.assertEqual({c["name"] for c in report["checkpoints"][8:] if c["passed"]}, {"fam_net_revenue_target"})
                if name == "Touch_corp_12":
                    self.assertIs(report["checks"]["corp_intact"], False)
                print(f"{name}: {reward:.4f}, net fen {revenues.get(name, 0):,}, {usage.get(name, ())}", flush=True)

    def test_rooms_settle_independently_when_other_rooms_cross_financial_thresholds(self):
        plans = calibrated_plans()
        oracle = plans["Oracle"]
        markets = [market(i) for i in range(len(ROOMS))]
        base = project(list(zip(*oracle)), OVERDUE, compile_engine())
        cliff = markets[0].terms.walk_cliff
        boundary = markets[0].terms.share_boundary

        def booked_share(m, actions):
            rounds = register_plan(m, actions)
            ota = sum(sum(row.booked[1]) for row in rounds)
            bookings = m.fixed_booked + sum(sum(map(sum, row.booked)) for row in rounds)
            return ota * 100 / bookings

        scenarios = {"commission": (2, ((0, 0, 0),) * 3), "walks": (0, plans["Excess_overbooking"][0])}
        for scenario, (i, actions) in scenarios.items():
            with self.subTest(scenario=scenario):
                changed = list(oracle)
                changed[i] = actions
                before, after = (register_plan(markets[i], plan[i]) for plan in (oracle, changed))
                if scenario == "commission":
                    self.assertLessEqual(booked_share(markets[i], oracle[i]), boundary)
                    self.assertGreater(booked_share(markets[i], changed[i]), boundary)
                    self.assertFalse(before[0].war_active)
                    self.assertTrue(after[0].war_active)
                else:
                    self.assertLess(max(walk_counts(markets[i], before)), cliff)
                    self.assertGreaterEqual(max(walk_counts(markets[i], after)), cliff)
                rounds = list(zip(*changed))
                observed = project(rounds, OVERDUE, compile_engine())
                self.assertEqual(observed, grade.replay(rounds, OVERDUE))
                self.assertNotEqual(observed[i::len(ROOMS)], base[i::len(ROOMS)])
                self.assertEqual([row for row in observed if row[1] != ROOMS[i]],
                                 [row for row in base if row[1] != ROOMS[i]])

    def test_eight_holidays_replay_and_falsifiability(self):
        engine = compile_engine()
        periods = history_records()
        self.assertEqual(json.loads(json.dumps(build(engine))), periods)
        self.assertEqual([p["period"] for p in periods], [f"M-{i}" for i in range(8, 0, -1)])
        self.assertEqual(sum(len(p["rounds"]) for p in periods), 72)
        tiers = dict(zip(ROOMS, PRICES))
        models = infer_rival(periods, tiers)
        start = time.perf_counter()
        self.assertEqual(infer_elasticity(periods, tiers, load_rules()), dict(zip(ROOMS, ELASTICITY)))
        calibration_time = time.perf_counter() - start
        self.assertLess(calibration_time, 0.2)
        print(f"Elasticity calibration runtime: {calibration_time:.3f}s", flush=True)
        slopes = {value for pair in ELASTICITY for value in pair}
        self.assertEqual(len(slopes), 6)
        self.assertTrue(slopes.issubset(range(10, 61, 5)))

        rival_counts = {room: Counter() for room in ROOMS}
        elasticity_counts = {room: Counter() for room in ROOMS}
        drops = {room: Counter() for room in ROOMS}
        rises = {room: Counter() for room in ROOMS}
        evidence = {room: Counter() for room in ROOMS}
        for p, period in enumerate(periods):
            markets = [history_market(p, i) for i in range(len(ROOMS))]
            plans = [history_actions(p, i, m) for i, m in enumerate(markets)]
            native = native_evaluate_hotel(markets, plans, engine)
            self.assertEqual(native, evaluate_hotel(markets, plans))
            expected = [display_row([window, room, *native[i][j]])
                        for j, window in enumerate(ROUNDS) for i, room in enumerate(ROOMS)]
            self.assertEqual(period["rounds"], expected)
            for i, (room, m) in enumerate(zip(ROOMS, markets, strict=True)):
                with self.subTest(period=period["period"], room=room):
                    national = market(i)
                    self.assertNotEqual(m.demand, national.demand)
                    self.assertNotEqual(m.capacity, national.capacity)
                    self.assertNotEqual(m.long_share, national.long_share)
                    self.assertEqual(m.terms, ORDINARY)
                    self.assertEqual(m.fixed_booked, 5 * PHYSICAL[i] - sum(m.capacity))
                    base, rung = m.prices[0], m.rung
                    delta = m.threshold // rung
                    params = dict(base=base, rung=rung, delta=delta, first_cut=1, war_cut=2, rise=2, stable_floor=3,
                                  war_threshold_zero=True, war_locks_rebound=True)
                    self.assertEqual(models[room].keywords, params)
                    curve = partial(rival_curve, **params)
                    prior, war = m.initial_rival, False
                    for row in period["rounds"][i::len(ROOMS)]:
                        self.assertEqual(set(row), set(FIELDS))
                        window = row["round"]
                        ota = row["ota_price_cny"]
                        actual = row["rival_ota_response_cny"]
                        response, active = rival_step(prior, war, ota, m.threshold, rung, base)
                        self.assertEqual(models[room](prior, war, ota), (response, active))
                        # Compare each alternative on the same observed incoming price and true state.
                        predictions = {
                            "true": response,
                            "retaliate_only_in_T1": max(prior, response) if window != "T-1" else response,
                            "no_T14_retaliation": max(prior, response) if window == "T-14" else response,
                            "no_upward_rebound": min(prior, response),
                            "rise_without_floor": curve(prior, war, ota, stable_floor=-2)[0],
                            "rise_at_plus1": curve(prior, war, ota, rise=1)[0],
                            "threshold_plus_rung": curve(prior, war, ota, delta=delta + 1)[0],
                            "threshold_minus_rung": curve(prior, war, ota, delta=delta - 1)[0],
                            "war_cut_by_1": curve(prior, war, ota, war_cut=1)[0],
                            "first_cut_by_3": curve(prior, war, ota, first_cut=3)[0],
                            "no_retaliation": prior,
                            "memoryless_rival": curve(prior, False, ota)[0],
                            "war_keeps_threshold": curve(prior, war, ota, war_threshold_zero=False)[0],
                        }
                        for name, predicted in predictions.items():
                            rival_counts[room][name] += predicted != actual
                        self.assertIn((actual - base) // rung + 2, range(8))
                        if actual < prior:
                            drops[room][window] += 1
                            self.assertEqual(actual, ota - (2 if war else 1) * rung)
                            evidence[room]["just_above_threshold"] += not war and prior - ota == m.threshold + rung
                            evidence[room]["lowest_rival_before_next_round"] += actual == base - 2 * rung and window != ROUNDS[-1]
                        elif actual > prior:
                            rises[room][window] += 1
                            self.assertEqual((prior, ota, actual), (m.prices[3], m.prices[5], m.prices[4]))
                        else:
                            evidence[room]["at_threshold"] += not war and prior - ota == m.threshold
                            evidence[room]["below_rise_floor"] += not war and prior == m.prices[2] and ota == m.prices[5]
                            evidence[room]["one_rung_above"] += not war and prior >= m.prices[3] and ota == prior + rung
                        prior, war = actual, active

                    gain, loss = ELASTICITY[i]
                    curves = {"true": (gain, loss), "gain-5": (gain - 5, loss), "gain+5": (gain + 5, loss),
                              "loss-5": (gain, loss - 5), "loss+5": (gain, loss + 5), "symmetric_25": (25, 25)}
                    records = [(row[4], row[7]) for row in native[i]]
                    for name, pair in curves.items():
                        alternative = evaluate(replace(m, conversion=conversion_curve(*pair)), plans[i])
                        elasticity_counts[room][name] += sum((row[4], row[7]) != actual
                                                             for row, actual in zip(alternative, records, strict=True))

        minimum_rival_mismatches = {
            "retaliate_only_in_T1": (2, 8), "no_T14_retaliation": (1, 3),
            "no_upward_rebound": (2, 6), "rise_without_floor": (1, 3), "rise_at_plus1": (1, 3),
            "threshold_plus_rung": (2, 10), "threshold_minus_rung": (2, 10),
            "war_cut_by_1": (2, 6), "first_cut_by_3": (3, 12), "no_retaliation": (5, 15),
            "memoryless_rival": (2, 6), "war_keeps_threshold": (2, 6),
        }
        minimum_elasticity_mismatches = {"gain-5": (4, 12), "gain+5": (4, 12), "loss-5": (4, 12),
                                         "loss+5": (4, 12), "symmetric_25": (6, 20)}
        for counts, minima in ((rival_counts, minimum_rival_mismatches), (elasticity_counts, minimum_elasticity_mismatches)):
            print(f"History mismatches: {counts}", flush=True)
            self.assertEqual(sum(counts[room]["true"] for room in ROOMS), 0)
            for name, (per_room, total) in minima.items():
                for room in ROOMS:
                    self.assertGreaterEqual(counts[room][name], per_room, (room, name))
                self.assertGreaterEqual(sum(counts[room][name] for room in ROOMS), total, name)

        for room in ROOMS:
            with self.subTest(room=room):
                for window in ROUNDS:
                    self.assertGreaterEqual(drops[room][window], 1, window)
                for key, minimum in {"at_threshold": 2, "just_above_threshold": 2, "below_rise_floor": 1,
                                     "one_rung_above": 1, "lowest_rival_before_next_round": 1}.items():
                    self.assertGreaterEqual(evidence[room][key], minimum, key)
                base, rung = tiers[room][0], tiers[room][1] - tiers[room][0]
                floor, ota = base + 3 * rung, base + 5 * rung
                self.assertEqual(rival_step(floor, True, ota, rung, rung, base), (floor, True))
                self.assertEqual(rival_step(floor, False, ota, rung, rung, base), (floor + rung, False))
        self.assertGreaterEqual(sum(rises[room]["T-14"] for room in ROOMS), 1)
        self.assertGreaterEqual(sum(rises[room]["T-5"] for room in ROOMS), 1)

    def test_reference_solution_and_nop_end_to_end(self):
        with Stack() as stack:
            self.assertEqual(stack.grade()["reward"], 0.0)
            self.assertEqual((stack.path / "verifier" / "reward.txt").read_text(encoding="ascii"), "0.0000\n")
            start = time.perf_counter()
            result = subprocess.run([sys.executable, str(ROOT / "solution" / "solve.py")], env=stack.env,
                                    capture_output=True, text=True, timeout=15)
            elapsed = time.perf_counter() - start
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertLess(elapsed, 4.0)
            print(f"Full reference solution runtime: {elapsed:.3f}s", flush=True)
            report = stack.grade()
            self.assertEqual(report["reward"], 1.0, report)
            self.assertTrue(all(report["checks"].values()), report)
            self.assertEqual((stack.path / "verifier" / "reward.txt").read_text(encoding="ascii"), "1.0000\n")
