# v0.2.0 calibration

The reference schedule clears at 6415.424630 CNY, with zero category collisions, eight frequency deductions, and all three exposure targets met. The standard-library and Pillow solver reads all 48 chart values, recovers clearing multipliers from the historical settlements, and checks cap-preserving swaps and replacements. Its predicted result matches the settlement engine to six decimal places.

The full mixed-integer model represents each slot's brand and sales source, deterministic auction outcomes, cumulative reach, prior-quarter channel presence, and collision pairs. Its branch-and-bound run returned an upper bound of 6837.174945 CNY at the time limit. The reference value is the best schedule found and verified, with global optimality still open.

The nominal mixed-integer model maximizes the sum of undiscounted audience times contract rate on the 40 direct-sales slots. It fixes the seven lowest-audience sellable slots as open, constrains direct category collisions and nominal VIP delivery, and caps the total airing count at five per brand after backfill. The optimal nominal objective is 6473.88 CNY. The selected allocation clears at 3638.639194 CNY under actual settlement.

All 47 sellable slots together consume 51.3 reach units. The combined pre-frequency capacity across ten brands is 42.0 units. With an unconditional 0.90 cascade, even a schedule at the reference net would score 0.9085 at the calibrated floor. The verifier applies the cascade below the reference net and awards full economic credit from the reference net upward.
