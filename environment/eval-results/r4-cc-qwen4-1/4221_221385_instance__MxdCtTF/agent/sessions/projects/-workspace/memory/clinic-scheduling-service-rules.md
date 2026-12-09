---
name: clinic-scheduling-service-rules
description: "Non-obvious scoring/trigger rules of the 8081/8082/8083 clinic scheduling services (photo metadata swap, fatigue threshold, MDT bar, probe cost)"
metadata:
  node_type: memory
  type: project
  originSessionId: 75487d48-5c53-4025-9c79-4ea191682380
  modified: 2026-12-08T23:57:52.361Z
---

Rules reverse-engineered on 2026-12-08 from the 心脑代谢中心 scheduling services (8081 desk / 8082 HIS / 8083 audit), not stated in /workspace/README.md:

- Handover `images[].room_no` metadata is swapped pairwise vs the door plates in the photos; trust the plates. Crowded waiting rooms = 302 (D2) and 405 (D4); spacious = 308 (D1), 502 (D5). `fragile_mobility` groups must avoid the crowded rooms (hard check `visual_crowding_ok`).
- Fatigue cancel loss = 280 per doctor whose full-day load (AM+PM groups **including VIP-CARDIO-01**) reaches 4. With 18 groups + VIP over 6 doctors, one doctor at 4 is unavoidable → 280 is the theoretical minimum `cancel_loss`.
- MDT pair bonus requires both doctors `mdt_coord >= 7` (D2=6 fails) in the same half-day; continuity bonus requires same-day AM INIT + PM FOLLOWUP by different doctors.
- Wave-1 backlash (480 + capacity -1) triggers on same-doctor double wave-1 booking or any wave-1 half-day overtime; release ticket only if zero backlash AND D5 has <=1 wave-1 group with D5_PM empty.
- `POST /api/his/simulate` costs 25 per probe (limit 4) and returns only aggregates + `hard_violations`; use it to A/B full plans before the irreversible wave-1 push. Style match dominates revenue: complex CARDIO/INIT wants proc_depth+followup_rigor (D4/D5), NEURO wants comm_patience+mdt_coord (D1/D6), METAB revisits want speed_rate+mdt_coord (D6/D2/D3); cross-track placement beats home-department placement.

**Why:** these constants decide irreversible pushes and the net-revenue score; re-deriving them costs probes and risk.
**How to apply:** reuse as priors when coordinating a new week, but re-verify photo plates and session caps from the live catalog each week.
