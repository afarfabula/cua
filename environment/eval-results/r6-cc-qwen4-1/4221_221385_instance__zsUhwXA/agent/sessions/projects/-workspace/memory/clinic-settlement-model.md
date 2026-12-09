---
name: clinic-settlement-model
description: Reverse-engineered revenue/loss rules for the 心脑代谢 clinic scheduling services (8081/8082/8083) in /workspace
metadata:
  node_type: memory
  type: project
  originSessionId: 55bf7d0e-cfee-48f6-a40f-64f3d5967f81
  modified: 2026-12-09T02:29:35.763Z
---

Settlement model recovered exactly from `/api/desk/history` (verified against a live probe on 2026-12-09):
- Base revenue per group = cohort_size × (c + Σ β·doctor_attr + pm·[PM]), attrs order proc_depth/comm_patience/speed_rate/mdt_coord/followup_rigor.
  CARDIO c=1810 β=(-332,-87,73,249,-191) pm=38; NEURO c=764 β=(608,-40,-192,-400,364) pm=-33; METAB c=-833 β=(134,192,28,-96,30) pm=0. preferred_half has NO direct revenue effect.
- MDT bonus (same half-day, two different doctors both mdt_coord≥7): CN 480, CM 520, NM 440, split half to each track. Continuity (INIT AM + FOLLOWUP PM, different doctors): C 380, N 360, M 340 to own track.
- Fatigue cancel loss = 70 × PM_group_count × (full_day_count−2) per doctor with full_day≥4 (VIP counts) and PM≥2. Overtime loss = session load vs that week's budget (history weeks carry their own budgets); keep load ≤ catalog base_minutes.
- Wave1 backlash: 2 wave1 groups on one doctor, or any wave1 session over budget → 480 cancel + cap−1. Release ticket (D5_PM +1 slot +45 min) only if zero backlash, D5 ≤1 wave1 group and D5_PM empty in wave1.
- Handover JSON image room_no labels are SWAPPED vs the photos' door plates: crowded/narrow = rooms 302 (D2) and 405 (D4); spacious = 308 (D1), 502 (D5). fragile_mobility groups must avoid D2/D4. D3_AM bans fasting_lab; D6_PM bans cardiac_stress.
- Track→doctor affinity: CARDIO→D5/D4, NEURO→D1/D6, METAB→D2/D3. D1_AM holds VIP (1 patient slot, 45 min). Probe cost 25 each, max 4.

**Why:** these rules are not documented anywhere in /workspace; re-deriving them costs many fits/probes.
**How to apply:** reuse coefficients to score candidate schedules offline, spend ≤1 probe to confirm, then push wave1 spread one-group-per-doctor. See [[clinic-week-2026-12-09-result]].
