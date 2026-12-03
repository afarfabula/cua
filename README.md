# Live sports ad scheduling v0.4.0

Plan a four-quarter broadcast across CH-MAIN, CH-4K, and CH-APP. Direct-sales contracts cap the number of booked plays. Lock each quarter to clear open inventory through AUTO-RTB, then confirm and export the settlement.

The traffic desk provides the audience chart and seven historical broadcasts. Finance exposes the contract limits and effective-exposure targets.

The verifier scores twelve independent pass/fail checkpoints, C1–C12. C1–C8 cover data integrity, schedule validity, creative status, VIP exposure, settlement, exports, category collisions, and audience fatigue. C9–C12 each award a fixed weight when the recomputed net revenue reaches that tier. The reward is the sum of the weights for all passing checkpoints, rounded to four decimal places.
