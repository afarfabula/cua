# FRAUD4 v0.6.0 calibration and optimality

The reference solver reads both incident tabs, issuer bulletins, all four chart images and their cohort metadata, and RP-01 through RP-13 over public HTTP. The first seven replays give a full-rank yield system in margin, churn, combined chargeback and dispute fee, and review cost for each channel. The same rows isolate base friction, review rejection and catch, and the four single-switch rates. RP-08 isolates the APAC friction clash. RP-11 supplies the saturated queue observation used to infer congestion curvature.

## Replay residuals

RP-09 and RP-10 use wide review bands to suppress raw yields. The solver reconstructs each served cohort from the shared review capacity using largest-remainder allocation. For a cohort of size `n` and count `y`, a rate in permille must satisfy `1000*y - 500 <= n*rate <= 1000*y + 499`. The solver intersects that interval with the documented rate grid. The three token-relief rows each resolve to one integer permille even on a grid with step one.

| Replay | Channel and observation | Recovered residual in permille |
| --- | --- | ---: |
| RP-09 | MICRO abandons 178 of 17,756, giving friction 10 | Token relief 180 |
| RP-09 | APAC abandons 79 of 7,883, giving friction 10 | Token relief 230 |
| RP-12 | Gift catches 31 of 784 and SUB catches 102 of 727, giving catch rates 40 and 140 | Split-wave increments 0 and 100 |
| RP-10 | Gift catches 486 of 784, giving effective catch 620 | Effective split synergy 370 |
| RP-10 | SUB catches 448 of 606, giving catch 740 | Split bundle 290 |
| RP-13 | SUB abandons 121 of 12,105, giving friction 10 | Token relief 210 |

RP-12 isolates the split-wave increment before the RP-10 bundle fit. SUB's RP-10 fraud counts identify the bundle while RP-13 identifies token relief from legitimate orders outside the split wave. Gift's catch saturates at 620 permille in RP-10. Raw synergy values of 370 permille and above produce the same observations with the frozen cap. The solver uses the effective increment of 370, which reproduces Gift outcomes for all legal masks.

The prescribed replay rows leave split-wave Gift token bypass and the SUB renewal cliff inactive. The ramp probe activates Gift T and SUB D to measure both penalties and estimates the live fraud cohorts using the linked sample score bands. The canary and final probes check the selected policies. The solver then uses queue-depth dynamic programming for the three channels competing for review capacity.

| Stage | EU_US_MICRO | APAC_HIGH | DIGITAL_GIFT | SUB_RENEWAL | Combined / capacity | Unconstrained demand |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 10% | 0 | 27 | 27 | 30 | 84 / 120 | 169 (+40.8%) |
| 40% | 0 | 80 | 89 | 89 | 258 / 320 | 432 (+35.0%) |
| 100% | 0 | 159 | 171 | 180 | 510 / 600 | 857 (+42.8%) |

| Checkpoint input | Threshold | Reference |
| --- | ---: | ---: |
| Full-stage overflow | == 0 orders | 0 orders |
| Review, congestion, and overflow cost | <= 480,000 cents | 367,600 cents |
| Total requested review orders | >= 800 orders | 852 orders |
| EU_US_MICRO | >= 2,230,000 cents | 2,288,440 cents |
| APAC_HIGH | >= 46,960,000 cents | 47,209,480 cents |
| DIGITAL_GIFT | >= 10,920,000 cents | 11,045,020 cents |
| SUB_RENEWAL | >= 9,490,000 cents | 9,529,600 cents |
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

## Scoring margins and regressions

C1–C5 each carry 0.01, C6 carries 0.06, C7–C11 carry 0.07, 0.25, 0.18, 0.12, and 0.23 respectively, and C12–C13 each carry 0.02. The 13 binary checkpoints sum to 1.00.

All reference rollouts with zero through four probes, the certified top ten, and the three strong alternatives score **1.0000**. The margins below are in cents above the corresponding yield thresholds.

| Rollout | EU_US_MICRO | APAC_HIGH | DIGITAL_GIFT | SUB_RENEWAL | Portfolio |
| --- | ---: | ---: | ---: | ---: | ---: |
| Minimum across top ten at three probes | 51,870 | 249,480 | 122,620 | 39,600 | 640,970 |
| Four probes | 55,940 | 249,480 | 125,020 | 39,600 | 620,040 |
| Late Micro cutoff | 54,370 | 249,480 | 125,020 | 39,600 | 643,470 |
| Gift timing | 58,440 | 249,480 | 122,620 | 39,600 | 670,140 |

The archived `qwen4-r2/run-1` replay scores **0.2200** with 30,065,935 cents in portfolio yield. The eight prior Qwen4 rollouts each score **0.0900**. The Opus linear model scores **0.1500** with a queue cost of 448,900 cents. The 33 surface heuristics, 14 hand-guessed variants, and per-channel best raw replay proxy each score at most **0.0900**. [Calibration tests](../tests/test_calibration.py)

All 13 isolated checkpoint tests assert the exact weight loss. For C11, the test raises the portfolio target in a temporary copy of the anchors and grades the same four-probe reference evidence. The production portfolio target is 69,350,000 cents. [Checkpoint tests](../tests/test_qc_compliance.py)
