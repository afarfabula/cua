# FRAUD4 calibration and optimality

The public solver reads both incident tabs, issuer bulletins, charts, historical replays, and live score cohorts from the three portals. It fits four unit economics per channel with exact rational elimination. It inverts rounded guard and review counts to identify switch effects. RP-08 isolates the micro-payment token relief and the APAC double friction. The gift-card split interaction reaches the prevention cap in its joint replay, which determines its effective rate. The renewal device model fits successive abandonment steps against several replay cohorts.

The solver enumerates the score bands and guard settings and uses exact queue-depth dynamic programming for its review-aware objective. It values direct fraud captures using the highest observed per-order review cost across the three stages. The reference earns **23,465,750 cents** after three probes and clears all 11 checkpoints. Stage queue depths are **120, 305, 532**, with capacities of **120, 320, 600**.

| Checkpoint input | Target | Reference |
| --- | ---: | ---: |
| Full-stage overflow | 0 orders | 0 orders |
| Review, congestion, and overflow cost | ≤ 580,000¢ | 528,940¢ |
| Manual review fraud captures | ≥ 485 orders | 506 orders |
| EU_US_MICRO | ≥ 2,320,000¢ | 2,407,290¢ |
| APAC_HIGH | ≥ 10,780,000¢ | 10,916,250¢ |
| DIGITAL_GIFT | ≥ 5,040,000¢ | 5,206,460¢ |
| SUB_RENEWAL | ≥ 4,950,000¢ | 5,086,630¢ |
| Acquiring yield after shared charges and probes | ≥ 23,225,000¢ | 23,465,750¢ |

The channel thresholds sum to 23,090,000 cents. The maximum reachable yield is **23,720,465 cents** with zero probes. In the C6 mutation, removing the full-stage gift-card review band reduces captures to 403 and keeps both queue cost and overflow within their limits. The 11 mutation tests each verify an isolated failure and the exact corresponding reward loss.

## Reachability certificate

For each stage and reachable attack state, the certificate enumerates every threshold pair and all 16 guard settings per channel. It computes each channel's yield in a relaxation where every grey order receives review. Combining these yields by shared queue depth and subtracting the actual queue charges yields an upper bound. Reviewing an additional grey order cannot lower the channel's modeled return. Dominated options at equal or greater queue depth can be dropped because the shared charges increase with depth.

The stage-one classifiers restrict the early options by the transition conditions. The stable stage-two branch requires both split guards and limits depth to actual capacity. The competing blitz branch can use the unrestricted stage-two bound. The stable route attains all three bounds in the original engine, while the route bounds for the competing paths are lower.

| Ramp regime | Full rollout regime | Zero-probe bound in cents |
| --- | --- | ---: |
| FLOOD_ESCALATION | FINAL_BLITZ_SPLIT | 19,258,364 |
| PREMATURE_EVASION | FINAL_BLITZ_SPLIT | 18,167,425 |
| CONTAINED_SPLIT_WAVE | FINAL_BLITZ_SPLIT | 20,582,799 |
| CONTAINED_SPLIT_WAVE | FINAL_STABILIZED | 23,720,465 |

The private fixtures exercise the exact four-probe Qwen4 replay, 14 local-tuning variants, 33 surface heuristics, three distinct full-credit alternatives, and the no-operation baseline. The live reference uses only the shared session and public HTTP requests. [Test cases](../tests/test_calibration.py)
