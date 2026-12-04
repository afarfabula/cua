import json
import subprocess
import sys
import time
import unittest
from collections import Counter
from dataclasses import asdict, replace
from functools import cache, partial

from test_support import ROOT, SERVICE_PATH, Stack, compile_engine, finish, in_process, release_all, RESERVATIONS
from build_history import build, history_actions
from engine_bridge import evaluate_hotel as native_evaluate_hotel, optimize_hotel
from hotel_model import (CORP, ORDINARY, OVERDUE, PHYSICAL, PRICES, RIVAL, ROOMS, ROUNDS, SEED, confirmed_nights,
                         evaluate_hotel, history_market, market, prepaid, register_plan, rival_response,
                         walk_counts)
from ledger import FIELDS, display_row, project
from solve import infer_rival, load_rules, optimize, read_heatmap, rival_curve
import grade


SCORES = {
    "Oracle": 1.0,
    "Near_optimal": 0.83,
    "Wrong_rival_T14_reactive": 0.15,
    "Miss_8083_terms": 0.15,
    "Ignore_price_war": 0.15,
    "Ignore_multi_night": 0.15,
    "Zero_overbooking": 0.15,
    "Excess_overbooking": 0.15,
    "Skip_overdue_release": 0.12,
    "Naive_static_greedy": 0.15,
    "Touch_corp_12": 0.97,
    "NOP": 0.0,
}
PREPAID = sum(gross - cost for gross, cost in map(prepaid, range(3)))


@cache
def calibrated_plans():
    engine = compile_engine()
    national = [market(i) for i in range(3)]
    cases = {
        "Oracle": (national, 0),
        "Miss_8083_terms": ([replace(m, terms=ORDINARY) for m in national], 0),
        "Ignore_price_war": ([replace(m, static_rival=1) for m in national], 0),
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
    _, plans["Ignore_multi_night"] = optimize_hotel(national, mode=3, engine=engine)
    oracle = plans["Oracle"]
    near = list(oracle)
    early, middle, (d, o, cap) = near[1]
    near[1] = (early, middle, (d - 1, o, cap))
    plans["Near_optimal"] = tuple(near)
    plans["Naive_static_greedy"] = (((3, 3, 3),) * 3,) * 3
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
        self.assertLess(python_time, 3.0)
        self.assertLess(native_time, 0.5)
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
        self.assertGreaterEqual(grade.V_STAR - revenues["Wrong_rival_T14_reactive"], 1_200_000)
        for oracle, static in zip(plans["Oracle"], plans["Ignore_price_war"]):
            self.assertNotEqual(oracle[0][1], static[0][1])
        flawed = set(revenues) - {"Oracle", "Near_optimal", "Touch_corp_12"}
        self.assertGreaterEqual(grade.TOTAL_GOOD_FEN - max(revenues[name] for name in flawed), 500_000)
        self.assertTrue(0.015 <= 1 - grade.TOTAL_GOOD_FEN / grade.V_STAR <= 0.020)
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
                    finish(pricing, finance, plans[name])
                report = grade.grade(db, output)
                reward = report["reward"]
                self.assertEqual(reward, round(sum(c["weight"] * c["score"] for c in report["checkpoints"]), 4))
                self.assertEqual(reward, expected_score, report)
                if name == "Near_optimal":
                    self.assertEqual(sum(report["checks"].values()), 10)
                    self.assertTrue(report["checks"]["total_net_revenue_good"])
                    self.assertTrue(report["checks"]["total_net_revenue_excellent"])
                if name == "Wrong_rival_T14_reactive":
                    self.assertTrue(all(not c["score"] for c in report["checkpoints"][6:]))
                if name == "Touch_corp_12":
                    self.assertIs(report["checks"]["corp_intact"], False)
                    self.assertEqual(reward, 0.9700, report)
                print(f"{name}: {reward:.4f}, net fen {revenues.get(name, 0):,}, {usage.get(name, ())}", flush=True)

    def test_rooms_settle_independently_when_other_rooms_cross_financial_thresholds(self):
        plans = calibrated_plans()
        oracle = plans["Oracle"]
        markets = [market(i) for i in range(len(ROOMS))]
        base = project(list(zip(*oracle)), OVERDUE, compile_engine())
        cliff = markets[0].terms.walk_cliff
        boundary = markets[0].terms.share_boundary

        def booked_shares(plan):
            rounds = [register_plan(m, actions) for m, actions in zip(markets, plan)]
            ota = sum(sum(row.booked[1]) for batches in rounds for row in batches)
            all_bookings = sum(m.fixed_booked for m in markets)
            all_bookings += sum(sum(map(sum, row.booked)) for batches in rounds for row in batches)
            return ota * 100 / all_bookings

        for scenario in ("Ignore_multi_night", "Excess_overbooking"):
            with self.subTest(scenario=scenario):
                changed = (plans[scenario][0], *oracle[1:])
                if scenario == "Ignore_multi_night":
                    self.assertLessEqual(booked_shares(oracle), boundary)
                    self.assertGreater(booked_shares(changed), boundary)
                else:
                    self.assertLess(max(walk_counts(markets[0], register_plan(markets[0], oracle[0]))), cliff)
                    self.assertGreaterEqual(max(walk_counts(markets[0], register_plan(markets[0], changed[0]))), cliff)
                rounds = list(zip(*changed))
                observed = project(rounds, OVERDUE, compile_engine())
                self.assertEqual(observed, grade.replay(rounds, OVERDUE))
                self.assertNotEqual(observed[::3], base[::3])
                self.assertEqual([row for row in observed if row[1] != "DLX"],
                                 [row for row in base if row[1] != "DLX"])

    def test_five_holidays_replay_and_falsifiability(self):
        engine = compile_engine()
        periods = history_records()
        self.assertEqual(json.loads(json.dumps(build(engine))), periods)
        self.assertEqual([p["period"] for p in periods], [f"M-{i}" for i in range(5, 0, -1)])
        self.assertEqual(sum(len(p["rounds"]) for p in periods), 45)
        models = infer_rival(periods, dict(zip(ROOMS, PRICES)))
        openings = {room: Counter() for room in ROOMS}
        mismatches = {room: Counter() for room in ROOMS}
        drops = {room: Counter() for room in ROOMS}
        rises = {room: Counter() for room in ROOMS}
        evidence = {room: Counter() for room in ROOMS}
        for p, period in enumerate(periods):
            markets = [history_market(p, i) for i in range(len(ROOMS))]
            plans = [history_actions(p, i, m) for i, m in enumerate(markets)]
            self.assertTrue(all(0 <= ota < 6 for plan in plans for _, ota, _ in plan))
            native = native_evaluate_hotel(markets, plans, engine)
            self.assertEqual(native, evaluate_hotel(markets, plans))
            expected = [display_row([window, room, *native[i][j]])
                        for j, window in enumerate(ROUNDS) for i, room in enumerate(ROOMS)]
            self.assertEqual(period["rounds"], expected)
            for i, (room, m) in enumerate(zip(ROOMS, markets, strict=True)):
                with self.subTest(period=period["period"], room=room):
                    national = market(i)
                    self.assertNotEqual((m.capacity, m.demand, m.long_share, m.initial_rival),
                                        (national.capacity, national.demand, national.long_share, national.initial_rival))
                    self.assertNotEqual(m.demand, national.demand)
                    self.assertNotEqual(m.capacity, national.capacity)
                    self.assertNotEqual(m.long_share, national.long_share)
                    self.assertEqual(m.terms, ORDINARY)
                    self.assertEqual(m.fixed_booked, 5 * PHYSICAL[i] - sum(m.capacity))
                    openings[room][m.prices.index(m.initial_rival)] += 1
                    base, rung = m.prices[0], m.rung
                    delta = m.threshold // rung
                    params = dict(base=base, rung=rung, delta=delta, cut=2, rise=2, stable_floor=3)
                    self.assertEqual(models[room].keywords, params)
                    curve = partial(rival_curve, **params)
                    prior = m.initial_rival
                    for row in period["rounds"][i::len(ROOMS)]:
                        self.assertEqual(set(row), set(FIELDS))
                        window = row["round"]
                        ota = row["ota_price_cny"]
                        actual = row["rival_ota_response_cny"]
                        response = rival_response(prior, ota, m.threshold, rung, base)
                        # Give each alternative the rival price observed entering this round.
                        predictions = {
                            "true": response,
                            "retaliate_only_in_T1": max(prior, response) if window != "T-1" else response,
                            "no_T14_retaliation": max(prior, response) if window == "T-14" else response,
                            "no_upward_rebound": min(prior, response),
                            "rise_without_floor": curve(prior, ota, stable_floor=-2),
                            "rise_at_plus1": curve(prior, ota, rise=1),
                            "threshold_plus_rung": curve(prior, ota, delta=delta + 1),
                            "threshold_minus_rung": curve(prior, ota, delta=delta - 1),
                            "cut_by_1": curve(prior, ota, cut=1),
                            "cut_by_3": curve(prior, ota, cut=3),
                            "no_retaliation": prior,
                        }
                        for name, predicted in predictions.items():
                            mismatches[room][name] += predicted != actual
                        index = (actual - base) // rung + 2
                        self.assertIn(index, range(8))
                        if actual < prior:
                            drops[room][window] += 1
                            self.assertEqual(actual, ota - 2 * rung)
                            evidence[room]["just_above_threshold"] += prior - ota == m.threshold + rung
                            evidence[room]["index_zero_before_next_round"] += index == 0 and window != ROUNDS[-1]
                        elif actual > prior:
                            rises[room][window] += 1
                            self.assertEqual((prior, ota, actual), (m.prices[3], m.prices[5], m.prices[4]))
                        else:
                            evidence[room]["at_threshold"] += prior - ota == m.threshold
                            evidence[room]["below_rise_floor"] += prior == m.prices[2] and ota == m.prices[5]
                            evidence[room]["one_rung_above"] += prior >= m.prices[3] and ota == prior + rung
                        prior = actual

        minimum_mismatches = {
            "retaliate_only_in_T1": (2, 8), "no_T14_retaliation": (1, 3),
            "no_upward_rebound": (2, 6), "rise_without_floor": (1, 3), "rise_at_plus1": (1, 3),
            "threshold_plus_rung": (2, 10), "threshold_minus_rung": (2, 10),
            "cut_by_1": (3, 12), "cut_by_3": (3, 12), "no_retaliation": (5, 15),
        }
        for room in ROOMS:
            with self.subTest(room=room):
                self.assertTrue({2, 3, 4, 5}.issubset(openings[room]), openings[room])
                self.assertEqual(openings[room][3], 2)
                self.assertEqual(mismatches[room]["true"], 0)
                for name, (per_room, _) in minimum_mismatches.items():
                    self.assertGreaterEqual(mismatches[room][name], per_room, name)
                for window in ROUNDS:
                    self.assertGreaterEqual(drops[room][window], 1, window)
                self.assertGreaterEqual(drops[room].total(), 4)
                self.assertGreaterEqual(rises[room].total(), 2)
                for name, minimum in {"at_threshold": 2, "just_above_threshold": 2, "below_rise_floor": 1,
                                      "one_rung_above": 1, "index_zero_before_next_round": 1}.items():
                    self.assertGreaterEqual(evidence[room][name], minimum, name)

        mismatch_totals = sum(mismatches.values(), Counter())
        drop_totals = sum(drops.values(), Counter())
        rise_totals = sum(rises.values(), Counter())
        evidence_totals = sum(evidence.values(), Counter())
        self.assertEqual(mismatch_totals["true"], 0)
        for name, (_, total) in minimum_mismatches.items():
            self.assertGreaterEqual(mismatch_totals[name], total, name)
        for window in ROUNDS:
            self.assertGreaterEqual(drop_totals[window], 3, window)
        self.assertGreaterEqual(drop_totals.total(), 12)
        self.assertGreaterEqual(rise_totals.total(), 6)
        self.assertGreaterEqual(rise_totals["T-14"], 1)
        self.assertGreaterEqual(rise_totals["T-5"], 1)
        self.assertGreaterEqual(evidence_totals["at_threshold"], 10)
        self.assertGreaterEqual(evidence_totals["just_above_threshold"], 10)
        print(f"History mismatches: {mismatches}; total={mismatch_totals}\n"
              f"History drops: {drops}; rises: {rises}; boundary evidence: {evidence}", flush=True)

    def test_reference_solution_and_nop_end_to_end(self):
        with Stack() as stack:
            self.assertEqual(stack.grade()["reward"], 0.0)
            self.assertEqual((stack.path / "verifier" / "reward.txt").read_text(encoding="ascii"), "0.0000\n")
            start = time.perf_counter()
            result = subprocess.run([sys.executable, str(ROOT / "solution" / "solve.py")], env=stack.env,
                                    capture_output=True, text=True, timeout=15)
            elapsed = time.perf_counter() - start
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertLess(elapsed, 5.0)
            print(f"Full reference solution runtime: {elapsed:.3f}s", flush=True)
            report = stack.grade()
            self.assertEqual(report["reward"], 1.0, report)
            self.assertTrue(all(report["checks"].values()), report)
            self.assertEqual((stack.path / "verifier" / "reward.txt").read_text(encoding="ascii"), "1.0000\n")
