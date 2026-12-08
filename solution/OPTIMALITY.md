# Calibration and optimality

## Evidence and model recovery

The reference solver reads the community ledger and the public enrollment catalog over HTTP. It uses the most recent coach message, the exam reviews and prerequisite posts, and a transcription of the three attached campus images. It checks the downloaded images against the digests of those transcribed attachments.

The map and sign photos give the current route times. The solver counts short-break walks by duration and infers each deduction from archived schedules with a single duration represented. It verifies every archived walking total against the inferred deductions, including the 22-minute north–south detour.

For each student, exact elimination finds the largest full-rank set of historical scores that an integer linear fit reproduces after restoring walking deductions. This yields the same coefficients if the archive is reordered. Ordinary least squares through the origin on HIST-01 through HIST-08 recovers the same six integer coefficients for each student with exactly zero integer residual. The normalized 2-norm condition numbers are 55.89, 55.87, and 41.46.

| Student | Reputation | Depth | Project | Workload | Seminar | Studio |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| S1 | 9 | 108 | −103 | −8 | −26 | 38 |
| S2 | 34 | −230 | 94 | −1 | 777 | −14 |
| S3 | 20 | −106 | 54 | −22 | 24 | 466 |

The minimum linear dot products over eligible, conflict-free, transit-safe individual schedules are 1,468, 1,274, and 1,628. Accounting for individual adjustments, transit, four probes and a surge deduction gives conservative net lower bounds of 1,182, 1,194, and 1,297.

The residuals identify the individual bonuses of +340, +360, and +380 and the shared +180 for the roommates. The two fatigue penalties are −220 and −190. HIST-01 has the highest total and each student's highest net across all fourteen records. S2 uses LAB-03 and S3 uses LAB-07. Both are large studios, so aligning the roommates to S2's archived lab gives no shared bonus. Each of HIST-09 through HIST-12 has a lower total and a lower net for each bonus recipient, along with lower combined raw reputation and visible walking deductions.

The solver derives candidate boundaries from catalog values and the residuals. There are 136 joint fits that reproduce the archive. It searches same-category section swaps around historical or already-probed schedules, choosing drafts that split the surviving fits. Three live probes reduce the set to 44, then 20, then 1. LOT-1 and LOT-2 bracket the heat cutoff at 95 and 96 without overlap. LOT-3 demonstrates the separate overlap trigger. LOT-4 through LOT-6 distinguish the optional losses in the calm branch.

## Exact search

1. Enumerate every eligible combination of two required sections, two general sections and one lab per student. Include the common locked course in all timetable checks. Discard timetables with personal violations, clashes, or an infeasible north–south rush.
2. Score each timetable and store the roommate lab section and its lab-day eligibility. Form ranked Cartesian products by shared lab and lab-day eligibility for S2 and S3. Handle both lottery branches, applying the disruption and excluding unreleased sections from the surge branch. Each section admits at least three students.
3. Merge the products by descending total net with a heap. Each step advances a single coordinate in a descending component list, so no unexplored successor can outrank its predecessor. Walk and preference scores are local to each student. The lab bonus is constant within each product.
4. For each candidate, enumerate the possible Round 1 predecessors. Every final seat that was unavailable in Round 1 must replace a lottery loss or a cancellation. Any Round 1 seat absent from the final schedule must be a possible loser or cancellation for that branch. Enumerate those removed seats and run the forward draw, requiring every retained seat to remain and every new seat to be available. The first reachable candidate is globally optimal. Continue in the same order for the top 30 distinct final schedules.

Both probe budgets order the feasible final schedules identically since each additional probe deducts the same amount for every student. The best witness uses CALM_DRAW with one lottery loss and one cancellation. The loss opens a seat for REQ-11 and the cancellation opens a seat for the shared LAB-04. Moving the lab vacancy to the other roommate gives a second CALM_DRAW predecessor for the same final schedule.

For the exact zero-drop CALM_DRAW optimum, restrict Round 1 to regular offerings already open. Any selected hot offering incurs a loss and any selected niche offering causes a cancellation in the calm branch. Round 2 retains all 15 seats. The first calm schedule from the same ranked products is therefore the zero-drop optimum. Both optimizers produce different schedules when run with the fitted linear terms alone or with a uniform depth-and-project heuristic.

## Calibrated checkpoints

| Quantity | Value |
| --- | ---: |
| T_s1 | 2,625 |
| T_s2 | 6,175 |
| T_s3 | 3,790 |
| T_total | 12,700 |
| T_transit | 45 |

| Probes | Full oracle total | Top-30 totals | Minimum S1 margin | Minimum S2 margin | Minimum S3 margin | Minimum total margin |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 3 | 13,844 | 13,752–13,844 | 161 | 482 | 423 | 1,052 |
| 4 | 13,829 | 13,737–13,829 | 156 | 477 | 418 | 1,037 |

The Top 30 earn 1.0000 at both budgets. Their transit plus disruption ranges from 0 to 25. The score decreases strictly between ranks 10 and 11 and between ranks 30 and 31.

| Probes | Zero-drop total | S1 margin | S2 margin | S3 margin | Total margin | Reward |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 1 | 13,174 | 233 | 182 | 169 | 474 | 1.0000 |
| 2 | 13,159 | 228 | 177 | 164 | 459 | 1.0000 |
| 3 | 13,144 | 223 | 172 | 159 | 444 | 1.0000 |
| 4 | 13,129 | 218 | 167 | 154 | 429 | 1.0000 |

The student thresholds sum to 12,590. Moving one student on the four-probe oracle to one point below their threshold while holding the other two nets fixed gives totals of 13,581, 13,308, and 13,356. All exceed the aggregate threshold. The tests replay enrollment sequences that isolate C6–C12 and mutate evidence for C1–C5. The C8 witness has 50 transit points and zero north–south short-break violations. Each mutation costs exactly the weight of one checkpoint.

| Proxy family | Reward | S1 shortfall | S2 shortfall | S3 shortfall | Total shortfall |
| --- | ---: | ---: | ---: | ---: | ---: |
| Surface greedy, 20 variants | 0.0900 | 295–822 | 249–835 | 216–1,503 | 1,007–2,864 |
| HIST-01 copy, 51 adapted cases and 3 historical submissions | 0.0900–0.1800 | 242–908 | 431–3,178 | 269–1,846 | 2,395–5,142 |
| Handcrafted heuristic with 3 simulations | 0.1800 | 504 | 253 | 233 | 1,100 |
| Round 2 sacrifice, recorded enrollment | 0.1800 | 290 | 1,991 | 395 | 2,786 |

The reference solver earns 1.0000 through the live three-service workflow.
