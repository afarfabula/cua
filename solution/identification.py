"""Infer placement coefficients from authenticated historical telemetry."""

from types import SimpleNamespace

import numpy as np
from scipy.optimize import least_squares

from optimizer import AISLES, HIGH, RACK_CAPS, TDP, WEIGHTS


TEAMS = tuple(WEIGHTS)
HIGH_INDEX = np.array([team in HIGH for team in TEAMS])


def features(payload):
    """Describe observable placement interactions without using simulator coefficients."""
    positions = np.full((2, 5, 4), "", dtype=object)
    loads = np.zeros((2, 5))
    rows = []
    for row in payload["assignments"]:
        team = row["team"]
        if team not in TDP:
            continue
        r, b = int(row["rack"][1]) - 1, row["bay"]
        shift = {"24H": (0, 1), "DAY_ONLY": (0,), "NIGHT_ONLY": (1,)}[row["shift"]]
        for s in shift:
            positions[s, r, b] = team
            loads[s, r] += TDP[team]
        rows.append((row, team, r, b, shift))
    high = np.isin(positions, [*HIGH, "SHARED-AUTO-BU-HIGH"])
    horizontal_pairs = 0
    for left, right in AISLES:
        collides = high[:, left] & high[:, right]
        horizontal_pairs += np.count_nonzero(collides.any(axis=0))
    bleed = high.copy()
    bleed[:, :, 1:] &= high[:, :, :-1]
    bleed[:, :, 0] = False
    bleed[:, :, :-1] |= bleed[:, :, 1:]
    bleed[:, (1, 3), 3] |= high[:, (1, 3), 3]
    contended = any(
        "T2" in teams and "T4" in teams
        for shift in positions for teams in shift
    )
    bay_data = []
    team_racks = {team: set() for team in TEAMS}
    team_bleed = dict.fromkeys(TEAMS, False)
    t1_missing = t4_missing = False
    elevation_counts = np.zeros(4)
    for row, team, r, b, shift in rows:
        if team in (*HIGH, "SHARED-AUTO-BU-HIGH"):
            elevation_counts[b] += 1
        if team not in TEAMS:
            continue
        team_racks[team].add(r)
        team_bleed[team] |= any(bleed[s, r, b] for s in shift)
        if team == "T1":
            t1_missing |= r < 3 or not row["rdma"]
        if team == "T4":
            t4_missing |= not row["priority_iops"]
        relevant_shift = int(team == "T4")
        jitter = team in ("T4", "T5") and relevant_shift in shift and high[relevant_shift, r].sum() >= 2
        paired = positions[0, r, b] == "T5" and positions[1, r, b] == "T4"
        # The OR across shifts is per neighboring rack, including a half-day shared reservation.
        neighbors = sum(
            any(high[s, other, b] for s in shift)
            for edge in AISLES if r in edge for other in edge if other != r
        ) if team in HIGH else 0
        bay_data.append((TEAMS.index(team), r, b, neighbors, jitter, team in ("T4", "T5") and not paired))
    flags = np.array([
        (team_bleed[team], team in ("T1", "T3") and any(r < 3 for r in racks) and any(r >= 3 for r in racks),
         team == "T1" and t1_missing and payload["negotiated"][team].get("require_rdma", False),
         team in ("T2", "T4") and contended,
         team == "T4" and t4_missing and payload["negotiated"][team].get("require_priority_iops", False),
         team == "T6" and any(r < 2 for r in racks) and any(r >= 2 for r in racks))
        for team, racks in team_racks.items()
    ], dtype=int)
    spread = np.array([max(0, len(racks) - 1) for racks in team_racks.values()]) * HIGH_INDEX
    return (np.array(bay_data, dtype=int).reshape(-1, 6), 100 * loads.max(axis=0) / RACK_CAPS,
            flags, spread, int(sum(team_bleed.values())), horizontal_pairs, elevation_counts)


def _layout_inputs(payloads):
    descriptors = [features(payload) for payload in payloads]
    sample, team, rack, bay, horizontal, jitter, unpaired = np.concatenate([
        np.column_stack((np.full(len(desc[0]), sample_id, dtype=int), desc[0]))
        for sample_id, desc in enumerate(descriptors)
    ]).T
    util, flags, spread, bleeds, pairs, elevations = map(np.stack, zip(*(desc[1:] for desc in descriptors)))
    team_per_sample = sample * len(TEAMS) + team
    size = len(payloads) * len(TEAMS)
    counts = np.bincount(team_per_sample, minlength=size).reshape(-1, len(TEAMS))
    return SimpleNamespace(sample=sample, team=team, rack=rack, bay=bay, horizontal=horizontal, jitter=jitter,
                           unpaired=unpaired, util=util, flags=flags, spread=spread, bleeds=bleeds,
                           pairs=pairs, elevations=elevations, team_per_sample=team_per_sample, counts=counts)


def _unpack(params):
    # Neither lower saturation is reachable within the feasible power and rack-span ranges.
    return SimpleNamespace(
        affinity=dict(zip(TEAMS, params[:30].reshape(6, 5))), knee=params[30], margin=params[31],
        horizontal=params[32], elevation=np.r_[0., 0., params[33:35]], dispersion=params[35],
        legacy=params[36:42], jitter=params[42], unpaired=params[43],
        team_bleed=params[36], zone_split=params[41], margin_floor=0., dispersion_floor=0.,
    )


def _efficiency(params, f):
    model = _unpack(params)
    affinity = params[:30].reshape(6, 5)[f.team, f.rack]
    excess = np.maximum(0., f.util - model.knee)
    high_factor = 1 - model.margin * excess[f.sample, f.rack] - model.horizontal * f.horizontal - model.elevation[f.bay]
    factor = affinity * np.where(HIGH_INDEX[f.team], high_factor, model.jitter ** f.jitter * model.unpaired ** f.unpaired)
    total = np.bincount(f.team_per_sample, weights=factor, minlength=f.counts.size).reshape(f.counts.shape)
    efficiency = (total / np.maximum(f.counts, 1)) * (1 - model.dispersion * f.spread) * np.prod(model.legacy ** f.flags, axis=-1)
    return np.clip(efficiency, 0, 1)


def fit(benchmarks):
    """Use per-team throughput for nonlinear least squares, then fit the public score channels."""
    rows = [row["telemetry"] for row in benchmarks]
    f = _layout_inputs(benchmarks)
    y = np.array([[raw["teams"][team]["efficiency"] for team in TEAMS] for raw in rows])
    initial = np.r_[np.full(30, .85), 75., .005, .03, .02, .04, .04, np.full(8, .85)]
    lower = np.r_[np.full(30, .1), 60., 0., 0., 0., 0., 0., np.full(8, .25)]
    upper = np.r_[np.full(30, 1.05), 97., .018, .15, .15, .20, .15, np.full(8, 1.05)]
    fitted = least_squares(lambda params: (_efficiency(params, f) - y).ravel(), initial,
                           bounds=(lower, upper), xtol=1e-10, ftol=1e-10, gtol=1e-10)
    if not fitted.success:
        raise ValueError(f"Benchmark fit did not converge: {fitted.message}")
    model = _unpack(fitted.x)
    model.parameters = fitted.x
    scaled_jacobian = fitted.jac / np.maximum(np.linalg.norm(fitted.jac, axis=0), 1e-12)
    model.identification_rank = np.linalg.matrix_rank(scaled_jacobian, tol=1e-5)
    model.parameter_count = fitted.x.size
    training = np.array([sum(raw["teams"][t]["utility"] for t in HIGH) * (100 / 56) for raw in rows])
    training_score = np.array([raw["training_domain_score"] for raw in rows])
    with_bleed = f.bleeds > 0
    model.global_bleed = np.exp(np.linalg.lstsq(f.bleeds[with_bleed, None],
                                               np.log(training_score[with_bleed] / training[with_bleed]), rcond=None)[0][0])
    thermal = np.array([raw["thermal_balance_score"] for raw in rows])
    thermal_x = np.column_stack((f.bleeds, np.maximum(0, f.util - model.knee).sum(axis=1), f.pairs, f.elevations[:, 2:]))
    active = thermal > 0
    model.thermal_rank = np.linalg.matrix_rank(thermal_x[active])
    model.thermal_bleed, model.thermal_margin, model.thermal_horizontal, bay2, bay3 = np.linalg.lstsq(
        thermal_x[active], 100 - thermal[active], rcond=None
    )[0]
    model.thermal_elevation = np.r_[0., 0., bay2, bay3]
    remaining = np.array([raw["budget_cap_usd"] - raw["monthly_cost_usd"] for raw in rows])
    cost_eff = np.array([raw["cost_eff"] for raw in rows])
    linear = (cost_eff > 0) & (cost_eff < 100)
    model.cost_slope = np.linalg.lstsq(remaining[linear, None], cost_eff[linear], rcond=None)[0][0]
    components = np.array([[raw[key] for key in ("training_domain_score", "io_domain_score", "thermal_balance_score", "cost_eff")]
                           for raw in rows])
    model.utility = np.linalg.lstsq(components, [raw["u_total"] for raw in rows], rcond=None)[0]
    return model


def predict(model, payloads, costs, budget):
    """Predict the three domain scores and global utility for full benchmark workloads."""
    f = _layout_inputs(payloads)
    utility = _efficiency(model.parameters, f) * np.array([WEIGHTS[t] for t in TEAMS])
    training = (100 / 56) * utility[:, HIGH_INDEX].sum(axis=1) * model.global_bleed ** f.bleeds
    io = (100 / 44) * utility[:, ~HIGH_INDEX].sum(axis=1)
    thermal = np.clip(100 - model.thermal_bleed * f.bleeds - model.thermal_elevation @ f.elevations.T
                      - model.thermal_horizontal * f.pairs
                      - model.thermal_margin * np.maximum(0, f.util - model.knee).sum(axis=1), 0, 100)
    cost_eff = np.clip((budget - np.asarray(costs)) * model.cost_slope, 0, 100)
    components = np.column_stack((training, io, thermal, cost_eff))
    return np.column_stack((components[:, :3], components @ model.utility))
