"""Fit a finite-horizon response model from the public transition records."""

from dataclasses import dataclass, replace
from functools import lru_cache
from itertools import product
from types import SimpleNamespace

import numpy as np


def feature_matrix(*columns):
    return np.stack(np.broadcast_arrays(*columns), axis=-1)


@dataclass(frozen=True)
class Knots:
    depth: int = 0
    headline: int = 0
    discussion: int = 0
    diversity: int = 0


def features(state, weights, knots):
    new, trust, fa, fb, fc, fd, fe, seed, regime = np.moveaxis(state, -1, 0)
    a, b, c, d, e = np.moveaxis(weights, -1, 0)
    viral = regime == 2
    late = regime >= 3
    closing = regime == 4
    b_excess = np.maximum(b - knots.headline, 0)
    d_excess = np.maximum(d - knots.discussion, 0)
    e_shortfall = np.maximum(knots.diversity - e, 0)
    squares = np.sum(weights * weights, axis=-1)
    hhi = (squares*10000 + 4050) // 8100
    load = (fa*a + fb*b + fc*c + fd*d + fe*e) // 100
    pipeline = seed * a // 100
    return SimpleNamespace(
        clicks=feature_matrix(1, a, b, c, d),
        report=feature_matrix(1, b, d, b_excess*b_excess, viral*b_excess*b_excess,
                              d_excess*d_excess, late*d_excess*d_excess, b*d//10, fd//150, e),
        engage=feature_matrix(1, a, b, c, d, np.minimum(d, knots.discussion), closing*(trust//20)),
        imbalance=feature_matrix(1, (hhi - 2000)//2, e_shortfall*e_shortfall, load),
        new_affinity=new[..., None]*weights,
        vet_affinity=(10000-new)[..., None]*weights,
        new_core=(1, pipeline, pipeline*viral, pipeline*late, pipeline*closing, load),
        vet_core=(1, pipeline, pipeline*viral, pipeline*late, pipeline*closing, load, late*a, late*d),
        new_share=feature_matrix(new, 1, a, b, c, viral),
        seed_pool=feature_matrix(seed, 1, a, c, viral*c, late*a),
        fatigue=np.stack(np.broadcast_arrays(fa, fb, fc, fd, fe), axis=-1),
        weights=weights,
        late=late,
        trust=trust,
        e=e,
        hhi=hhi,
        squares=squares,
    )


def fatigue_features(f, knots):
    weights = f.weights
    fatigue, weights = np.broadcast_arrays(f.fatigue, weights)
    bucket = np.arange(5)
    a_excess = np.maximum(weights - knots.depth, 0)
    d_excess = np.maximum(weights - knots.discussion, 0)
    return feature_matrix(fatigue//2, weights*weights,
                          (bucket == 0)*a_excess*a_excess,
                          (bucket == 3)*f.late[..., None]*d_excess*d_excess)


BUCKETS = tuple(f"STRAT-{letter}" for letter in "ABCDE")


def state_vector(state):
    return np.array([state["new_share"], state["trust"], *state["fatigue"],
                     state["seed_pool"], state["regime"]], dtype=np.int64)


PROFILE = {
    "clicks": "t0_clicks",
    "report": "report_rate_bp",
    "engage": "effective_engage",
    "imbalance": "eco_imbalance_penalty",
    "new_core": "new_cohort_net",
    "vet_core": "vet_cohort_net",
}


def fit_integer(matrix, target, label, *, affinity=None):
    design = matrix if affinity is None else np.column_stack((affinity/1000, matrix))
    coefficients, _, rank, _ = np.linalg.lstsq(design, target, rcond=None)
    rounded = np.rint(coefficients).astype(np.int64)
    if affinity is None:
        predicted = matrix @ rounded
    else:
        # The fractional affinity can shift the least-squares intercept by more
        # than half a point. Recover it from the integer residual instead.
        predicted = cohort_net(affinity, matrix[:, :-1].T,
                               matrix[:, -1], rounded)
        correction = int(target[0] - predicted[0])
        rounded[5] += correction
        predicted += correction
    if rank != design.shape[-1] or not np.array_equal(predicted, target):
        raise ValueError(f"Historical {label} observations do not identify the integer model")
    return rounded


def identify_knot(candidates, design, target, label):
    matches = []
    for knot in candidates:
        try:
            fit_integer(design(knot), target, label)
        except ValueError:
            continue
        matches.append(knot)
    if len(matches) != 1:
        raise ValueError(f"Historical {label} does not identify a unique knee: {matches}")
    return matches[0]


def fit_knots(states, actions, after, history, reports):
    fatigue = after[:, 2:7]
    base = feature_matrix(states[:, 2:7]//2, actions*actions)
    plain = np.isin(np.arange(5), [1, 2, 4]) & (fatigue > 0) & (fatigue < 10000)
    baseline = fit_integer(base[plain], fatigue[plain], "shared fatigue")
    residual = fatigue - base @ baseline

    def fatigue_knot(bucket, active, label):
        usable = active & (fatigue[:, bucket] < 10000)
        doses = actions[usable, bucket]
        return identify_knot(range(1, 46), lambda q: np.maximum(doses-q, 0)[:, None]**2,
                             residual[usable, bucket], label)

    knots = Knots(depth=fatigue_knot(0, states[:, -1] > 0, "depth fatigue"),
                  discussion=fatigue_knot(3, states[:, -1] >= 3, "discussion fatigue"))
    headline = identify_knot(range(1, 23),
                             lambda q: features(states, actions, replace(knots, headline=q)).report,
                             reports, "headline report")
    penalties = np.array([row["t1_breakdown"]["eco_imbalance_penalty"] for row in history])
    diversity = identify_knot(range(10, 32),
                              lambda q: features(states, actions, replace(knots, diversity=q)).imbalance,
                              penalties, "diversity buffer")
    return replace(knots, headline=headline, diversity=diversity)


class MarkovModel:
    def __init__(self, coefficients, knots):
        self.coefficients = coefficients
        self.knots = knots

    @classmethod
    def fit(cls, history):
        states = np.stack([state_vector(row["state_before"]) for row in history])
        actions = np.array([[row["allocation"][k] for k in BUCKETS] for row in history])
        after = np.stack([state_vector(row["state_after"]) for row in history])
        reports = np.array([row["t1_breakdown"]["report_rate_bp"] for row in history])
        knots = fit_knots(states, actions, after, history, reports)
        f = features(states, actions, knots)
        coefficients = {}
        for name, field in PROFILE.items():
            design = getattr(f, name)
            affinity = None
            if name.endswith("_core"):
                design = feature_matrix(*design, reports)
                affinity = getattr(f, name.replace("_core", "_affinity"))
            target = np.array([row[field] if name == "clicks" else row["t1_breakdown"][field]
                               for row in history])
            coefficients[name] = fit_integer(design, target, name, affinity=affinity)
        for name, column, low, high in (("new_share", 0, 1000, 6500),
                                        ("seed_pool", 7, 0, 5000), ("trust", 1, 0, 10000)):
            design = getattr(f, name) if name != "trust" else feature_matrix(f.trust, 1, f.e, reports)
            observed = (after[:, column] > low) & (after[:, column] < high)
            coefficients[name] = fit_integer(design[observed], after[observed, column], name)
        fatigue = after[:, 2:7].ravel()
        observed = (fatigue > 0) & (fatigue < 10000)
        coefficients["fatigue"] = fit_integer(fatigue_features(f, knots).reshape(-1, 4)[observed],
                                              fatigue[observed], "fatigue")
        return cls(coefficients, knots)

    def step(self, state, weights):
        f = features(state, weights, self.knots)
        coeff = self.coefficients
        report = f.report @ coeff["report"]
        new_net = cohort_net(f.new_affinity, f.new_core, report, coeff["new_core"])
        vet_net = cohort_net(f.vet_affinity, f.vet_core, report, coeff["vet_core"])
        engage = f.engage @ coeff["engage"]
        imbalance = f.imbalance @ coeff["imbalance"]
        report_penalty = -(coeff["new_core"][-1] + coeff["vet_core"][-1]) * report
        retention = new_net + vet_net + report_penalty
        trust = np.clip(feature_matrix(f.trust, 1, f.e, report) @ coeff["trust"], 0, 10000)
        fatigue = np.clip(fatigue_features(f, self.knots) @ coeff["fatigue"], 0, 10000)
        new_share = np.clip(f.new_share @ coeff["new_share"], 1000, 6500)
        seed = np.clip(f.seed_pool @ coeff["seed_pool"], 0, 5000)
        regime = np.minimum(state[..., -1] + 1, 4)
        next_state = feature_matrix(new_share, trust, *np.moveaxis(fatigue, -1, 0), seed, regime)
        return SimpleNamespace(
            state=next_state, t0_clicks=f.clicks @ coeff["clicks"], effective_engage=engage,
            lag1_retention=retention, lag1_report_penalty=report_penalty,
            eco_imbalance_penalty=imbalance, net_value=engage+new_net+vet_net-imbalance,
            new_cohort_net=new_net, vet_cohort_net=vet_net, report_rate_bp=report,
            hhi_bp=f.hhi, max_bucket=weights.max(axis=-1), squares=f.squares,
        )


def cohort_net(affinity, core, report, coefficients):
    weighted = affinity @ coefficients[:5]
    scaled = np.sign(weighted) * (np.abs(weighted)//1000)
    return scaled + feature_matrix(*core, report) @ coefficients[5:]


@lru_cache(maxsize=1)
def action_grid():
    """Diversify by report exposure, early seeding, and late harvest."""
    core = np.array(list(product(range(6, 46, 3), range(0, 13, 3),
                                 range(9, 46, 3), range(6, 19, 3))))
    grid = np.column_stack((core, 90-core.sum(axis=-1)))
    return grid[(grid[:, -1] >= 9) & (grid.max(axis=-1) <= 45)
                & ((grid*grid).sum(axis=-1) <= 2430)]


def rollout(model, state, schedule):
    steps = []
    for action in schedule:
        result = model.step(state, action)
        steps.append(result)
        state = result.state
    return steps


def safe(result, conservative=False):
    report, trust, bucket = (300, 7500, 44) if conservative else (380, 7000, 45)
    return ((result.report_rate_bp <= report) & (result.state[..., 1] >= trust)
            & (result.max_bucket <= bucket) & (result.squares <= 2430))


def plan(model, state, horizon, *, previous=(), initial=None):
    """Optimize the remaining trajectory by coordinate search with full rollouts."""
    grid = action_grid()
    seeds = (
        [[18, 3, 39, 12, 18], [18, 3, 39, 12, 18], [39, 3, 21, 9, 18], [39, 3, 15, 12, 21]],
        [[24, 6, 30, 12, 18], [24, 6, 30, 12, 18], [30, 6, 24, 12, 18], [36, 6, 18, 12, 18]],
        [[9, 9, 33, 18, 21], [27, 6, 27, 12, 18], [27, 9, 30, 9, 15], [33, 9, 9, 18, 21]],
    )
    starts = [np.array(seed[-horizon:]) for seed in seeds]
    if initial is not None:
        starts.insert(0, np.array(initial))
    prefix = len(previous)

    def objective(results):
        healthy = np.logical_and.reduce(np.broadcast_arrays(
            *(safe(result, conservative=True) for result in results)))
        values = np.stack(np.broadcast_arrays(*(step.net_value for step in (*previous, *results))))
        new = sum(step.new_cohort_net for step in (*previous, *results))
        vet = sum(step.vet_cohort_net for step in (*previous, *results))
        # Keep both audience utilities in the objective while maximizing community value.
        utility = values.sum(axis=0)*10 + 2*new + vet + 14*values[:2].sum(axis=0)
        return np.where(healthy, utility, -10_000_000)

    best = None
    best_score = -10_000_001

    def improve(schedule, neighborhood):
        for _ in range(3):
            prior = schedule.copy()
            for index in range(horizon):
                head = rollout(model, state, schedule[:index])
                before = head[-1].state if head else state
                candidates = neighborhood(schedule[index])
                tail = rollout(model, before, [candidates, *schedule[index+1:]])
                schedule[index] = candidates[np.argmax(objective([*head, *tail]))]
            if np.array_equal(schedule, prior):
                break

    for schedule in starts:
        improve(schedule, lambda action: np.vstack((action, grid)))
        score = objective(rollout(model, state, schedule))
        if score > best_score:
            best, best_score = schedule.copy(), score
    if best_score == -10_000_000:
        raise ValueError(f"No conservative {horizon}-day plan after {prefix} published days")
    offsets = np.array([(*row, -sum(row)) for row in product(range(-2, 3), repeat=4)
                        if abs(sum(row)) <= 2])

    def nearby(action):
        candidates = offsets + action
        valid = (candidates >= 0).all(axis=-1)
        return np.vstack((action, candidates[valid]))

    improve(best, nearby)
    return best
