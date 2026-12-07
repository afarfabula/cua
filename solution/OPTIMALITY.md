# FRAUD4 calibration and optimality

The reference solver obtains the standard and urgent incident tabs, issuer bulletins, labeled chart assets, historical replays, and live score cohorts from the three portals. It fits four unit economics per channel using exact rational elimination on observed completed, lost, escaped, and reviewed orders. Each clean historical fit has full rank and zero residual. Observed guard outcomes identify single-switch effects and the interaction residuals. The solver searches score bands and guard combinations, and allocates the shared pool with a queue-depth dynamic program. It previews each draft once and reads live telemetry between commitments.

The maximum reachable yield is **23,907,925 cents** with zero probes. The reference earns **23,832,925 cents** with three probes, keeps the full-rollout pool below capacity, and earns all 11 checkpoints. Stage queue depths are **118, 268, 497** against capacities of **120, 320, 600**.

| Checkpoint input | Target in cents | Reference in cents |
| --- | ---: | ---: |
| Review, congestion, and overflow cost | ≤ 560,000 | 439,745 |
| EU_US_MICRO | ≥ 2,292,000 | 2,384,150 |
| APAC_HIGH | ≥ 10,720,000 | 10,984,000 |
| DIGITAL_GIFT | ≥ 5,050,000 | 5,261,500 |
| SUB_RENEWAL | ≥ 5,140,000 | 5,288,515 |
| Acquiring yield after shared charges and probes | ≥ 23,375,000 | 23,832,925 |

The channel thresholds sum to 23,202,000 cents. Every economic single-checkpoint counterexample uses valid policies through all three stages. The queue-only counterexample has one full-stage timeout and still clears the portfolio target. The portfolio-only counterexample keeps every channel above its target and the queue within its cost budget. The test suite checks each checkpoint's reward delta against its own weight.

## Reachability certificate

For each stage and reachable attack state, the certificate enumerates every threshold pair and all 16 guard settings per channel. It computes each channel's yield in a relaxation where every grey order receives review. Combining these yields by shared queue depth and subtracting the actual queue charges yields an upper bound. Reviewing an additional grey order cannot lower the channel's modeled return. Dominated options at equal or greater queue depth can be dropped because the shared charges increase with depth.

The stage-one classifiers restrict the early options by the transition conditions. The stable stage-two branch requires both split guards and limits depth to actual capacity. The competing blitz branch can use the unrestricted stage-two bound. The stable route attains all three bounds in the original engine, while the route bounds for the competing paths are lower.

| Ramp regime | Full rollout regime | Zero-probe bound in cents |
| --- | --- | ---: |
| FLOOD_ESCALATION | FINAL_BLITZ_SPLIT | 19,316,259 |
| PREMATURE_EVASION | FINAL_BLITZ_SPLIT | 18,199,065 |
| CONTAINED_SPLIT_WAVE | FINAL_BLITZ_SPLIT | 20,682,709 |
| CONTAINED_SPLIT_WAVE | FINAL_STABILIZED | 23,907,925 |

The private fixtures exercise 33 surface heuristics, three distinct full-credit alternatives, and the no-operation baseline. The live reference uses only the shared session and public HTTP requests. [Test cases](../tests/test_calibration.py)
