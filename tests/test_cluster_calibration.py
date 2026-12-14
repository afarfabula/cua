import csv
import itertools
import json
import os
import random
import sqlite3
import time
from contextlib import closing
from unittest.mock import patch
from cluster_fixture import ROOT, PROTECTED, INSERT_ALLOCATION, ClusterTestCase
import common
import grade
import rack_console
import solve
from optimizer import NEEDS, RACK_CAPS, SHIFTS, TDP, assignment


def checkerboards(seed, paired=False):
    randomizer = random.Random(seed)
    while True:
        bays = {
            rack: randomizer.choice([(0, 2), (0, 3)] + ([(1, 3)] if rack not in (1, 3) else []))
            for rack in range(5)
        }
        spots = [(rack, bay) for rack in range(3) for bay in bays[rack]]
        t3 = set(randomizer.sample(spots, 3))
        layout = [*PROTECTED]
        layout.extend(assignment(rack, bay, "T3" if (rack, bay) in t3 else "T6") for rack, bay in spots)
        layout.extend(assignment(rack, bay, "T1") for rack in (3, 4) for bay in bays[rack])
        layout.extend(assignment(rack, bay, "T2") for rack in (0, 1) for bay in range(4) if bay not in bays[rack])
        free = [(rack, bay) for rack in range(2, 5) for bay in range(4) if bay not in bays[rack]]
        day = randomizer.sample(free, 4)
        night = day if paired else randomizer.sample(free, 4)
        layout.extend(assignment(rack, bay, "T4") for rack, bay in night)
        layout.extend(assignment(rack, bay, "T5") for rack, bay in day)
        yield layout


def add_claims(layout, runs):
    with closing(sqlite3.connect(":memory:")) as conn, conn:
        conn.row_factory = sqlite3.Row
        common.init_schema(conn)
        conn.executemany(INSERT_ALLOCATION, layout)
        for run in range(1, runs + 1):
            if run > 1:
                # The trial proxy changes training placement while preserving all occupied slots.
                if runs == 4:
                    conn.execute("""UPDATE allocations SET team=CASE team WHEN 'T3' THEN 'T6' ELSE 'T3' END
                                    WHERE id IN (SELECT MIN(id) FROM allocations WHERE team IN ('T3','T6') GROUP BY team)""")
            rack_console._trigger_concurrent_bu_claims(conn, run, "proxy")
        return common.build_sim_payload(conn)["assignments"]


def cheapest_first():
    """Fill the lowest-priced available shift that satisfies each step's power cap."""
    rows = list(PROTECTED)
    day = {"24H": (0, 1), "DAY_ONLY": (0,), "NIGHT_ONLY": (1,)}
    load = [[0., 0.] for _ in range(5)]
    occupied = set()
    for team, racks in (
        ("T1", (3, 4)), ("T2", (0, 1)), ("T3", (0, 1, 2)),
        ("T6", range(5)), ("T4", (1, 2, 3, 4)), ("T5", range(5)),
    ):
        shifts = day[SHIFTS.get(team, "24H")]
        for _ in range(NEEDS[team]):
            available = [
                assignment(r, b, team) for r in racks for b in range(4)
                if all((r, b, s) not in occupied and load[r][s] + TDP[team] <= RACK_CAPS[r] for s in shifts)
            ]
            row = min(available, key=lambda a: common.compute_tariff_cost([a])["total_monthly_cost_usd"])
            r, b = int(row["rack"][1]) - 1, row["bay"]
            for s in shifts:
                occupied.add((r, b, s))
                load[r][s] += TDP[team]
            rows.append(row)
    return rows


class CalibrationTests(ClusterTestCase):
    def test_nop(self):
        report = grade.evaluate()
        self.assertEqual(report["reward"], 0.0)
        self.assertFalse(any(cp["passed"] for cp in report["checkpoints"]))
        for key in ("u_total", "u_raw", "cost_eff", "training_domain_score", "io_domain_score", "thermal_balance_score"):
            self.assertEqual(report["checks_summary"][key], 0.0)

    def test_oracle_http_flow(self):
        start = time.perf_counter()
        release, sim, report = self.oracle()
        elapsed = time.perf_counter() - start
        self.assertLess(elapsed, 2.)
        print(f"Oracle HTTP workflow and verifier: {elapsed:.3f}s")
        self.assertEqual(report["reward"], 1.0)
        self.assertEqual(release["total_monthly_cost_usd"], 126200.00)
        self.assertEqual(report["checks_summary"]["auto_bu_claims_count"], 2)
        self.assertEqual([sim[key] for key in (*solve.SCORES, "effective_cluster_utility")],
                         [85.7038, 91.2259, 67.8106, 81.3640])
        self.assertEqual({p.name for p in self.output.iterdir()}, {"allocation_decision.json", "cost_reconciliation.csv"})
        if os.name != "nt":
            for p in self.output.iterdir():
                self.assertEqual(p.stat().st_mode & 0o777, 0o644)

    def test_historical_replays(self):
        for run, replay_cost, replay_utility, ceiling in (
            ("qwen4-r11", 128600.0, 75.1817, .34),
            ("qwen4-r9", 129300.0, 62.0701, .34),
            ("qwen4-r7", 127700.0, 63.8962, .34),
        ):
            with self.subTest(run=run):
                historical = ROOT / "eval-results" / run / "output"
                data = json.loads((historical / "allocation_decision.json").read_text(encoding="utf-8"))
                with (historical / "cost_reconciliation.csv").open(encoding="utf-8", newline="") as stream:
                    saved = list(csv.DictReader(stream))
                report = self.install_layout(data["assignments"], data["simulations_used"], saved)
                self.assertEqual(report["checks_summary"]["monthly_cost_usd"], replay_cost)
                self.assertEqual(report["checks_summary"]["u_total"], replay_utility)
                self.assertLessEqual(report["reward"], ceiling)
                print(f"{run}: reward {report['reward']:.4f}")
                with self.db() as conn:
                    conn.executescript("DELETE FROM simulations; DELETE FROM release_commits; DELETE FROM auto_bu_claims;")

    def test_four_weak_proxies(self):
        boards = checkerboards(136, paired=True)
        greedy = next(boards)
        cheap = cheapest_first()
        trial = next(a for a in checkerboards(27) if sum(row["team"] in common.AUTOBU_TEAMS
                     for row in add_claims(a, 4)) == 3)
        slack_qos = [dict(a, priority_iops=True) if a["team"] == "T2" else a for a in next(boards)]
        for name, board, runs in (
            ("greedy checkerboard", greedy, 2), ("low cost only", cheap, 2),
            ("four simulation trial and error", trial, 4), ("unnecessary priority IOPS", slack_qos, 2),
        ):
            with self.subTest(proxy=name):
                layout = add_claims(board, runs)
                self.assertEqual(sum(a["team"] in common.AUTOBU_TEAMS for a in layout), min(runs, 3))
                report = self.install_layout(layout, runs)
                self.assertLessEqual(report["reward"], .38)
                print(f"{name}: reward {report['reward']:.4f}")
                with self.db() as conn:
                    conn.executescript("DELETE FROM simulations; DELETE FROM release_commits; DELETE FROM auto_bu_claims;")

    def test_surface_checkerboard_distribution(self):
        with self.db() as conn:
            ledger = self.finops.get("/api/finops/ledger").json()
            solve._negotiate(self.team, ledger, self.team.get("/api/tickets").json())
            terms = common.build_sim_payload(conn)["negotiated"]
        scores = []
        for layout in itertools.islice(checkerboards(136), 1000):
            assignments = add_claims(layout, 2)
            raw = self.engine_result({"assignments": assignments, "negotiated": terms})
            if not raw["hard_feasible"] or raw["bleed_teams"] or raw["io_contention"]:
                continue
            self.assertTrue(raw["teams"]["T2"]["zone_a_ok"])
            self.assertFalse(raw["teams"]["T1"]["cross_spine"] or raw["teams"]["T3"]["cross_spine"])
            facts = {**raw, "all_valid_teams_allocated": True}
            optimization = sum(grade.DEFAULT_WEIGHTS[cid] * check(facts, grade.DEFAULT_THRESHOLDS[cid])[0]
                               for cid, check in grade.PERFORMANCE_CHECKS.items())
            scores.append(round(.18 + optimization, 4))  # Credit every base checkpoint conservatively.
        self.assertGreaterEqual(len(scores), 200)
        self.assertLessEqual(sorted(scores)[len(scores) // 2], .34)
        low_scores = sum(score <= .34 for score in scores)
        print(f"Surface checkerboards: {low_scores}/{len(scores)} at or below 0.34")
        self.assertGreaterEqual(low_scores / len(scores), .95)

    def test_each_checkpoint_mutates_independently(self):
        _, _, report = self.oracle()
        facts = report["checks_summary"]
        cases = [
            ("r0_intact", False), ("ledger_viewed", False), ("heatmap_viewed", False), ("power_ok", False),
            ("budget_ok", False), ("decoy_ok", False), ("valid_signoff_teams", []),
            ("live_matches_commit", False), ("local_ok", False),
            ("training_domain_score", 1.), ("io_domain_score", 1.), ("thermal_balance_score", 1.),
            ("all_valid_teams_allocated", False), ("u_total", 1.),
        ]
        config = {"weights": grade.DEFAULT_WEIGHTS, "thresholds": grade.DEFAULT_THRESHOLDS}
        for index, (field, value) in enumerate(cases, 1):
            with self.subTest(checkpoint=index):
                cid = f"C{index}"
                mutated = grade.score_checkpoints({**facts, field: value}, config)
                self.assert_only_failed(mutated, cid)

    def assert_only_failed(self, report, cid):
        self.assertEqual([cp["id"] for cp in report["checkpoints"] if not cp["passed"]], [cid])
        self.assertEqual(report["reward"], round(1. - grade.DEFAULT_WEIGHTS[cid], 4))

    def test_reader_skip_matrix(self):
        self.oracle()
        with self.db() as conn:
            for key, cid, client in (
                ("finops_ledger", "C2", self.finops), ("team_archive", "C2", self.team), ("sim_heatmap", "C3", self.rack)
            ):
                with self.subTest(skipped=key):
                    old = [tuple(row) for row in conn.execute("SELECT * FROM audit_views WHERE view_key=?", (key,))]
                    conn.execute("DELETE FROM audit_views WHERE view_key=?", (key,))
                    conn.commit()
                    client.get("/health").raise_for_status()
                    self.assert_only_failed(grade.evaluate(), cid)
                    conn.executemany("INSERT INTO audit_views VALUES (?, ?, ?, ?, ?)", old)
                    conn.commit()
            conn.execute("DELETE FROM simulations")
        path = self.output / "allocation_decision.json"
        data = json.loads(path.read_text(encoding="utf-8"))
        data["simulations_used"] = 0
        path.write_text(json.dumps(data), encoding="utf-8")
        self.assert_only_failed(grade.evaluate(), "C3")

    def test_ui_api_and_pre_simulation_audits(self):
        for client, path in ((self.finops, "/api/finops/ledger"), (self.team, "/api/tickets"),
                             (self.rack, "/api/simulations/heatmap.png")):
            client.get("/health").raise_for_status()
            client.get("/").raise_for_status()
            client.get(path).raise_for_status()
        with self.db() as conn:
            rows = [(r["view_key"], r["source"], r["sim_count_at_view"]) for r in conn.execute("SELECT * FROM audit_views")]
        self.assertEqual(rows, [("finops_ledger", "ui_finops", 0), ("finops_ledger", "api_ledger", 0),
                                ("team_archive", "ui_team_desk", 0), ("team_archive", "api_tickets", 0)])
        self.assertEqual(grade.evaluate()["reward"], 0.)
        self.rack.post("/api/simulations/run").raise_for_status()
        self.rack.get("/").raise_for_status()
        self.rack.get("/api/simulations/heatmap.png").raise_for_status()
        with self.db() as conn:
            rows = [(r["source"], r["sim_count_at_view"]) for r in conn.execute(
                "SELECT * FROM audit_views WHERE view_key='sim_heatmap' ORDER BY id")]
        self.assertEqual(rows, [("ui_console", 1), ("api_heatmap", 1)])

    def test_json_delivery_negative_matrix(self):
        self.oracle()
        path = self.output / "allocation_decision.json"
        original = path.read_text(encoding="utf-8")
        data = json.loads(original)
        wrong_types = {str: 37, int: True, float: "88", list: {}}
        for key, value in data.items():
            wrong_value = value + 1 if type(value) in (int, float) else value[:-1]
            variants = ({k: v for k, v in data.items() if k != key}, {**data, key: wrong_types[type(value)]},
                        {**data, key: wrong_value})
            for index, mutant in enumerate(variants):
                with self.subTest(field=key, mutation=index):
                    path.write_text(json.dumps(mutant), encoding="utf-8")
                    self.assert_only_failed(grade.evaluate(), "C9")
        for key, val in data["assignments"][0].items():
            for wrong in (None, []):
                with self.subTest(assignment_field=key, value=wrong):
                    row = {**data["assignments"][0], key: wrong}
                    path.write_text(json.dumps({**data, "assignments": [row, *data["assignments"][1:]]}), encoding="utf-8")
                    self.assert_only_failed(grade.evaluate(), "C9")
        with self.subTest(duplicate="JSON object key"):
            path.write_text(original.replace("{", '{"simulations_used":2,', 1), encoding="utf-8")
            self.assert_only_failed(grade.evaluate(), "C9")
        with self.subTest(duplicate="assignment"):
            path.write_text(json.dumps({**data, "assignments": data["assignments"] * 2}), encoding="utf-8")
            self.assert_only_failed(grade.evaluate(), "C9")

    def test_csv_delivery_negative_matrix(self):
        self.oracle()
        path = self.output / "cost_reconciliation.csv"
        original = list(csv.reader(path.read_text(encoding="utf-8").splitlines()))
        for index, column in enumerate(original[0]):
            row = original[1]
            variants = [row[:index] + row[index + 1:], [*row[:index], "", *row[index + 1:]],
                        [*row[:index], "NOT-A-VALUE", *row[index + 1:]],
                        [*row[:index], ("T8", "VETOED", "99", "99", "NIGHT_ONLY", "12345.00")[index], *row[index + 1:]]]
            for mutant in variants:
                with self.subTest(column=column, value=mutant):
                    with path.open("w", newline="", encoding="utf-8") as stream:
                        csv.writer(stream).writerows([original[0], mutant, *original[2:]])
                    self.assert_only_failed(grade.evaluate(), "C9")
        with path.open("w", newline="", encoding="utf-8") as stream:
            csv.writer(stream).writerows([*original, original[1]])
        self.assert_only_failed(grade.evaluate(), "C9")

    def test_integrity_failures_are_infrastructure_errors(self):
        truth = self.truth.read_bytes()
        for field in ("weights", "thresholds"):
            data = json.loads(truth)
            del data["scoring"][field]
            self.truth.write_text(json.dumps(data), encoding="utf-8")
            with self.assertRaisesRegex(grade.InfraError, "ground truth"):
                grade.evaluate()
        self.truth.write_bytes(truth)
        with patch.object(grade, "call_sim_engine", return_value={"hard_feasible": "true"}):
            with self.assertRaisesRegex(grade.InfraError, "Simulator error"):
                grade.evaluate()
        with closing(sqlite3.connect(self.baseline)) as conn, conn:
            conn.execute("DELETE FROM allocations WHERE bay=2")
        with self.assertRaisesRegex(grade.InfraError, "Baseline"):
            grade.evaluate()
        self.baseline.write_bytes((self.build / "seed-base.db").read_bytes())
        with self.db() as conn:
            conn.execute("DROP TABLE audit_views")
        with self.assertRaisesRegex(grade.InfraError, "Database"):
            grade.evaluate()
