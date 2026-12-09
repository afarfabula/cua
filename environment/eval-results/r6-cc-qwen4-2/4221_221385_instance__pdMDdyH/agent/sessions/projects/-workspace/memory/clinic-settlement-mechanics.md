---
name: clinic-settlement-mechanics
description: "Reverse-engineered settlement rules for the /workspace clinic scheduling services (8081/8082/8083) — style weights, wave1 SMS rules, fatigue threshold, crowded rooms"
metadata:
  node_type: memory
  type: project
  originSessionId: 416b38d1-190a-4b6b-b10f-a42e50964443
  modified: 2026-12-09T02:31:54.525Z
---

心脑代谢门诊排班（/workspace，服务 8081/8082/8083）的结算机制不在 README 里，是从 14 周历史台账回归 + 4 次预检实测反推的（2026-12-09 验证）：

- 履约收益按「人数 × (方向截距 + 五项专长加权和)」线性结算，权重按专病方向而非按组：CARDIO 偏好 mdt_coord/speed_rate、厌恶 proc_depth/followup_rigor（专家排序 D4>D5>D3≈D2>D6>D1）；NEURO 偏好 proc_depth/followup_rigor、厌恶 speed_rate/mdt_coord（D6>D1>D2>D3>D4>D5）；METAB 偏好 comm_patience/proc_depth（D2≈D3>D1>D6>D4>D5），METAB 系数为整数且拟合残差 0。CARDIO 仍有约 ±2% 的组级偏差，无法用单属性假设解释。
- MDT 协作收益：配对两组同半日、不同专家、双方 mdt_coord>=7，每方向 +240 左右；衔接收益：INIT 上午 + FOLLOWUP 下午、不同专家（可跨天），+340 左右。
- 疲劳退号：专家全天号位（含 VIP 固定号）>=4 触发下午退号折损 280。18 组 + VIP = 19 号位 / 6 专家，必然恰有一位专家 4 号位，280 折损无法避免；最优是让 D6 承担。
- 首轮短信规则：同一专家两个首轮组（即使分上下午）或首轮半日超时 → 退号单 + 容量 -1 + 480 折损；六组首轮分落六位专家可完全避免。D5 首轮 <=1 组且 D5_PM 首轮为空 → 生成候补释放单（CLAIM_RELEASE 给 D5_PM +1 组 +45 分钟）。P14 改约单 APPROVE_SWAP 后仅 P14 可在第二轮换位。
- 诊室巡检实拍：302(D2)、405(D4) 走廊拥挤，行动不便组（P01/P04/P07/P13）禁排；308(D1)、502(D5) 通畅。交班限制：D3_AM 拒空腹化验组（P07/P14），D6_PM 拒心脏负荷组（P13）。
- 预检 simulate 只回聚合净收益 + hard_violations，无分组明细；上限 4 次、每次 25 成本。推送 wave1 不可撤回，务必先预检再推。

**Why:** 这些规则只能靠回归历史台账和预检实测获得，重跑一遍成本很高。
**How to apply:** 再排该门诊时直接用上述权重/规则构造候选，先 simulate 验证再 push；优化脚本思路见 /tmp/scripts/opt2.py（若仍在）。