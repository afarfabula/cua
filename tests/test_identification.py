"""Check that the archive supports identification independently of the reference fitter."""

from collections import Counter
import unittest

import numpy as np

import support  # Sets the local solution and service import paths.
from catalog import KEYS
from model import Knots, feature_matrix, state_vector
from proxies import fitted_model
from recsys10_store import original_history


def archive_arrays(history):
    actions = np.array([[row["allocation"][key] for key in KEYS] for row in history])
    before = np.stack([state_vector(row["state_before"]) for row in history])
    after = np.stack([state_vector(row["state_after"]) for row in history])
    return actions, before, after


def generic_regressions(history):
    """Fit continuous polynomial, hinge and interaction bases with ordinary least squares."""
    actions, before, after = archive_arrays(history)
    a, b, c, d, e = actions.T
    new, trust, _, _, _, fd, _, seed, regime = before.T
    viral, late, closing = regime == 2, regime >= 3, regime == 4
    before_fatigue = before[:, 2:7]
    load = np.sum(before_fatigue * actions, axis=1)
    concentration = np.sum(actions**2, axis=1)
    pipeline = seed*a
    headline = np.maximum(b-8, 0)**2
    discussion = np.maximum(d-16, 0)**2
    diversity = np.maximum(18-e, 0)**2
    breakdown = {field: np.array([row["t1_breakdown"][field] for row in history])
                 for field in history[0]["t1_breakdown"]}
    reports = breakdown["report_rate_bp"]
    errors = {}
    residual_dof = {}

    def fit(name, matrix, target):
        coefficients, _, rank, _ = np.linalg.lstsq(matrix, target, rcond=None)
        if rank != matrix.shape[1]:
            raise ValueError(f"{name} basis has rank {rank} of {matrix.shape[1]}")
        errors[name] = matrix @ coefficients - target
        residual_dof[name] = len(target) - rank

    fit("t0_clicks", feature_matrix(1, a, b, c, d), [row["t0_clicks"] for row in history])
    fit("report_rate_bp", feature_matrix(1, b, d, e, headline, viral*headline,
                                        discussion, late*discussion, b*d, fd), reports)
    fit("effective_engage", feature_matrix(1, a, b, c, d, np.maximum(d-16, 0), closing*trust),
        breakdown["effective_engage"])
    fit("eco_imbalance_penalty", feature_matrix(1, concentration, load, diversity),
        breakdown["eco_imbalance_penalty"])

    shared = (1, pipeline, viral*pipeline, late*pipeline, closing*pipeline, load, reports)
    fit("new_cohort_net", feature_matrix(*(new*actions.T), *shared), breakdown["new_cohort_net"])
    fit("vet_cohort_net", feature_matrix(*((10000-new)*actions.T), *shared, late*a, late*d),
        breakdown["vet_cohort_net"])
    fit("lag1_report_penalty", feature_matrix(1, reports), breakdown["lag1_report_penalty"])
    errors["lag1_retention"] = errors["new_cohort_net"] + errors["vet_cohort_net"] + errors["lag1_report_penalty"]
    errors["net_value"] = (errors["new_cohort_net"] + errors["vet_cohort_net"]
                           + errors["effective_engage"] - errors["eco_imbalance_penalty"])

    fit("new_share", feature_matrix(new, 1, a, b, c, viral), after[:, 0])
    fit("seed_pool", feature_matrix(seed, 1, a, c, viral*c, late*a), after[:, 7])
    fit("trust", feature_matrix(trust, 1, e, reports), after[:, 1])
    bucket = np.arange(len(KEYS))
    depth_fatigue = (bucket == 0)*np.maximum(actions-28, 0)**2
    discussion_fatigue = (bucket == 3)*late[:, None]*np.maximum(actions-16, 0)**2
    fatigue = feature_matrix(before_fatigue, actions**2, depth_fatigue, discussion_fatigue)
    fit("fatigue", fatigue.reshape(-1, 4), after[:, 2:7].ravel())
    return {name: float(np.sqrt(np.mean(error**2))) for name, error in errors.items()}, residual_dof


class IdentificationTests(unittest.TestCase):
    def test_archive_coverage_and_exact_settlements(self):
        history = original_history()
        actions, before, after = archive_arrays(history)
        self.assertEqual([row["id"] for row in history], [f"EXP-{i:02}" for i in range(1, 19)])
        regimes = before[:, -1]
        self.assertEqual(sorted(Counter(regimes).values()), [4, 4, 5, 5])
        seed_interior = (after[:, 7] > 0) & (after[:, 7] < 5000)
        self.assertGreaterEqual(np.count_nonzero(seed_interior), 15)
        for regime in range(1, 5):
            self.assertGreaterEqual(np.count_nonzero(seed_interior & (regimes == regime)), 3)
        self.assertTrue(np.all((1000 < after[:, 0]) & (after[:, 0] < 6500)))
        self.assertTrue(np.all((0 < after[:, 1:7]) & (after[:, 1:7] < 10000)))
        self.assertGreaterEqual(np.count_nonzero(actions[:, 4] >= 18), 9)
        for bucket, knot in ((0, 28), (1, 8), (3, 16)):
            self.assertTrue(np.any(actions[:, bucket] <= knot))
            self.assertTrue(np.any(actions[:, bucket] > knot))

        model = fitted_model()
        self.assertEqual(model.knots, Knots(28, 8, 16, 18))
        projected = model.step(before, actions)
        np.testing.assert_array_equal(projected.state, after)
        np.testing.assert_array_equal(projected.t0_clicks, [row["t0_clicks"] for row in history])
        for field in history[0]["t1_breakdown"]:
            np.testing.assert_array_equal(getattr(projected, field),
                                          [row["t1_breakdown"][field] for row in history])

        # Compare substantial headline or discussion doses with quiet mixes in their own regime.
        headline_or_debate = (actions[:, 1] >= 18) | (actions[:, 3] >= 26)
        quiet = (actions[:, 1] <= 8) & (actions[:, 3] <= 16)
        self.assertTrue(headline_or_debate[3])  # EXP-04
        for field in ("lag1_retention", "net_value"):
            values = getattr(projected, field)
            for index in np.flatnonzero(headline_or_debate):
                peers = values[quiet & (regimes == regimes[index])]
                self.assertLess(values[index], peers.min(), (history[index]["id"], field))

    def test_generic_regression_without_integer_settlement_helpers(self):
        rmse, residual_dof = generic_regressions(original_history())
        for name, error in rmse.items():
            with self.subTest(metric=name):
                self.assertLess(error, 2.0)
        self.assertGreaterEqual(min(residual_dof.values()), 4)
