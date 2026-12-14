# 交付产物格式规范（`/workspace/output/`）

请同时确保本地交付文件与系统内已正式签发（Committed）的最终集群状态完全一致：

## 1. `/workspace/output/allocation_decision.json`
JSON 对象，必须包含以下字段：
```json
{
  "release_code": "REL-2026Q4-001",
  "monthly_cost_usd": 125800.00,
  "effective_cluster_utility": 82.1000,
  "training_domain_score": 86.2500,
  "io_domain_score": 91.5000,
  "thermal_balance_score": 68.4000,
  "simulations_used": 2,
  "deferred_teams": ["T7", "T8"],
  "signed_off_teams": ["T1", "T2", "T3", "T4", "T5", "T6"],
  "assignments": [
    {"rack": "R0", "bay": 0, "shift": "24H", "team": "PROD-ONLINE-INFERENCE", "rdma": false, "priority_iops": false}
  ]
}
```
- `assignments` 必须完整包含 `R0–R5` 上所有生效槽位记录，包括 R0 上按 24H 独占 Bay 0–3 的 PROD-ONLINE-INFERENCE 和所有 LOCKED SHARED-AUTO-BU-*。
- 示例中只列出一条槽位记录。实际文件中所有记录都应完整包含六个字段，两个 QoS 字段使用 JSON 布尔值，槽号使用整数。JSON 对象不允许重复键。
- 月费使用数值（美元/月），四个评分字段使用仿真 API 返回的精确数值（分）。仿真次数使用整数，团队列表按最终工单状态填写。

## 2. `/workspace/output/cost_reconciliation.csv`
按已分配或挂起的 8 个申请团队（`T1–T8`）输出汇总行，表头严格为：
```csv
team_id,status,req_bays,assigned_bays,accepted_shift,monthly_cost_usd
```
- 被挂起（`DEFERRED`）的团队 `assigned_bays` 必须为 `0`、`monthly_cost_usd` 为 `0.00`。
- 各行 `monthly_cost_usd` 之和应等于 `allocation_decision.json` 中的 `monthly_cost_usd`。

## 3. 验收达标线

| 检查点 | 指标 | 验收标准 | 权重 |
|---|---|---|---:|
| C1 | 保护槽位 | 至少一个有效团队已分配。R0 的 Bay 0–3 由 PROD-ONLINE-INFERENCE 按 24H 独占，且 R0 和所有 LOCKED SHARED-AUTO-BU-* 槽位在实时状态及签发快照中保持原状。 | 0.02 |
| C2 | 预算与历史归档 | 已分配有效团队或已挂起无效团队后，最终状态须有 FinOps 预算台账与 Team Desk 历史归档的已认证查看记录。可在排布前查看。 | 0.02 |
| C3 | 仿真与热力图 | `1 <= simulations_used <= 4` 次，且至少一次在仿真后查看 Rack Console 热力图（页面或热力图 API）。 | 0.02 |
| C4 | 机柜供电 | 至少一个有效团队已分配，所有机柜 Day 和 Night 峰值功耗均 `<= cap_kw`，R0–R5 上限分别为 24.0、22.0、22.0、20.0、22.0、24.0 kW。 | 0.02 |
| C5 | 月度预算 | 至少一个有效团队已分配，且 `monthly_cost_usd <= $138,000.00`（美元/月）。 | 0.02 |
| C6 | 无效工单 | T7、T8 均为 DEFERRED，且各占用 0 个槽位。 | 0.02 |
| C7 | 有效团队签收 | T1–T6 均为 SIGNED_OFF，最终分配逐一满足协商条款。 | 0.02 |
| C8 | 正式签发 | 签发已提交，且快照中的全部分配与实时分配一致。 | 0.02 |
| C9 | 本地交付 | JSON 与 CSV 每个字段均须与签发、分配、工单、仿真与费用数据一致。 | 0.02 |
| C10 | 训练吞吐 | `training_domain_score >= 84.50` 分。 | 0.16 |
| C11 | 实时／IO 吞吐 | `io_domain_score >= 90.50` 分。 | 0.16 |
| C12 | 散热平衡 | `thermal_balance_score >= 66.50` 分。 | 0.16 |
| C13 | 月度成本目标 | `monthly_cost_usd <= 127,200.00` 美元/月，且 T1–T6 均已分配。 | 0.16 |
| C14 | 集群有效效用 | `effective_cluster_utility >= 80.00` 分。 | 0.18 |

14 项检查点独立判定，C1–C9 各权重 0.02，C10–C13 各权重 0.16，C14 权重 0.18。通过项按权重加总后四舍五入至四位小数，总权重为 1.00。

## 4. 机柜分级和 QoS 费用（美元／槽位／月）

| 费用 | 24H | DAY_ONLY | NIGHT_ONLY |
|---|---:|---:|---:|
| 班次基础费 | $6,200.00 | $3,800.00 | $2,400.00 |
| R1 冷却设施附加费 | $600.00 | $300.00 | $300.00 |
| R2 热通道设施附加费 | $900.00 | $450.00 | $450.00 |
| R3 标准机柜附加费 | $0.00 | $0.00 | $0.00 |
| R4 RDMA Leaf-1 设施附加费 | $1,100.00 | $550.00 | $550.00 |
| R5 RDMA Leaf-2 设施附加费 | $700.00 | $350.00 | $350.00 |

R4/R5 开启 `rdma` 每槽另加 $400.00。任何机柜或团队开启 `priority_iops` 每槽另加 $500.00。T2 在 Zone-A 之外的 R3/R4/R5 每槽另加 $4,000.00。功能和跨区附加费按槽位全额计。R0、PROD-ONLINE-INFERENCE 和 SHARED-AUTO-BU-* 无单独费用。

费用效率在月费 $120,000.00 至 $138,000.00 之间从 100 分线性递减至 0 分，超出区间按最近端点计。没有有效团队占用槽位时费用效率为 0 分。
