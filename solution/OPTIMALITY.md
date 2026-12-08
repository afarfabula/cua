# Calibration and optimality

## Evidence and model recovery

The reference solver reads the community ledger and the public enrollment catalog over HTTP. It uses the most recent coach message, the exam reviews and prerequisite posts, and a transcription of the three attached campus images. It checks the downloaded images against the digests of those transcribed attachments.

The map and sign photos give the current route times. The solver counts short-break walks by duration in each archived schedule and infers each deduction from schedules with a single duration represented. It verifies every archived walking total against the inferred deductions. HIST-04 includes the 22-minute north–south detour.

For each student, exact elimination finds the largest full-rank set of historical scores that an integer linear fit reproduces after restoring walking deductions. This yields the same coefficients if the archive is reordered. The eight common zero-residual records have normalized 2-norm condition numbers of 53.73, 46.95, and 37.38.

| Student | Reputation | Depth | Project | Workload | Seminar | Studio |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| S1 | 7 | 42 | 35 | −10 | 42 | 50 |
| S2 | 17 | 32 | 30 | −4 | 78 | 34 |
| S3 | 8 | 36 | 42 | −8 | 34 | 54 |

The residuals identify the individual bonuses of +340, +360, and +380 and the shared +180 for the roommates. The two fatigue penalties are −220 and −190. HIST-01 has the highest total and each student's highest net across all fourteen records. HIST-09 through HIST-12 also have lower combined raw reputation and visible walking deductions.

The solver derives candidate boundaries from catalog values and the residuals. Forty-eight joint fits reproduce the archive. It searches same-category section swaps around historical or already-probed schedules, choosing drafts that split the surviving fits. Three live probes reduce the set to 12, then 2, then 1. LOT-1 and LOT-2 bracket the heat cutoff at 95 and 96 without overlap. LOT-3 demonstrates the separate overlap trigger, and LOT-4 through LOT-6 distinguish the optional losses in the calm branch.

## Exact search

1. Enumerate every eligible combination of two required sections, two general sections and one lab per student. Include the common locked course in all timetable checks. Discard timetables with personal violations, clashes, or an infeasible north–south rush.
2. Score each timetable and store the roommate lab section and its lab-day eligibility. Form ranked Cartesian products by shared lab and lab-day eligibility for S2 and S3. Handle both lottery branches, applying the disruption and excluding unreleased sections from the surge branch. Capacity never binds because each offering admits at least three students.
3. Merge the products by descending total net with a heap. Each step advances a single coordinate in a descending component list, so no unexplored successor can outrank its predecessor. Walk and preference scores are local to each student. The lab bonus is constant within each product.
4. For each candidate, enumerate the possible Round 1 predecessors. Every final seat that was unavailable in Round 1 must replace a lottery loss or a cancellation. Any Round 1 seat absent from the final schedule must be a possible loser or cancellation for that branch. Enumerate those removed seats and run the forward draw, requiring every retained seat to remain and every new seat to be available. The first reachable candidate is globally optimal. Continue in the same order for the top 30 distinct final schedules.

Both probe budgets order the feasible final schedules identically since each additional probe deducts the same amount for every student. The best witness uses CALM_DRAW, one lottery loss and one cancellation, then uses two newly released sections. A different reachable CALM_DRAW predecessor for the same final schedule earns the same reward.

## Calibrated checkpoints

| Quantity | Value |
| --- | ---: |
| T_s1 | 4,750 |
| T_s2 | 6,550 |
| T_s3 | 5,375 |
| T_total | 17,200 |
| T_transit | 45 |
| Oracle at 3 probes | 17,838 |
| Oracle at 4 probes | 17,823 |
| Top-ten range at 3 probes | 17,810–17,838 |
| Top-ten range at 4 probes | 17,795–17,823 |
| Top-ten transit plus disruption | 0–25 |
| Top-30 range at 3 probes | 17,781–17,838 |
| Top-30 range at 4 probes | 17,766–17,823 |
| Top-30 transit plus disruption | 0–30 |

The minimum top-ten margins at four probes are 323 for S1, 331 for S2, 345 for S3 and 595 overall. At three probes these margins increase by 5 per student and 15 overall. The top 30 all earn 1.0000 at both probe budgets. The cutoff is strict at ranks 10 and 30. Raising the depth and reputation of `COURSE-GEN-10` lets additional low-transit schedules outrank the 50-point transit schedule at the old rank-30 cutoff and preserves the original top ten.

The student thresholds sum to 16,675. Moving one student on the four-probe oracle to one point below their threshold while holding the other two nets fixed gives totals of 17,471, 17,482 and 17,365. All exceed the aggregate threshold. The tests also replay enrollment sequences that isolate C6–C12, with evidence mutations for C1–C5. The C8 fixture has 55 transit points and zero north–south short-break violations. Each mutation costs exactly the weight of one checkpoint.

The 20 surface variants use public reputation and workload, varying reliance on the highest historical record and making up to two local substitutions. They score 0.0900 each and have at least 50 transit points. Their point shortfalls below the four satisfaction thresholds range from 270–2,237 (S1), 370–2,101 (S2), 604–3,005 (S3), and 1,769–7,764 (total). The reference solver earns 1.0000 through the live three-service workflow.
