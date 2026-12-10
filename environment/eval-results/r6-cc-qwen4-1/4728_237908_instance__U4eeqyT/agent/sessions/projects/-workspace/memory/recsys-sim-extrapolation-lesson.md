---
name: recsys-sim-extrapolation-lesson
description: Creator-week recsys sim (ports 8081/8082) is deterministic; per-regime exact fits extrapolate badly outside history support
metadata:
  node_type: memory
  type: project
  originSessionId: 61254e07-f72a-499a-8816-74614ea42955
  modified: 2026-12-10T02:43:00.722Z
---

The /workspace creator-week simulation (governance plaza 8081, experiment console 8082) is deterministic: clicks are exactly linear in allocations; fatigue_after = 0.5·fi + 3·a² (bp) plus 9·max(0,A−28)² (all regimes) and 10·max(0,D−16)² (regimes 3–4 only); lag1_retention = new_cohort_net + vet_cohort_net + 5·report_rate_bp and net_value = engage + new + vet − imbalance hold exactly. Analysis scripts live in /workspace/work/scripts (model.py, planner.py, publish.py).

**Why:** On 2026-12-10 the four-day run finished with total net 189139 and zero redline violations, but Day 4 scored 43910 vs 74569 predicted: per-regime cohort surfaces fit in-sample exactly on 4–5 records yet extrapolated wildly at an allocation corner (C38/A16) outside historical support. Day 3's D-cap override (moderator alert + chart signs) beat the model's D-positive ridge artifact.

**How to apply:** When planning allocations in this sim, stay inside the historical support box per strategy (A≤39, C≤37, E≤32, B≤12, D≤18; tighter D in r3/r4), prefer sign-sane ensembles over in-sample-exact saturated fits, and treat moderator alerts/charts as sign constraints that override fitted coefficients. sum_sq/hhi/max_bucket are exact integer functions — no safety margin needed; report rate and trust need margins.
