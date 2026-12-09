"""Reference objective, short-sighted baselines and local trajectory alternatives."""

from functools import lru_cache
from itertools import product

import numpy as np

from engine import run
from model import MarkovModel, plan, rollout, safe, state_vector
from recsys10_store import original_history


STATIC_VARIANTS = (
    (18, 18, 18, 18, 18), (20, 16, 18, 16, 20), (20, 17, 19, 15, 19),
    (17, 17, 18, 18, 20), (21, 14, 20, 15, 20), (22, 13, 20, 15, 20),
    (24, 12, 22, 12, 20), (23, 11, 23, 16, 17), (21, 12, 23, 14, 20),
    (17, 16, 21, 16, 20), (24, 10, 26, 12, 18),
)


@lru_cache(maxsize=1)
def fitted_model():
    return MarkovModel.fit(original_history())


@lru_cache(maxsize=1)
def opening_state():
    return state_vector(run("--initial"))


@lru_cache(maxsize=1)
def scientific_modeler():
    model = fitted_model()
    state = opening_state()
    history = []
    allocation = []
    warm = None
    for horizon in range(4, 0, -1):
        schedule = plan(model, state, horizon, previous=history, initial=warm)
        step = model.step(state, schedule[0])
        history.append(step)
        allocation.append(schedule[0])
        state = step.state
        warm = schedule[1:]
    return np.stack(allocation)


def myopic_click_chaser():
    model = fitted_model()
    candidates = np.eye(5, dtype=np.int64)*90
    clicks = model.step(opening_state(), candidates).t0_clicks
    return [candidates[np.argmax(clicks)]]*4


def static_balanced():
    return [[allocation]*4 for allocation in STATIC_VARIANTS]


def copy_best_history():
    best = sorted(original_history(), key=lambda row: row["t1_breakdown"]["net_value"])[-1]
    return [tuple(best["allocation"].values())]*4


def handcrafted_heuristic():
    return [
        (25, 8, 24, 13, 20), (25, 8, 24, 13, 20),
        (28, 6, 22, 14, 20), (29, 5, 21, 15, 20),
    ]


@lru_cache(maxsize=1)
def all_health_actions():
    """Enumerate every integer action satisfying the allocation redlines."""
    bcd = np.indices((46, 46, 46)).reshape(3, -1).T
    subtotal = bcd.sum(axis=-1)
    squares = (bcd*bcd).sum(axis=-1)
    actions = []
    for a in range(46):
        e = 90-a-subtotal
        allowed = (e >= 0) & (e <= 45) & (squares+a*a+e*e <= 2268)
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
    offsets = np.array([(*first, -sum(first)) for first in product(range(-1, 2), repeat=4)
                        if 0 < sum(abs(value) for value in (*first, -sum(first))) <= 4])
    candidates = oracle[0] + offsets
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
