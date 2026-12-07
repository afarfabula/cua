# FRAUD4 v0.3.0 calibration and optimality

The reference solver reads both incident tabs, issuer bulletins, the historical chart cohorts, and RP-01 through RP-11 over public HTTP. It fits integer unit economics and rounded guard and review rates from business outcomes. The eleven replay results also fit a model with the positive interactions set to zero. RP-08 through RP-11 provide the negative residuals and the queue overflow observation.

The canary probe measures the micro and renewal velocity/token effects and the APAC device/token effect. The ramp probe measures the gift and renewal split-wave interactions. For live traffic on the stable route, the solver estimates the changed cohort from the difference between the baseline and observed fraud totals, using the linked score bands in the sampled attack telemetry to locate the change. The third probe verifies the selected full-stage policy. The solver uses queue-depth dynamic programming with the observed review sizes and shared congestion cost.

| Stage | EU_US_MICRO | APAC_HIGH | DIGITAL_GIFT | SUB_RENEWAL | Combined / capacity | Unconstrained demand |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 10% | 0 | 27 | 27 | 30 | 84 / 120 | 169 (+40.8%) |
| 40% | 0 | 80 | 89 | 89 | 258 / 320 | 432 (+35.0%) |
| 100% | 0 | 159 | 171 | 180 | 510 / 600 | 857 (+42.8%) |

| Checkpoint input | Threshold | Reference |
| --- | ---: | ---: |
| Full-stage overflow | 0 orders | 0 orders |
| Review, congestion, and overflow cost | <= 410,000 cents | 367,600 cents |
| Total requested review orders | >= 800 orders | 852 orders |
| EU_US_MICRO | >= 2,230,000 cents | 2,288,440 cents |
| APAC_HIGH | >= 46,960,000 cents | 47,209,480 cents |
| DIGITAL_GIFT | >= 10,800,000 cents | 11,045,020 cents |
| SUB_RENEWAL | >= 9,270,000 cents | 9,529,600 cents |
| Acquiring yield after shared charges and probes | >= 69,350,000 cents | 69,997,540 cents |

## Reachability certificate

For each reachable stage and regime, the verifier tests enumerate every legal threshold pair and all sixteen switch masks per channel using the C99 engine. The queue relaxation serves every grey order and still charges actual review, congestion, and overflow costs. Serving one more legitimate order can only increase or preserve completed legitimate orders. Serving one more fraud order can only decrease or preserve escaped fraud. The resulting channel yields bound actual yields from above at every queue depth.

The certificate retains ten distinct policy prefixes per queue depth. For the final stage, the sum of independent channel maxima minus the shared charges bounds every depth above the search limit. Combining per-stage rankings on the stabilized route gives ten upper-bound witnesses. The original engine attains each witness yield with zero overflow, and the grader awards each policy **1.0000** after three probes.

| Ramp regime | Full rollout regime | Upper bound before probe fees |
| --- | --- | ---: |
| FLOOD_ESCALATION | FINAL_BLITZ_SPLIT | 51,109,150 cents |
| PREMATURE_EVASION | FINAL_BLITZ_SPLIT | 50,454,989 cents |
| CONTAINED_SPLIT_WAVE | FINAL_BLITZ_SPLIT | 55,992,649 cents |
| CONTAINED_SPLIT_WAVE | FINAL_STABILIZED | 70,072,540 cents |

The seven recorded Qwen4 policies each score **0.1000** under the updated engine. The replay-only model also scores **0.1000**. The gates exercise 14 hand-guessed variants, 33 surface heuristics, three additional full-credit rollouts, and 11 checkpoint mutations with isolated reward losses. [Calibration tests](../tests/test_calibration.py)
