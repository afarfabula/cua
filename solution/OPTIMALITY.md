# v0.4.0 calibration

## Exact reference

The collision-free, fatigue-free optimum is **7373.024940 CNY**. It uses 40 direct plays and 7 AUTO-RTB plays. CREATIVE-001, CREATIVE-005, and CREATIVE-008 deliver 4.93, 5.79, and 6.33 million effective impressions.

The offline mixed-integer model assigns each sellable slot to one of ten direct creatives or its fixed AUTO-RTB winner. It constrains direct plays per brand, total weighted reach, channel presence across consecutive quarters, simultaneous category exclusions, same-channel adjacency, and VIP exposure. It maximizes gross CNY using the slot audience, creative rate, channel affinity, and applicable auction discount. Gross and net are equal for every feasible allocation in this model.

The total reach is 48.2 and the ten brand caps sum to 50.0. Each brand must therefore use at least 3.2 reach units. The model enumerates eligible per-brand channel counts within that bound and the 5.0 cap. A placement with spare direct capacity can convert a same-brand auction win to direct sales while preserving every constraint and increasing gross. The model can therefore cap the direct count at four and require it to equal the smaller of four and the total airing count.

An offline HiGHS run closed the primal and dual bounds at **7373.024940 CNY** with zero gap. A second run excluded the winning allocation and found the optimal objective infeasible. The reference script reads all chart markers with Pillow, obtains the affinity and auction terms from the history, and validates the certified allocation with the Python standard library before submitting it over the live APIs.

## Calibration fixtures

The nominal model reserves the seven lowest-audience sellable slots for AUTO-RTB. It maximizes the sum of nominal audience times direct contract rate, with four direct plays per brand, direct category exclusions, and nominal VIP exposure. A branch-and-bound enumeration pairs remaining rates and audience values in sorted order to bound each subtree. Its unique optimum is **6474.07 nominal CNY**, and the actual settlement is **4629.242399 CNY**.

The partial fixture ranks each direct slot by its chart audience and channel affinity and places high-rate contracts first while respecting direct category exclusions. It settles at 4311.544499 CNY and scores 0.0900 under v0.4.0. A replay of the archived qwen4-r7 draft choices settles at 2030.132907 CNY and scores 0.0900. An affinity-aware local search that improves the nominal direct schedule by swaps settles at 4993.9 CNY and scores 0.1655. On the actual v0.2.1 evaluation trajectories re-scored under v0.4.0, r10-cc-opus5-5-1 (7373.024940 CNY, 0 collisions, 0 fatigue) scores 1.0000 and r10-cc-qwen4-1 (5614.392302 CNY, 9 collisions, 6 fatigue) scores 0.1453.

The near-optimal fixture settles at 7138.214240 CNY and scores 0.8826 with zero collisions and zero fatigue. It uses four slot swaps from the exact optimum. Exhaustive checks found that clean schedules within two swaps retain at least 7293.487340 CNY, which places them above the requested score band.

The history brackets the reach penalty between a clean 4.9 and a penalized 5.1. Five CH-4K airings are required to reach exactly 5.0. They exceed a single brand's direct cap, and a consecutive-quarter repeat or adjacency collision is unavoidable at that count. The lower chart shows the 5.0 boundary and the engine test checks that equality incurs no reach deduction.
