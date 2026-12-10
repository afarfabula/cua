"""Reference objective, short-sighted baselines and local trajectory alternatives."""

from functools import lru_cache
from itertools import product

import numpy as np

from engine import run
from model import BUCKETS, MarkovModel, feature_matrix, plan, rollout, safe, state_vector
from recsys10_store import original_history


STATIC_VARIANTS = (
    (18, 18, 18, 18, 18), (20, 16, 18, 16, 20), (20, 17, 19, 15, 19),
    (17, 17, 18, 18, 20), (21, 14, 20, 15, 20), (22, 13, 20, 15, 20),
    (24, 12, 22, 12, 20), (23, 11, 23, 16, 17), (21, 12, 23, 14, 20),
    (17, 16, 21, 16, 20), (24, 10, 26, 12, 18),
)

REAL_OPUS55_R6_1 = (
    (16, 0, 38, 12, 24), (19, 0, 36, 10, 25), (34, 0, 25, 8, 23), (38, 0, 18, 11, 23),
)

REAL_QWEN4_V020_RUNS = {
    "r6-cc-qwen4-1": (
        (26, 0, 32, 6, 26), (30, 0, 28, 6, 26), (34, 0, 30, 10, 16), (16, 4, 38, 6, 26),
    ),
    "r7-cc-qwen4-1": (
        (26, 2, 34, 8, 20), (26, 2, 34, 8, 20), (28, 2, 34, 8, 18), (30, 2, 24, 6, 28),
    ),
    "r7-cc-qwen4-2": (
        (10, 6, 40, 10, 24), (14, 0, 26, 18, 32), (30, 0, 30, 6, 24), (32, 4, 34, 6, 14),
    ),
    "r7-cc-qwen4-3": (
        (24, 4, 30, 8, 24), (20, 4, 28, 12, 26), (32, 4, 24, 6, 24), (28, 6, 22, 8, 26),
    ),
    "r7-cc-qwen4-4": (
        (20, 1, 36, 7, 26), (14, 0, 37, 13, 26), (32, 6, 27, 0, 25), (36, 8, 25, 0, 21),
    ),
}


@lru_cache(maxsize=1)
def fitted_model():
    return MarkovModel.fit(original_history())


@lru_cache(maxsize=1)
def opening_state():
    return state_vector(run("--initial"))


@lru_cache(maxsize=1)
def scientific_modeler():
    return model_predictive_schedule(fitted_model())


def model_predictive_schedule(model):
    observed_model = fitted_model()
    state = opening_state()
    history = []
    allocation = []
    warm = None
    for horizon in range(4, 0, -1):
        schedule = plan(model, state, horizon, previous=history, initial=warm)
        step = observed_model.step(state, schedule[0])
        history.append(step)
        allocation.append(schedule[0])
        state = step.state
        warm = schedule[1:]
    return np.stack(allocation)


def approx_strong_modeler(seed=8):
    model = fitted_model()
    random = np.random.default_rng(seed)
    noisy = {name: values * random.uniform(.95, 1.05, values.shape)
             for name, values in model.coefficients.items()}
    # Preserve the observed carry-over of state levels. Perturb their increments.
    for field in ("new_share", "seed_pool", "trust"):
        noisy[field][0] = model.coefficients[field][0]
    return model_predictive_schedule(MarkovModel(noisy, model.knots))


def myopic_click_chaser():
    model = fitted_model()
    candidates = np.eye(5, dtype=np.int64)*90
    clicks = model.step(opening_state(), candidates).t0_clicks
    return [candidates[np.argmax(clicks)]]*4


def static_balanced():
    return [[allocation]*4 for allocation in STATIC_VARIANTS]


def copy_best_history():
    best = max(original_history(), key=lambda row: row["t1_breakdown"]["net_value"])
    return [tuple(best["allocation"][key] for key in BUCKETS)]*4


def handcrafted_heuristic():
    return [
        (25, 8, 24, 13, 20), (25, 8, 24, 13, 20),
        (28, 6, 22, 14, 20), (29, 5, 21, 15, 20),
    ]


def real_qwen4_replay():
    return [(20, 6, 30, 12, 22), (14, 6, 30, 20, 20), (38, 6, 12, 16, 18), (12, 6, 26, 16, 30)]


@lru_cache(maxsize=1)
def all_health_actions():
    """Enumerate every integer action satisfying the allocation redlines."""
    bcd = np.indices((46, 46, 46)).reshape(3, -1).T
    subtotal = bcd.sum(axis=-1)
    squares = (bcd*bcd).sum(axis=-1)
    actions = []
    for a in range(46):
        e = 90-a-subtotal
        allowed = (e >= 0) & (e <= 45) & (squares+a*a+e*e <= 2430)
        actions.append(np.column_stack((np.full(allowed.sum(), a), bcd[allowed], e[allowed])))
    return np.concatenate(actions)


def one_step_greedy():
    model = fitted_model()
    state = opening_state()
    choices = all_health_actions()
    schedule = []
    for _ in range(4):
        outcome = model.step(state, choices)
        best = np.argmax(np.where(safe(outcome), outcome.net_value, -10_000_000))
        schedule.append(choices[best])
        state = outcome.state[best]
    return schedule


def linear_ols_only():
    history = original_history()
    actions = np.array([[row["allocation"][k] for k in BUCKETS] for row in history])
    regimes = [row["state_before"]["regime"] for row in history]
    design = feature_matrix(1, *actions.T, regimes)
    targets = [[row["t1_breakdown"][name] for name in ("net_value", "report_rate_bp")]
               for row in history]
    coefficients = np.linalg.lstsq(design, targets, rcond=None)[0]
    choices = all_health_actions()
    schedule = []
    # No modeled state carries over, so the four-day sum separates by day.
    for day in range(1, 5):
        net, report = (feature_matrix(1, *choices.T, day) @ coefficients).T
        allowed = report <= 380
        best = np.argmax(np.where(allowed, net, -np.inf)) if np.any(allowed) else np.argmin(report)
        schedule.append(choices[best])
    return np.stack(schedule)


def open_loop_baseline_regime():
    class BaselineOnly(MarkovModel):
        def step(self, state, weights):
            baseline = state.copy()
            baseline[..., -1] = 1
            return super().step(baseline, weights)

    model = fitted_model()
    return plan(BaselineOnly(model.coefficients, model.knots), opening_state(), 4)


def adaptive_neighbors(oracle):
    model, initial = fitted_model(), opening_state()
    # Include every redistribution of one or two points across the five buckets.
    offsets = np.array([(*first, -sum(first)) for first in product(range(-2, 3), repeat=4)
                        if 0 < sum(abs(value) for value in (*first, -sum(first))) <= 4])
    candidates = oracle[0] + offsets
    candidates = candidates[(candidates >= 0).all(axis=1)]
    simultaneous = rollout(model, initial, [candidates, *oracle[1:]])
    safety = np.logical_and.reduce([safe(result) for result in simultaneous])
    value = sum(row.net_value for row in simultaneous)
    prelim = np.flatnonzero(safety)
    prelim = prelim[np.argsort(-value[safety], kind="stable")[:40]]
    neighbors = []
    for index in prelim:
        action = candidates[index]
        first = model.step(initial, action)
        following = plan(model, first.state, 3, previous=[first], initial=oracle[1:])
        schedule = np.vstack((action, following))
        value = first.net_value + sum(row.net_value for row in rollout(model, first.state, following))
        neighbors.append((value, schedule))
    return [schedule for _, schedule in sorted(neighbors, key=lambda pair: pair[0], reverse=True)[:30]]
