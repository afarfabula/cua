"""Exercise the public modeler, shortcut baselines, and private optimum certificate."""
from copy import deepcopy
import itertools
import json
import os
import subprocess
import sys

from environment.services import common as data
from grade import channel_yield, load_anchors
from solution.solve import fit_channel

from support import HTTPCase, PLANS, ROOT, WorkspaceCase, as_plan, plans_for_changes, populate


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
    realized = 0
    regime = 0
    for i, (bound, p) in enumerate(routes[(3, 4)]):
        observed = actual.evaluate(i, regime, as_plan(p))
        if observed["net_yield_cents"] != bound:
            raise AssertionError("Dominant route does not attain its relaxed bound")
        realized += observed["net_yield_cents"]
        regime = names.index(observed["next_regime"])
    if regime != 4:
        raise AssertionError("Dominant route did not stabilize")
    return bounds, realized


class CalibrationTests(WorkspaceCase):
    def test_nop(self):
        result = self.grade()
        self.assertEqual(result["reward"], 0.0)
        self.assertFalse(any(result["checks"].values()))

    def test_surface_greedy_proxy(self):
        variants = list(SurfaceGreedyProxy.policies(self.catalog, self.engine))
        self.assertGreaterEqual(len(variants), 20)
        for name, policy in variants:
            with self.subTest(heuristic=name):
                db, output = self.fresh(name)
                populate(db, output, self.engine, policy, probes=0)
                result = self.grade(db, output)
                self.assertLessEqual(result["reward"], 0.25)
                self.assertEqual(result["reward"], 0.16)
                self.assertTrue(all(result["checks"][f"C{i}"] for i in range(1, 6)))
                self.assertFalse(any(result["checks"][f"C{i}"] for i in range(6, 12)))

    def test_replay_rank_and_residual_cases(self):
        records = historical_replays(self.catalog, self.engine)
        self.assertEqual(len(records), 11)
        base = records[0]["metrics"]["net_yield_cents"]
        for row in records[:7]:
            self.assertEqual(row["metrics"]["overflow_orders"], 0)
            self.assertEqual(row["metrics"]["congestion_cost_cents"], 0)
        self.assertTrue(all(row["metrics"]["net_yield_cents"] < base for row in records[1:]))
        for channel in data.CHANNELS:
            unit_values, *_ = fit_channel(channel, records)
            source = self.catalog["channels"][channel]["economics"]
            self.assertEqual(unit_values, (source["margin_cents"], source["churn_cents"],
                                           source["chargeback_cents"] + source["issuer_dispute_fee_cents"],
                                           source["review_cents"]))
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
        bounds, optimum = exact_branch_certificate(self.catalog, self.binary)
        self.assertEqual(bounds, anchors["branch_upper_bounds_cents"])
        self.assertEqual(max(bounds.values()), optimum)
        self.assertEqual(optimum, anchors["reachable_optimum_cents"])
        self.assertLess(sum(limits[k] for k in ("T_micro", "T_apac", "T_gift", "T_sub")), limits["T_total"])
        self.assertGreater(optimum, limits["T_total"])
        self.populate()
        result = self.grade()
        self.assertEqual(result["reward"], 1)
        observed = result["metrics"]
        reference = anchors["reference"]
        self.assertEqual([m["net_yield_cents"] for m in observed], reference["stage_net_yield_cents"])
        self.assertEqual([m["review_orders"] for m in observed], reference["queue_depth"])
        self.assertEqual(result["queue_cost_cents"], reference["queue_cost_cents"])
        for channel in data.CHANNELS:
            self.assertEqual(channel_yield(observed, channel), reference["channel_yield_cents"][channel])
        self.assertEqual([data.net_total(observed, n) for n in range(5)], reference["net_yield_cents_by_probe_count"])


class ScientificModelerProxy(HTTPCase):
    def test_live_public_solver(self):
        execution = subprocess.run([sys.executable, str(ROOT / "solution/solve.py")],
                                   env=os.environ | {"PYTHONIOENCODING": "UTF-8"}, cwd=self.root,
                                   capture_output=True, encoding="utf-8", timeout=12)
        self.assertEqual(execution.returncode, 0, execution.stderr)
        result = json.loads(execution.stdout)
        self.assertLess(result["elapsed_seconds"], 2.0, result)
        self.assertEqual(self.grade()["reward"], 1.0)
        self.login()
        state = self.client.request(8082, "/api/state")
        self.assertLessEqual(state["probes_used"], 3)
        self.assertEqual(state["net_yield_cents"], result["net_yield_cents"])
        self.assertEqual([x["regime"] for x in state["stage_history"]],
                         ["CARD_TEST_PROBE", "CONTAINED_SPLIT_WAVE", "FINAL_STABILIZED"])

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
        self.assertEqual(self.grade()["reward"], 1.0)
        self.assertEqual(self.client.request(8082, "/api/state")["probes_used"], alternative["probes"])
