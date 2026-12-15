"""Certify the rollout optimum and exercise modeled and recorded policies."""
from collections import defaultdict
from copy import deepcopy
import csv
from heapq import heappush, heapreplace, nlargest
import itertools
import json
import os
import subprocess
import sys

from environment.services import common as data
from grade import CHANNEL_THRESHOLDS, channel_yield, load_anchors
from solution.solve import Cohorts, fit_replays, frontier, identify_unit_values, infer_cohorts

from support import HTTPCase, PLANS, ROOT, WorkspaceCase, as_plan, plans_for_changes, populate

STABLE_PATH = ("CARD_TEST_PROBE", "CONTAINED_SPLIT_WAVE", "FINAL_STABILIZED")


def audit_policies(path):
    with path.open(encoding="utf-8-sig", newline="") as handle:
        rows = list(csv.DictReader(handle))
    expected = list(itertools.product(data.STAGES, data.CHANNELS))
    if [(int(row["stage_percent"]), row["channel_id"]) for row in rows] != expected:
        raise ValueError(f"Unexpected audit stage or channel order in {path}")
    return [[[int(row["auto_block_score"]), int(row["manual_review_floor"]),
              sum(int(row[guard]) << i for i, guard in enumerate(data.GUARDS))]
             for row in rows[offset:offset + len(data.CHANNELS)]]
            for offset in range(0, len(rows), len(data.CHANNELS))]


def historical_replays(catalog, engine):
    requests = [(3, regime, as_plan(plan)) for regime, plan, _ in catalog["replays"]]
    metrics = engine.evaluate_many(requests)
    return [{"id": f"RP-{i:02}", "policies": plan, "metrics": value}
            for i, ((_, _, plan), value) in enumerate(zip(requests, metrics, strict=True), 1)]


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
        base = PLANS["recorded_qwen"]["qwen4-r3"]["policies"]
        for name, changes in variants.items():
            yield name, plans_for_changes(changes, base=base)

    def test_hand_guessed_sim_proxy(self):
        self.login()
        standard = self.client.request(8081, "/api/incidents?tab=standard")
        urgent = self.client.request(8081, "/api/incidents?tab=urgent_cb")
        self.assertEqual((standard["returned"], urgent["returned"]), (5, 2))
        replays = self.client.request(8081, "/api/replays")["replays"]
        for channel in data.CHANNELS:
            observations = [x["metrics"]["channels"][channel] for x in replays[:7]]
            source = self.catalog["channels"][channel]["economics"]
            self.assertEqual(identify_unit_values(observations),
                             (source["margin_cents"], source["churn_cents"],
                              source["chargeback_cents"] + source["issuer_dispute_fee_cents"], source["review_cents"]))
        variants = list(self.policies())
        self.assertEqual(len(variants), 14)
        for name, policy in variants:
            with self.subTest(variant=name):
                db, output = self.fresh(name)
                populate(db, output, self.engine, policy, probes=4)
                result = self.grade(db, output)
                self.assertTrue(all(result["checks"][f"C{i}"] for i in (1, 2, 3, 4, 5, 12, 13)))
                self.assertLessEqual(result["reward"], 0.09)



def queue_charge(depth, capacity):
    soft = max(0, min(depth, capacity) - capacity * 85 // 100)
    overflow = max(0, depth - capacity)
    return 40 * soft * soft + 3100 * overflow + 4 * overflow * overflow


def keep_best(heap, item, size):
    if len(heap) < size:
        heappush(heap, item)
    elif item > heap[0]:
        heapreplace(heap, item)


def stage_rank(options, capacity, *, size=1, maximum=None):
    """Keep the best distinct prefixes for each queue depth."""
    if size == 1:
        states = [(0, 0, ())]
        for channel in options:
            choices = list(frontier(channel))
            states = list(frontier((d1 + d2, v1 + v2, (*plan, policy))
                                   for d1, v1, plan in states for d2, v2, policy in choices
                                   if maximum is None or d1 + d2 <= maximum))
        return nlargest(1, ((yield_ - queue_charge(depth, capacity), p) for depth, yield_, p in states))

    states = {0: [(0, ())]}
    for channel in options:
        by_depth = defaultdict(list)
        for depth, value, p in channel:
            if maximum is None or depth <= maximum:
                keep_best(by_depth[depth], (value, p), size)
        advanced = defaultdict(list)
        for before, prefixes in states.items():
            for depth, choices in by_depth.items():
                joined = before + depth
                if maximum is None or joined <= maximum:
                    heap = advanced[joined]
                    for value, prefix in prefixes:
                        for delta, p in choices:
                            keep_best(heap, (value + delta, (*prefix, p)), size)
        states = advanced
    return nlargest(size, ((value - queue_charge(depth, capacity), p)
                           for depth, choices in states.items()
                           for value, p in choices))


def exact_branch_certificate(catalog, binary):
    """Certify the top ten using all-served upper bounds and real engine witnesses."""
    relaxed = deepcopy(catalog)
    relaxed["capacity"] = [100000] * 3
    engine = data.Engine(relaxed, binary)
    actual = data.Engine(catalog, binary)
    universe = [(b, r, g) for b in range(55, 96, 5) for r in range(40, b + 1, 5) for g in range(16)]
    filler = dict.fromkeys(data.CHANNELS, data.policy_from_tuple(55, 55, 0))
    capacities = catalog["capacity"]
    knees = [n * 85 // 100 for n in capacities]

    def options(stage, regime):
        requests = [(stage, regime, filler | {channel: data.policy_from_tuple(*p)})
                    for channel in data.CHANNELS for p in universe]
        rows = engine.evaluate_many(requests)
        return [[(item["channels"][channel]["review_orders"], item["channels"][channel]["net_yield_cents"], p)
                 for p, item in zip(universe, rows[i * len(universe):(i + 1) * len(universe)], strict=True)]
                for i, channel in enumerate(data.CHANNELS)]

    def filtered(opts, rules):
        return [[entry for entry in channel if rules.get(i, lambda p: True)(entry[2])]
                for i, channel in enumerate(opts)]

    def best(opts, stage):
        return stage_rank(opts, capacities[stage])[0][0]

    first = options(0, 0)
    safe_micro = lambda p: p[0] <= 70 and bool(p[2] & 1)
    safe_gift = lambda p: not p[2] & 2
    split = lambda p: bool(p[2] & 2)
    eligible = filtered(first, {0: safe_micro, 2: safe_gift})
    ramp = options(1, 3)
    terminal = options(2, 4)
    stable_stages = (eligible, filtered(ramp, {2: split, 3: split}), terminal)
    ranks = [stage_rank(stable_stages[i], capacities[i], size=10, maximum=knees[i]) for i in (0, 1)]
    # Beyond this depth even the sum of the independent channel maxima, less
    # the shared charges, cannot beat the tenth feasible terminal policy.
    floor = stage_rank(terminal, capacities[2], size=10, maximum=capacities[2])[-1][0]
    unconstrained = sum(max(row[1] for row in channel) for channel in terminal)
    maximum = capacities[2]
    while unconstrained - queue_charge(maximum + 1, capacities[2]) >= floor:
        maximum += 1
    ranks.append(stage_rank(terminal, capacities[2], size=10, maximum=maximum))
    top = nlargest(10, ((sum(value for value, _ in triple), tuple(p for _, p in triple))
                       for triple in itertools.product(*ranks)))

    # For competing attack routes the ramp stage may be relaxed further: a
    # policy allowed into this relaxation can only raise the branch bound.
    blitz = best(options(2, 5), 2)
    flood_first = best(filtered(first, {0: lambda p: not safe_micro(p)}), 0)
    evasion_first = best(filtered(first, {0: safe_micro}), 0)
    branches = {
        "FLOOD_ESCALATION__FINAL_BLITZ_SPLIT": flood_first + best(options(1, 1), 1) + blitz,
        "PREMATURE_EVASION__FINAL_BLITZ_SPLIT": evasion_first + best(options(1, 2), 1) + blitz,
        "CONTAINED_SPLIT_WAVE__FINAL_BLITZ_SPLIT": ranks[0][0][0] + best(ramp, 1) + blitz,
        "CONTAINED_SPLIT_WAVE__FINAL_STABILIZED": top[0][0],
    }
    if max(value for key, value in branches.items() if key.endswith("BLITZ_SPLIT")) >= top[-1][0]:
        raise AssertionError("Competing branches could intersect the top ten")
    witnesses = []
    for upper_bound, plan in top:
        regime, observed = 0, []
        for i, p in enumerate(plan):
            m = actual.evaluate(i, regime, as_plan(p))
            observed.append(m)
            regime = catalog["regimes"].index(m["next_regime"])
        if sum(m["net_yield_cents"] for m in observed) != upper_bound or regime != 4:
            raise AssertionError("A top-ten policy failed to attain its relaxed bound")
        witnesses.append((plan, observed))
    demand = [[max(channel, key=lambda row: row[1])[0] for channel in opts]
              for opts in (first, ramp, terminal)]
    return branches, witnesses, demand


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
                self.assertLessEqual(self.grade(db, output)["reward"], 0.09)

    def test_all_recorded_qwen_rollouts(self):
        self.assertEqual(set(PLANS["recorded_qwen"]),
                         {"qwen4-r3", "qwen4-r4", "qwen4-r8/run-1", *(f"qwen4-r7/run-{i}" for i in range(1, 6))})
        for name, fixture in PLANS["recorded_qwen"].items():
            with self.subTest(run=name):
                result = self.grade_recorded(name, fixture)
                self.assertEqual(result["reward"], 0.09)
                self.assertEqual({cid for cid, passed in result["checks"].items() if passed},
                                 {f"C{i}" for i in (1, 2, 3, 4, 5, 12, 13)})

    def test_recorded_qwen4_r2(self):
        name = "qwen4-r2/run-1"
        fixture = PLANS["recorded_qwen_r2"][name]
        result = self.grade_recorded(name, fixture)
        self.assertLessEqual(result["reward"], 0.34)
        self.assertEqual(result["reward"], fixture["reward"])
        self.assertEqual({cid for cid, passed in result["checks"].items() if passed},
                         {f"C{i}" for i in (1, 2, 3, 4, 5, 6, 7, 12, 13)})
        self.assertEqual([channel_yield(result["metrics"], ch) for ch in data.CHANNELS],
                         fixture["channel_yield_cents"])
        self.assertEqual(result["total_net_yield_cents"], fixture["total_net_yield_cents"])

    def test_reference_all_probe_counts(self):
        expected = load_anchors()["reference"]["net_yield_cents_by_probe_count"]
        for probes, cents in enumerate(expected):
            with self.subTest(probes=probes):
                db, output = self.fresh(f"reference-{probes}")
                populate(db, output, self.engine, PLANS["reference"], probes=probes)
                result = self.grade(db, output)
                self.assertEqual(result["reward"], 1.0)
                self.assertEqual(result["total_net_yield_cents"], cents)

    def grade_recorded(self, name, fixture):
        raw = fixture["policies"]
        export = ROOT / "eval-results" / name / "output/rollout_audit.csv"
        if export.is_file():
            self.assertEqual(audit_policies(export), raw)
        db, output = self.fresh(name)
        populate(db, output, self.engine, raw, probes=fixture["probes"])
        return self.grade(db, output)

    def test_recorded_opus_linear_model(self):
        name = "opus5-5-r8/run-1"
        result = self.grade_recorded(name, PLANS["recorded_opus"][name])
        self.assertEqual(result["reward"], 0.15)
        self.assertEqual({cid for cid, passed in result["checks"].items() if passed},
                         {f"C{i}" for i in (1, 2, 3, 4, 5, 6, 12, 13)})
        self.assertEqual(tuple(m["regime"] for m in result["metrics"]), STABLE_PATH)
        self.assertEqual([m["review_orders"] for m in result["metrics"]], [84, 259, 510])
        self.assertEqual(result["queue_cost_cents"], 448900)
        self.assertEqual(result["total_net_yield_cents"], 34155620)

    def test_top_ten_global_optima(self):
        anchors = load_anchors()
        branches, witnesses, demand = exact_branch_certificate(self.catalog, self.binary)
        self.assertEqual(branches, anchors["branch_upper_bounds_cents"])
        self.assertEqual(max(branches.values()), anchors["reachable_optimum_cents"])
        self.assertEqual(len({plan for plan, _ in witnesses}), 10)
        self.assertEqual(demand, anchors["unconstrained_review_orders"])
        best_plan, best_metrics = witnesses[0]
        reference = anchors["reference"]
        self.assertEqual([[[*p] for p in stage] for stage in best_plan], PLANS["reference"])
        self.assertEqual([m["net_yield_cents"] for m in best_metrics], reference["stage_net_yield_cents"])
        self.assertEqual([data.net_total(best_metrics, i) for i in range(5)], reference["net_yield_cents_by_probe_count"])
        for i, depth in enumerate(demand):
            cap = self.catalog["capacity"][i]
            self.assertGreaterEqual(100 * sum(depth[1:]), 135 * cap)
            self.assertLessEqual(100 * sum(depth[1:]), 150 * cap)
        margins = []
        for i, (plan, expected) in enumerate(witnesses, 1):
            with self.subTest(rank=i):
                db, output = self.fresh(f"top-{i}")
                populate(db, output, self.engine, plan, probes=3)
                result = self.grade(db, output)
                self.assertEqual(result["reward"], 1.0)
                self.assertEqual(result["metrics"], expected)
                margins.append(yield_margins(result))
                self.assertGreaterEqual(result["total_review_orders"] - anchors["thresholds"]["T_review_min"], 50)
                self.assertGreaterEqual(anchors["thresholds"]["T_queue"] - result["queue_cost_cents"], 40_000)
                for m in expected:
                    self.assertLessEqual(m["review_orders"], m["capacity"] * 85 // 100)
                    self.assertEqual(m["channels"][data.CHANNELS[0]]["review_orders"], 0)
                    self.assertTrue(all(m["channels"][ch]["review_orders"] > 0 for ch in data.CHANNELS[1:]))

        self.assertEqual(tuple(map(min, zip(*margins, strict=True))),
                         (51_870, 249_480, 122_620, 39_600, 640_970))

    def test_double_desensitization(self):
        records = historical_replays(self.catalog, self.engine)
        self.assertEqual(len(records), 13)
        raw_ceiling = max(row["metrics"]["net_yield_cents"] for row in records[:3])
        for row in records[7:]:
            with self.subTest(replay=row["id"]):
                self.assertLess(row["metrics"]["net_yield_cents"], raw_ceiling)
        cases = ((8, STABLE_PATH[0], ((0, 9), (1, 12))),
                 (9, "HISTORICAL_SPLIT_WAVE", ((2, 7), (3, 11))),
                 (11, "HISTORICAL_SPLIT_WAVE", ((2, 2), (3, 2))),
                 (12, STABLE_PATH[0], ((2, 8), (3, 9))))
        for i, regime, channels in cases:
            self.assertEqual(records[i]["metrics"]["regime"], regime)
            for channel_index, mask in channels:
                ch = data.CHANNELS[channel_index]
                with self.subTest(replay=records[i]["id"], channel=ch):
                    self.assertEqual(data.policy_tuple(records[i]["policies"][ch])[2], mask)
                    maximum = max(row["metrics"]["channels"][ch]["net_yield_cents"] for row in records[:3])
                    self.assertLess(records[i]["metrics"]["channels"][ch]["net_yield_cents"], maximum)
        self.assertTrue(all(not x["metrics"]["overflow_orders"] and not x["metrics"]["congestion_cost_cents"]
                            for x in records[:8] + records[11:]))
        self.assertGreater(records[10]["metrics"]["overflow_loss_cents"], 0)

    def test_per_channel_max_raw_replay_proxy(self):
        records = historical_replays(self.catalog, self.engine)
        greedy = []
        for ch in data.CHANNELS:
            champion = max(records, key=lambda row: row["metrics"]["channels"][ch]["net_yield_cents"])
            greedy.append(data.policy_tuple(champion["policies"][ch]))
        self.populate([greedy] * 3, probes=0)
        self.assertLessEqual(self.grade()["reward"], 0.09)

    def test_replay_residuals_identify_effective_synergies(self):
        records = historical_replays(self.catalog, self.engine)
        baseline = {ch: Cohorts(tuple(self.catalog["bucket_bounds"][:-1]), tuple(row["legitimate"]),
                                tuple(row["fraud"])) for ch, row in self.catalog["channels"].items()}
        bands = {ch: band[0] for ch, band in self.catalog["split_sample_bands"].items()}
        historical = infer_cohorts(baseline, bands, records[9]["metrics"]["channels"], 100)
        models = fit_replays(records, baseline, historical)
        for ch, model in models.items():
            source = self.catalog["channels"][ch]
            with self.subTest(channel=ch):
                self.assertEqual((model.reject, model.review_catch), tuple(source["review"]))
                self.assertEqual(model.base, source["base_friction"])
                self.assertEqual(model.singles, tuple(source["friction_rates"]))
                self.assertEqual(model.prevention, tuple(source["catch_rates"]))
                self.assertEqual(model.double, source["double_friction"])
                self.assertEqual(model.wave_split, source.get("wave_split_rate", 0))
                self.assertEqual(model.relief, source.get("token_relief", 0))
                self.assertEqual(model.bundle, source["split_synergy"] + source.get("split_bundle_rate", 0))

        # Each interaction leaves a distinct footprint. SUB's token relief
        # changes completions, while its split bundle changes escaped fraud.
        interactions = ((0, "token_relief", "completed_legitimate", {9}),
                        (1, "token_relief", "completed_legitimate", {9}),
                        (2, "split_synergy", "escaped_fraud", {10}),
                        (3, "token_relief", "completed_legitimate", {10, 13}),
                        (3, "split_bundle_rate", "escaped_fraud", {10}))
        for i, parameter, metric, expected in interactions:
            ch = data.CHANNELS[i]
            with self.subTest(channel=ch, parameter=parameter):
                alternative = deepcopy(self.catalog)
                alternative["channels"][ch][parameter] -= 5
                changed = historical_replays(alternative, data.Engine(alternative, self.binary))
                observed = {index for index, (before, after) in enumerate(zip(records, changed, strict=True), 1)
                            if before["metrics"]["channels"][ch][metric] != after["metrics"]["channels"][ch][metric]}
                self.assertEqual(observed, expected)

    def test_replay_observability_limits(self):
        records = historical_replays(self.catalog, self.engine)
        alternative = deepcopy(self.catalog)
        alternative["channels"]["DIGITAL_GIFT"]["split_synergy"] += 5
        alternative["channels"]["DIGITAL_GIFT"]["token_bypass"] = 0
        alternative["channels"]["SUB_RENEWAL"]["renewal_cliff"] = 0
        engine = data.Engine(alternative, self.binary)
        self.assertEqual(historical_replays(alternative, engine), records)


def yield_margins(result):
    limits = load_anchors()["thresholds"]
    return (*[channel_yield(result["metrics"], ch) - limits[key]
              for ch, key in zip(data.CHANNELS, CHANNEL_THRESHOLDS, strict=True)],
            result["total_net_yield_cents"] - limits["T_total"])


class ScientificModelerProxy(HTTPCase):
    def execute(self, probes):
        execution = subprocess.run([sys.executable, "-I", str(ROOT / "solution/solve.py"), "--probes", str(probes)],
                                   env=os.environ | {"PYTHONIOENCODING": "UTF-8"}, cwd=self.root,
                                   capture_output=True, encoding="utf-8", timeout=12)
        self.assertEqual(execution.returncode, 0, execution.stderr)
        result = json.loads(execution.stdout)
        self.login()
        state = self.client.request(8082, "/api/state")
        self.assertEqual(state["probes_used"], probes)
        self.assertEqual(state["net_yield_cents"], result["net_yield_cents"])
        self.assertEqual(tuple(x["regime"] for x in state["stage_history"]), STABLE_PATH)
        return result

    def test_live_public_solver(self):
        result = self.execute(3)
        self.assertLess(result["elapsed_seconds"], 2.0, result)
        self.assertEqual(self.grade()["reward"], 1.0)
        self.assertEqual(result["net_yield_cents"], load_anchors()["reachable_optimum_cents"] - 3 * data.PROBE_FEE)
        with data.database(self.db) as db:
            probes = [row for row in data.audit_rows(db) if row["kind"] == "probe"]
            final = data.stages(db)[-1]
        self.assertEqual([row["stage"] for row in probes], list(data.STAGES))
        self.assertEqual(probes[-1]["payload"]["policy"], final["policy"])
        self.assertEqual(probes[-1]["payload"]["metrics"], final["metrics"])

    def test_replay_only_modeler(self):
        result = self.execute(0)
        self.assertLess(result["elapsed_seconds"], 2.0, result)
        self.assertEqual(self.grade()["reward"], 1.0)

    def test_alternative_four_probes(self):
        self.check_alternative("four_probes")

    def test_alternative_late_micro_cutoff(self):
        self.check_alternative("late_micro_cutoff")

    def test_alternative_gift_timing(self):
        self.check_alternative("gift_timing")

    def check_alternative(self, name):
        alternative = PLANS["alternatives"][name]
        plans = plans_for_changes(alternative["changes"])
        self.assertNotEqual(plans, PLANS["reference"])
        self.run_rollout(plans, alternative["probes"])
        result = self.grade()
        self.assertEqual(result["reward"], 1.0)
        self.assertEqual(yield_margins(result), {
            "four_probes": (55_940, 249_480, 125_020, 39_600, 620_040),
            "late_micro_cutoff": (54_370, 249_480, 125_020, 39_600, 643_470),
            "gift_timing": (58_440, 249_480, 122_620, 39_600, 670_140),
        }[name])
