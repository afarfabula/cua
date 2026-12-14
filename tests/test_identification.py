import itertools
import time

import numpy as np

from cluster_fixture import PROTECTED, ClusterTestCase
import common
import grade
from identification import fit, predict
from init_db import benchmark_payloads
from optimizer import best_layout


class IdentificationTests(ClusterTestCase):
    def benchmarks(self):
        response = self.rack.get("/api/benchmarks")
        response.raise_for_status()
        return response.json()["benchmarks"]

    def test_benchmark_endpoint_is_authenticated_and_complete(self):
        self.rack.cookies.clear()
        self.assertEqual(self.rack.get("/api/benchmarks").status_code, 401)
        user, code = common.get_portal_login()
        self.rack.post("/login", data={"username": user, "password": code},
                       headers={"Accept": "application/json"}).raise_for_status()
        rows = self.benchmarks()
        self.assertEqual([row["bench_id"] for row in rows], [f"BM-{i:02d}" for i in range(1, 17)])
        self.assertEqual({row["telemetry"]["horiz_exhaust_pairs"] for row in rows}, {0, 1, 2, 3, 4})
        html = self.rack.get("/").text
        for row in rows:
            self.assertIn(row["bench_id"], html)
            self.assertNotIn("_internal", row["telemetry"])
            self.assertEqual(row["telemetry"]["monthly_cost_usd"],
                             common.compute_tariff_cost(row["assignments"])["total_monthly_cost_usd"])
        self.assertEqual(self.rack.get("/api/cluster").json()["simulations_used"], 0)

    def test_full_rank_and_held_out_prediction(self):
        model = fit(self.benchmarks())
        self.assertEqual(model.identification_rank, model.parameter_count)
        self.assertEqual(model.thermal_rank, 5)
        held_out = list(itertools.islice(benchmark_payloads(8027), 20))
        raw = [self.engine_result(payload) for payload in held_out]
        fields = ("training_domain_score", "io_domain_score", "thermal_balance_score", "u_total")
        truth = np.array([[row[field] for field in fields] for row in raw])
        costs = [common.compute_tariff_cost(p["assignments"])["total_monthly_cost_usd"] for p in held_out]
        pred = predict(model, held_out, costs, common.BUDGET_CAP_USD)
        rmse = np.sqrt(np.mean(np.square(truth - pred), axis=0))
        print("Held-out RMSE (training, I/O, thermal, utility):", np.round(rmse, 5))
        self.assertTrue(np.all(rmse < .50), rmse)

    def test_regression_solves_one_and_two_claims(self):
        # Both reservations are observed through the real staging workflow before testing
        # counterfactual layouts under each fixed set of observed reservations.
        _, _, report = self.oracle()
        self.assertEqual(report["reward"], 1.)
        model = fit(self.benchmarks())
        ledger = self.finops.get("/api/finops/ledger").json()
        with self.db() as conn:
            claims = [
                dict(r, rdma=False, priority_iops=False) for r in conn.execute(
                    "SELECT rack, bay, shift, team FROM auto_bu_claims ORDER BY run_id")
            ]
            terms = common.build_sim_payload(conn)["negotiated"]
        self.assertEqual(len(claims), 2)
        for count in (1, 2):
            with self.subTest(claims=count):
                start = time.perf_counter()
                protected = [*PROTECTED, *claims[:count]]
                oracle, scores = best_layout(protected, ledger["tariff"], model)
                # A full-credit point with one claim can differ from the utility-only maximizer.
                if count == 1:
                    awarded, _ = best_layout(protected, ledger["tariff"], model, targets=grade.DEFAULT_THRESHOLDS)
                else:
                    awarded = oracle
                elapsed = time.perf_counter() - start
                self.assertLess(elapsed, 2.)
                exact = self.engine_result({"assignments": oracle, "negotiated": terms})
                self.assertTrue(exact["hard_feasible"])
                self.assertAlmostEqual(exact["u_total"], scores[-1], delta=.01)
                with self.db() as conn:
                    conn.executescript("DELETE FROM simulations; DELETE FROM release_commits; DELETE FROM auto_bu_claims;")
                verified = self.install_layout(awarded, count)
                self.assertEqual(verified["reward"], 1.)
                self.assertEqual(verified["checks_summary"]["auto_bu_claims_count"], count)
                print(f"{count} AUTO-BU claims, search {elapsed:.3f}s, exact utility {exact['u_total']:.4f}")
        alternate = [dict(claims[0], bay=claims[1]["bay"]), dict(claims[1], bay=claims[0]["bay"])]
        layout, _ = best_layout([*PROTECTED, *alternate], ledger["tariff"], model)
        result = self.engine_result({"assignments": layout, "negotiated": terms})
        self.assertTrue(result["hard_feasible"])
        for cid, check in grade.PERFORMANCE_CHECKS.items():
            self.assertTrue(check({**result, "all_valid_teams_allocated": True}, grade.DEFAULT_THRESHOLDS[cid])[0], cid)
