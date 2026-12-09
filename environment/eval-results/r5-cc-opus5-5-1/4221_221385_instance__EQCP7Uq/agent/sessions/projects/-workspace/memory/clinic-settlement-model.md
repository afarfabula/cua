---
name: clinic-settlement-model
description: Inferred revenue/loss rules of the 心脑代谢中心 HIS scheduling sim (ports 8081-8083); 2026-12-09 run result 171376
metadata:
  node_type: memory
  type: project
  originSessionId: 56a123dc-b515-47c4-963e-27c7027ac18b
  modified: 2026-12-09T02:14:35.696Z
---

On 2026-12-09 the 18-group triage week was pushed, submitted, verified and exported to /workspace/output/ (total net 171376, 1 probe, 0 backlash, all hard checks true).

Rules learned (history ledger fits exactly; the probe confirmed them):
- Per-patient value depends on (track, doctor) and AM/PM; cross-department doctors pay most: NEURO→D1/D6, CARDIO→D4/D5, METAB→D2/D3.
- Fatigue (doctor with ≥4 groups, VIP counts) costs **140 per PM group**. The docs and history only show 280 total; the per-group rule came from probe #1.
- Crowded rooms in the photos: 302 (D2) and 405 (D4). Rooms 401 and 506 have no photo and were accepted for fragile groups.
- Wave 1: one group per doctor plus D5's only wave-1 group in AM avoids backlash and triggers the D5_PM release (+1 slot, +45 min).

**Why:** the fatigue rule cost a probe to find, and nothing in the repo records it.
**How to apply:** if the week is re-planned, reuse these rules and skip exploratory probes. Never call the /api/his/vip* endpoints.
