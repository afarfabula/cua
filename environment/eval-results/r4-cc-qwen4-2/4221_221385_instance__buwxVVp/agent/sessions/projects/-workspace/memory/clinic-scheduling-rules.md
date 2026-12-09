---
name: clinic-scheduling-rules
description: Hard-won rule quirks of the /workspace clinic scheduling services (8081/8082/8083) discovered 2026-12-08
metadata:
  node_type: memory
  type: project
  originSessionId: 4978de87-8067-49f2-a585-95cabf7e4cd1
  modified: 2026-12-09T00:10:34.284Z
---

Rules reverse-engineered from history ledger + 4 simulate probes (service source at /opt/clinic9/services is permission-locked; do not attempt to read):

- Handover image metadata is SWAPPED: trust the room plate in the photo, not `room_no`/`url` pairing. Crowded (bad for fragile_mobility): 302 (D2), 405 (D4). Spacious: 308 (D1), 502 (D5). Unphotographed 401 (D3), 506 (D6) pass visual_crowding_ok.
- Sessions have NO day dimension: D1_PM = doctor 1 PM. MDT pair = same half (AM/PM) across different doctors with mdt_coord ≥ threshold; continuity = INIT in AM + FOLLOWUP in PM, different doctors.
- Fatigue cancel 280/doctor when day groups ≥ 4 INCLUDING VIP → with 18 groups (6 doctors × 3) D1 always hits it; 280 is structurally unavoidable.
- preferred_half match adds 0 revenue; METAB style = speed_rate + mdt_coord only (D2 ≡ D3); CARDIO ≈ proc_depth/followup_rigor; NEURO ≈ comm_patience + mdt_coord. Style revenue dominates bonuses.
- Wave1: one group per doctor else backlash 480; D5 wave1 must be AM and D5_PM empty to generate TKT-RELEASE-01 (+1 slot +45 min); TKT-RESCHED-01 (P14) always generated — APPROVE_SWAP avoids 120 loss.
- simulate requires all 18 assignments (partial → 422, not counted); 4 probes/week, cost 25 each; total_net_revenue = Σ track nets − probe_cost. Use probes as exact full-plan oracle.
- Zero-overtime safety: keep raw session load ≤ base_minutes (works under either turnover hypothesis).

**Why:** these cost many fit/probe cycles to discover; re-deriving them wastes the 4-probe budget.
**How to apply:** if rescheduling another week here, reuse the rule set and the probe-oracle method instead of refitting from scratch.
