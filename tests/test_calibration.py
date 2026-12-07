"""Exercise the public modeler, shortcut baselines, and private optimum certificate."""
from copy import deepcopy
import csv
import itertools
import json
import os
import subprocess
import sys

from environment.services import common as data
from grade import CHANNEL_THRESHOLDS, channel_yield, load_anchors
from solution.solve import (TOKEN, VELOCITY, fit_channel, flags, identify_unit_values, pending,
                            ready, rounded, split_wave)

from support import HTTPCase, PLANS, ROOT, WorkspaceCase, as_plan, deliver, plans_for_changes, populate

STABLE_PATH = ("CARD_TEST_PROBE", "CONTAINED_SPLIT_WAVE", "FINAL_STABILIZED")
QWEN_R3_AUDIT = ROOT / "eval-results/qwen4-r3/output/rollout_audit.csv"


def qwen_r3_plans():
    recorded = deepcopy(PLANS["qwen_r3"])
    if QWEN_R3_AUDIT.is_file():
        with QWEN_R3_AUDIT.open(encoding="utf-8", newline="") as handle:
            rows = list(csv.DictReader(handle))
        expected = list(itertools.product(data.STAGES, data.CHANNELS))
        if [(int(row["stage_percent"]), row["channel_id"]) for row in rows] != expected:
            raise ValueError("Recorded Qwen rollout stage or channel order differs")
        from_csv = [[[int(row["auto_block_score"]), int(row["manual_review_floor"]),
                      sum(int(row[guard]) << i for i, guard in enumerate(data.GUARDS))]
                     for row in rows[offset:offset + len(data.CHANNELS)]]
                    for offset in range(0, len(rows), len(data.CHANNELS))]
        if from_csv != recorded:
            raise ValueError("Recorded Qwen fixture differs from eval-results CSV")
    return recorded


def replay_qwen_r3(db_path, output, engine):
    plans = qwen_r3_plans()
    with data.database(db_path, write=True) as db:
        for i, (stage, raw) in enumerate(zip(data.STAGES, plans, strict=True)):
            if i == 2:
                # Probe 3 reused the ramp policy before the last APAC and renewal edits.
                data.update_draft(db, as_plan(plans[1]))
                data.probe(db, engine, revision=3)
            data.update_draft(db, as_plan(raw))
            revision = i + 1 + (i == 2)
            data.probe(db, engine, revision=revision)
            data.rollout(db, engine, stage, revision=revision)
        deliver(db, output)


def historical_replays(catalog, engine):
    requests = [(3, regime, as_plan(plan)) for regime, plan, _ in catalog["replays"]]
    metrics = engine.evaluate_many(requests)
    return [{"policies": plan, "metrics": value} for (_, _, plan), value in zip(requests, metrics, strict=True)]


class SurfaceGreedyProxy:
    @staticmethod
    def policies(catalog, engine):
        profiles = PLANS["surface"]
        for (block, floor), (name, mask) in itertools.product(
            profiles["symmetric_bands"], profiles["switch_profiles"].items()
        ):
            yield f"{name}_{floor}_{block}", [[[block, floor, mask]] * 4] * 3
        historical = historical_replays(catalog, engine)
        champion = max(historical, key=lambda row: row["metrics"]["net_yield_cents"])
        yield "highest_raw_replay", [[data.policy_tuple(champion["policies"][c]) for c in data.CHANNELS]] * 3
        defaults = [data.policy_tuple(catalog["draft"][c]) for c in data.CHANNELS]
        yield "reuse_initial_draft", [defaults] * 3
        for name, raw in profiles["tab_one"].items():
            yield "standard_tab_" + name, [raw] * 3
        for channel, change in profiles["local_patches"].items():
            patched = defaults.copy()
            patched[data.CHANNELS.index(channel)] = change
            yield "tweak_" + channel.lower(), [patched] * 3


class HandGuessedSimProxy(HTTPCase):
    """One-off edits after fitting unit economics and reading both incident tabs."""

    @staticmethod
    def policies():
        variants = {
            "keep_apac_floor_65": [(100, "APAC_HIGH", (85, 65, 9))],
            "lower_apac_floor_early": [(10, "APAC_HIGH", (85, 60, 9))],
            "lower_apac_floor_at_ramp": [(40, "APAC_HIGH", (85, 60, 9))],
            "keep_renewal_review_at_full": [(100, "SUB_RENEWAL", (85, 80, 11))],
            "stop_renewal_review_at_ramp": [(40, "SUB_RENEWAL", (85, 85, 11))],
            "stop_renewal_review_at_canary": [(10, "SUB_RENEWAL", (85, 85, 9))],
            "delay_gift_auto_block": [(stage, "DIGITAL_GIFT", (90, 85, 7)) for stage in (40, 100)],
            "remove_late_gift_review": [(100, "DIGITAL_GIFT", (85, 85, 7))],
            "enable_apac_device": [(stage, "APAC_HIGH", (85, floor, 12))
                                   for stage, floor in zip(data.STAGES, (65, 65, 60), strict=True)],
            "tighten_renewal_blocks": [(stage, "SUB_RENEWAL", (75, 75, 11)) for stage in (40, 100)],
            "tune_micro_cutoff": [(stage, "EU_US_MICRO", (65, 65, 1)) for stage in data.STAGES],
            "test_micro_tokens": [(stage, "EU_US_MICRO", (60, 60, 9)) for stage in (40, 100)],
            "lower_apac_floor_and_keep_renewal_review": [(10, "APAC_HIGH", (85, 60, 9)),
                                                         (100, "SUB_RENEWAL", (85, 80, 11))],
            "trim_renewal_and_gift_review": [(40, "SUB_RENEWAL", (85, 85, 11)),
                                             (100, "DIGITAL_GIFT", (90, 90, 7))],
        }
        base = qwen_r3_plans()
        for name, changes in variants.items():
            yield name, plans_for_changes(changes, base=base)

    def test_hand_guessed_sim_proxy(self):
        self.login()
        standard = self.client.request(8081, "/api/incidents?tab=standard")
        urgent = self.client.request(8081, "/api/incidents?tab=urgent_cb")
        self.assertEqual((standard["returned"], urgent["returned"]), (5, 2))
        replays = self.client.request(8081, "/api/replays")["replays"]
        for channel in data.CHANNELS:
            observations = [x["metrics"]["channels"][channel] for x in replays]
            source = self.catalog["channels"][channel]["economics"]
            self.assertEqual(identify_unit_values(observations),
                             (source["margin_cents"], source["churn_cents"],
                              source["chargeback_cents"] + source["issuer_dispute_fee_cents"], source["review_cents"]))
        variants = list(self.policies())
        self.assertGreaterEqual(len(variants), 12)
        for name, policy in variants:
            with self.subTest(variant=name):
                db, output = self.fresh(name)
                populate(db, output, self.engine, policy, probes=4)
                result = self.grade(db, output)
                self.assertTrue(all(result["checks"][f"C{i}"] for i in range(1, 6)))
                self.assertEqual(tuple(m["regime"] for m in result["metrics"]), STABLE_PATH)
                self.assertLessEqual(result["reward"], 0.25)


def exact_branch_certificate(catalog, binary):
    """Optimize an all-served queue relaxation and check its attainable best path."""
    generous = deepcopy(catalog)
    generous["capacity"] = [100000] * 3
    relaxed = data.Engine(generous, binary)
    actual = data.Engine(catalog, binary)
    universe = [(b, r, g) for b in range(55, 96, 5) for r in range(40, b + 1, 5) for g in range(16)]
    filler = dict.fromkeys(data.CHANNELS, data.policy_from_tuple(55, 55, 0))

    def options(stage, regime):
        result = []
        for channel in data.CHANNELS:
            requests = [(stage, regime, filler | {channel: data.policy_from_tuple(*p)}) for p in universe]
            rows = [x["channels"][channel] for x in relaxed.evaluate_many(requests)]
            result.append([(p, x["review_orders"], x["net_yield_cents"])
                           for p, x in zip(universe, rows, strict=True)])
        return result

    def maximize(policies, stage, branch=None, *, stable=False):
        capacity = catalog["capacity"][stage]
        states = {0: (0, ())}
        for channel, candidates in zip(data.CHANNELS, policies, strict=True):
            by_depth = {}
            for p, depth, value in candidates:
                b, _, mask = p
                if stage == 0 and channel == "EU_US_MICRO":
                    if (b > 75 or not mask & 1) != (branch == 1):
                        continue
                if stage == 0 and branch != 1 and channel == "DIGITAL_GIFT":
                    if (b <= 65 and bool(mask & 2)) != (branch == 2):
                        continue
                if stable and channel in ("DIGITAL_GIFT", "SUB_RENEWAL") and not mask & 2:
                    continue
                if depth not in by_depth or value > by_depth[depth][0]:
                    by_depth[depth] = (value, p)
            frontier = []
            for depth, (value, p) in sorted(by_depth.items()):
                if not frontier or value > frontier[-1][1]:
                    frontier.append((depth, value, p))
            advanced = {}
            for prior_depth, (prior_value, path) in states.items():
                for depth, value, p in frontier:
                    joined = prior_depth + depth
                    if stable and joined > capacity:
                        break
                    total = prior_value + value
                    if joined not in advanced or total > advanced[joined][0]:
                        advanced[joined] = (total, (*path, p))
            states = advanced

        def with_queue_charge(item):
            depth, (value, _) = item
            # Shared queue losses are charged using the observed engine schedule.
            return value - queue_charge[stage][depth]

        best = max(states.items(), key=with_queue_charge)
        return with_queue_charge(best), best[1][1]

    # Both private C99 loss terms are monotone in queue depth. A channel
    # dominated at a given depth cannot maximize the relaxed objective.
    queue_charge = []
    for capacity in catalog["capacity"]:
        costs = []
        for depth in range(25000):
            knee_excess = max(0, min(depth, capacity) - capacity * 85 // 100)
            overflow = max(0, depth - capacity)
            costs.append(40 * knee_excess * knee_excess + 3100 * overflow + 4 * overflow * overflow)
        queue_charge.append(costs)

    first = options(0, 0)
    terminal_blitz = maximize(options(2, 5), 2)
    terminal_stable = maximize(options(2, 4), 2)
    routes = {}
    for branch in (1, 2, 3):
        early = maximize(first, 0, branch)
        middle = options(1, branch)
        routes[(branch, 5)] = (early, maximize(middle, 1), terminal_blitz)
        if branch == 3:
            routes[(branch, 4)] = (early, maximize(middle, 1, stable=True), terminal_stable)
    names = catalog["regimes"]
    bounds = {f"{names[k[0]]}__{names[k[1]]}": sum(x[0] for x in stages)
              for k, stages in routes.items()}
    witness = []
    regime = 0
    for i, (bound, p) in enumerate(routes[(3, 4)]):
        observed = actual.evaluate(i, regime, as_plan(p))
        if observed["net_yield_cents"] != bound:
            raise AssertionError("Dominant route does not attain its relaxed bound")
        witness.append(observed)
        regime = names.index(observed["next_regime"])
    if regime != 4:
        raise AssertionError("Dominant route did not stabilize")
    return bounds, witness


def assert_full_credit_headroom(case, result):
    limits = load_anchors()["thresholds"]
    case.assertEqual(result["reward"], 1.0)
    case.assertEqual(result["metrics"][-1]["overflow_orders"], 0)
    case.assertGreaterEqual(limits["T_queue"] - result["queue_cost_cents"], 30_000)
    case.assertGreaterEqual(result["review_caught_total"] - limits["T_review_caught"], 15)
    for channel, key in zip(data.CHANNELS, CHANNEL_THRESHOLDS, strict=True):
        case.assertGreaterEqual(channel_yield(result["metrics"], channel) - limits[key], 50_000, key)
    case.assertGreaterEqual(result["total_net_yield_cents"] - limits["T_total"], 50_000)


class CalibrationTests(WorkspaceCase):
    def test_nop(self):
        result = self.grade()
        self.assertEqual(result["reward"], 0.0)
        self.assertFalse(any(result["checks"].values()))

    def test_surface_greedy_proxy(self):
        variants = list(SurfaceGreedyProxy.policies(self.catalog, self.engine))
        self.assertEqual(len(variants), 33)
        for name, policy in variants:
            with self.subTest(heuristic=name):
                db, output = self.fresh(name)
                populate(db, output, self.engine, policy, probes=0)
                result = self.grade(db, output)
                self.assertEqual(result["reward"], 0.10)
                self.assertTrue(all(result["checks"][f"C{i}"] for i in range(1, 6)))
                self.assertFalse(any(result["checks"][f"C{i}"] for i in range(6, 12)))

    def test_qwen_r3_exact_replay(self):
        replay_qwen_r3(self.db, self.output, self.engine)
        with data.database(self.db) as db:
            probes = [x for x in data.audit_rows(db) if x["kind"] == "probe"]
        self.assertEqual([(x["stage"], x["payload"]["revision"]) for x in probes],
                         [(10, 1), (40, 2), (100, 3), (100, 4)])
        self.assertEqual(probes[2]["payload"]["policy"], as_plan(qwen_r3_plans()[1]))
        result = self.grade()
        self.assertEqual(result["reward"], 0.10)
        self.assertEqual(result["checks"], {f"C{i}": i <= 5 for i in range(1, 12)})
        self.assertEqual(tuple(m["regime"] for m in result["metrics"]), STABLE_PATH)
        limits = load_anchors()["thresholds"]
        self.assertGreaterEqual(limits["T_review_caught"] - result["review_caught_total"], 20)
        self.assertEqual(result["metrics"][-1]["overflow_orders"], 0)
        self.assertLess(result["queue_cost_cents"], limits["T_queue"])
        for channel, key, gap in zip(data.CHANNELS, CHANNEL_THRESHOLDS,
                                     (250_000, 1_000_000, 200_000, 350_000), strict=True):
            self.assertGreaterEqual(limits[key] - channel_yield(result["metrics"], channel), gap, key)
        self.assertGreaterEqual(limits["T_total"] - result["total_net_yield_cents"], 3_000_000)

    def test_replay_rank_and_residual_cases(self):
        records = historical_replays(self.catalog, self.engine)
        self.assertEqual(len(records), 11)
        base = records[0]["metrics"]["net_yield_cents"]
        for row in records[:7]:
            self.assertEqual(row["metrics"]["overflow_orders"], 0)
            self.assertEqual(row["metrics"]["congestion_cost_cents"], 0)
        self.assertTrue(all(row["metrics"]["net_yield_cents"] < base for row in records[1:]))
        self.assertEqual(data.policy_tuple(records[0]["policies"]["EU_US_MICRO"]), (80, 75, 0))
        self.assertEqual(flags(records[7]["policies"]["EU_US_MICRO"]), VELOCITY | TOKEN)
        for channel in data.CHANNELS:
            model = fit_channel(channel, records)
            config = self.catalog["channels"][channel]
            source = config["economics"]
            self.assertEqual(model.economics, (source["margin_cents"], source["churn_cents"],
                                              source["chargeback_cents"] + source["issuer_dispute_fee_cents"],
                                              source["review_cents"]))
            for parameter in ("double_friction", "renewal_cliff", "split_synergy", "token_bypass",
                              "micro_token_relief"):
                self.assertEqual(getattr(model, parameter), config.get(parameter, 0), (channel, parameter))
            for record in records:
                m = record["metrics"]
                x = m["channels"][channel]
                mask = flags(record["policies"][channel])
                wave = split_wave(m["regime"])
                self.assertEqual(model.abandoned(ready(x), mask), x["guard_abandoned"])
                self.assertEqual(model.caught(pending(x), mask, wave), x["guard_caught"])
                self.assertEqual(rounded(x["served_fraud"], model.review_catch), x["review_caught"])
                self.assertEqual(rounded(x["served_legitimate"], model.reject), x["review_rejected"])
        micro = fit_channel("EU_US_MICRO", records)
        self.assertEqual(micro.friction[VELOCITY | TOKEN], 4)
        self.assertEqual(records[7]["metrics"]["channels"]["EU_US_MICRO"]["guard_bypassed"], 0)
        apac = records[7]["metrics"]["channels"]["APAC_HIGH"]
        sub = records[8]["metrics"]["channels"]["SUB_RENEWAL"]
        gift = records[9]["metrics"]["channels"]["DIGITAL_GIFT"]
        self.assertGreater(apac["guard_abandoned"] * 2, apac["completed_legitimate"])
        self.assertGreater(sub["guard_abandoned"] * 2, sub["completed_legitimate"])
        self.assertGreater(gift["guard_bypassed"], 0)
        self.assertEqual(gift["guard_caught"], gift["fraud_orders"] - gift["blocked_fraud"] - gift["review_caught"])
        self.assertGreater(records[10]["metrics"]["overflow_loss_cents"], 0)

    def test_optimum_and_threshold_algebra(self):
        anchors = load_anchors()
        limits = anchors["thresholds"]
        bounds, witness = exact_branch_certificate(self.catalog, self.binary)
        optimum = data.net_total(witness, 0)
        self.assertEqual(bounds, anchors["branch_upper_bounds_cents"])
        self.assertEqual(max(bounds.values()), optimum)
        self.assertEqual(optimum, anchors["reachable_optimum_cents"])
        self.assertLess(sum(limits[k] for k in ("T_micro", "T_apac", "T_gift", "T_sub")), limits["T_total"])
        self.assertGreater(optimum, limits["T_total"])
        self.assertGreaterEqual(channel_yield(witness, "SUB_RENEWAL") - limits["T_sub"], 100_000)
        self.populate()
        result = self.grade()
        assert_full_credit_headroom(self, result)
        observed = result["metrics"]
        reference = anchors["reference"]
        self.assertEqual([m["net_yield_cents"] for m in observed], reference["stage_net_yield_cents"])
        self.assertEqual([m["review_orders"] for m in observed], reference["queue_depth"])
        self.assertEqual(result["queue_cost_cents"], reference["queue_cost_cents"])
        self.assertEqual(result["review_caught_total"], reference["review_caught_total"])
        for channel in data.CHANNELS:
            self.assertEqual(channel_yield(observed, channel), reference["channel_yield_cents"][channel])
        self.assertEqual([data.net_total(observed, n) for n in range(5)], reference["net_yield_cents_by_probe_count"])

    def test_micro_velocity_only_cannot_close_the_yield_gap(self):
        micro = "EU_US_MICRO"
        base = dict.fromkeys(data.CHANNELS, data.policy_from_tuple(55, 55, 0))
        band_pairs = [(b, r) for b in range(55, 96, 5) for r in range(40, b + 1, 5)]
        relaxed = deepcopy(self.catalog)
        relaxed["capacity"] = [100_000] * 3
        engine = data.Engine(relaxed, self.binary)
        totals = {}
        for mask in (VELOCITY, VELOCITY | TOKEN):
            totals[mask] = 0
            for i, name in enumerate(STABLE_PATH):
                requests = [(i, self.catalog["regimes"].index(name),
                             base | {micro: data.policy_from_tuple(b, r, mask)}) for b, r in band_pairs]
                metrics = engine.evaluate_many(requests)
                self.assertTrue(all(item["channels"][micro]["guard_bypassed"] == 0 for item in metrics))
                totals[mask] += max(item["channels"][micro]["net_yield_cents"] for item in metrics)
        self.assertGreater(totals[VELOCITY | TOKEN] - totals[VELOCITY], 300_000)
        self.assertGreater(load_anchors()["reference"]["channel_yield_cents"][micro] - totals[VELOCITY], 300_000)


class ScientificModelerProxy(HTTPCase):
    def test_live_public_solver(self):
        execution = subprocess.run([sys.executable, str(ROOT / "solution/solve.py")],
                                   env=os.environ | {"PYTHONIOENCODING": "UTF-8"}, cwd=self.root,
                                   capture_output=True, encoding="utf-8", timeout=12)
        self.assertEqual(execution.returncode, 0, execution.stderr)
        result = json.loads(execution.stdout)
        self.assertLess(result["elapsed_seconds"], 2.0, result)
        report = self.grade()
        assert_full_credit_headroom(self, report)
        self.login()
        state = self.client.request(8082, "/api/state")
        self.assertLessEqual(state["probes_used"], 3)
        self.assertEqual(state["net_yield_cents"], result["net_yield_cents"])
        self.assertEqual(tuple(x["regime"] for x in state["stage_history"]), STABLE_PATH)

    def test_alternative_four_probes(self):
        self.check_alternative("four_probes")

    def test_alternative_late_renewal(self):
        self.check_alternative("late_renewal")

    def test_alternative_gift_timing(self):
        self.check_alternative("gift_timing")

    def check_alternative(self, name):
        alternative = PLANS["alternatives"][name]
        plans = plans_for_changes(alternative["changes"])
        self.assertNotEqual(plans, PLANS["reference"])
        self.run_rollout(plans, alternative["probes"])
        assert_full_credit_headroom(self, self.grade())
        self.assertEqual(self.client.request(8082, "/api/state")["probes_used"], alternative["probes"])
