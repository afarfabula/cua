# Global optimality certificate

The protected PSA occupies slot 0. For any other slot, the maximum undiscounted contribution is 1.40 × 1.23 × 145 = 249.69. If a schedule has a collision, remove one of its two contributing plays. Gross decreases by at most 249.69: all later plays of that brand have unchanged or improved decay. Collisions decrease by at least one and fatigue does not increase, so the 1000 penalty decrease strictly dominates. Similarly, removing a sixth-or-later play decreases fatigue by one, does not increase collisions, and loses at most 249.69 in gross. Repeating these operations transforms any schedule with collisions or fatigue into a strictly better collision-free, fatigue-free schedule. Empty slots are permitted in this upper-bound argument.

The reference allocation attains 6221.5811 and satisfies the exposure minimums. The Python solver checks feasible pair exchanges, which establishes a local optimum only; it does not prove the global bound.
