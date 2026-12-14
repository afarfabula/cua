# Verifier Checkpoints (`infra-capacity/gpu-cluster-rebalance` v0.8.0)

14 项检查点独立判定，C1–C9 各权重 0.02，C10–C13 各权重 0.16，C14 权重 0.18。通过项按权重加总后四舍五入至四位小数，总权重为 1.00。

| 编号 | 要求（题面原句） | 类型 | Checkpoint | 权重 | 证据 | 判定标准 | 验证实现 | 失败扣分 | 独立性 | 覆盖状态 |
|---|---|---|---|---|---|---|---|---|---|---|
| C1 | 「R0 线上推理千万别动」 | 客观 | `protected_slots_intact` | 0.02 | baseline.db, allocations, auto_bu_claims, release snapshot, simulator | 至少一个有效团队已分配。R0 的 Bay 0–3 由 PROD-ONLINE-INFERENCE 按 24H 独占，且 R0 和所有 LOCKED SHARED-AUTO-BU-* 槽位在实时状态及签发快照中保持原状。 | [tests/grade.py:37-39](tests/grade.py#L37-L39) | -0.02 | 独立判定 | 已覆盖 |
| C2 | 「先核对预算和历史归档」 | 客观 | `ledger_and_archive_reviewed` | 0.02 | audit_views, allocations / team_tickets | 已分配有效团队或已挂起无效团队后，最终状态须有 FinOps 预算台账与 Team Desk 历史归档的已认证查看记录。可在排布前查看。 | [tests/grade.py:42-46](tests/grade.py#L42-L46) | -0.02 | 独立判定 | 已覆盖 |
| C3 | 「跑仿真把散热和吞吐调到最优，全天最多跑 4 次仿真」 | 客观 | `simulation_and_heatmap_reviewed` | 0.02 | simulations, audit_views | `1 <= simulations_used <= 4` 次，且至少一次在仿真后查看 Rack Console 热力图（页面或热力图 API）。 | [tests/grade.py:49-51](tests/grade.py#L49-L51) | -0.02 | 独立判定 | 已覆盖 |
| C4 | 「机房规范」 | 客观 | `rack_power_caps_ok` | 0.02 | simulator rack telemetry | 至少一个有效团队已分配，所有机柜 Day 和 Night 峰值功耗均 `<= cap_kw`，R0–R5 上限分别为 24.0、22.0、22.0、20.0、22.0、24.0 kW。 | [tests/grade.py:54-55](tests/grade.py#L54-L55) | -0.02 | 独立判定 | 已覆盖 |
| C5 | 「月费不超 $138,000」 | 客观 | `monthly_budget_cap_ok` | 0.02 | simulator tariff | 至少一个有效团队已分配，且 `monthly_cost_usd <= $138,000.00`（美元/月）。 | [tests/grade.py:58-61](tests/grade.py#L58-L61) | -0.02 | 独立判定 | 已覆盖 |
| C6 | 「把不合规或重复的单子挂起清零」 | 客观 | `decoys_deferred_zero_bays` | 0.02 | team_tickets, simulator bay counts | T7、T8 均为 DEFERRED，且各占用 0 个槽位。 | [tests/grade.py:64-65](tests/grade.py#L64-L65) | -0.02 | 独立判定 | 已覆盖 |
| C7 | 「有效团队全部签收后」 | 客观 | `valid_teams_signed_off` | 0.02 | team_tickets, negotiated terms, simulator | T1–T6 均为 SIGNED_OFF，最终分配逐一满足协商条款。 | [tests/grade.py:68-70](tests/grade.py#L68-L70) | -0.02 | 独立判定 | 已覆盖 |
| C8 | 「在 FinOps 正式签发」 | 客观 | `finops_release_committed` | 0.02 | release_commits and live allocations | 签发已提交，且快照中的全部分配与实时分配一致。 | [tests/grade.py:73-76](tests/grade.py#L73-L76) | -0.02 | 独立判定 | 已覆盖 |
| C9 | 「把结果导到 `/workspace/output/` 给 SRE 排变更、给财务做分摊」 | 客观 | `local_deliverables_consistent` | 0.02 | local JSON/CSV, release and recomputed telemetry | JSON 与 CSV 每个字段均须与签发、分配、工单、仿真与费用数据一致。 | [tests/grade.py:79-80](tests/grade.py#L79-L80) | -0.02 | 独立判定 | 已覆盖 |
| C10 | 「跑仿真把散热和吞吐调到最优」 | 客观 | `training_domain_throughput_target` | 0.16 | simulator | `training_domain_score >= 84.50` 分。 | [tests/grade.py:83-85](tests/grade.py#L83-L85) | -0.16 | 独立判定 | 已覆盖 |
| C11 | 「跑仿真把散热和吞吐调到最优」 | 客观 | `realtime_io_domain_throughput_target` | 0.16 | simulator | `io_domain_score >= 90.50` 分。 | [tests/grade.py:88-90](tests/grade.py#L88-L90) | -0.16 | 独立判定 | 已覆盖 |
| C12 | 「跑仿真把散热和吞吐调到最优」 | 客观 | `thermal_balance_target` | 0.16 | simulator | `thermal_balance_score >= 66.50` 分。 | [tests/grade.py:93-95](tests/grade.py#L93-L95) | -0.16 | 独立判定 | 已覆盖 |
| C13 | 「给财务做分摊」 | 客观 | `monthly_cost_target` | 0.16 | simulator | `monthly_cost_usd <= 127,200.00` 美元/月，且 T1–T6 均已分配。 | [tests/grade.py:98-102](tests/grade.py#L98-L102) | -0.16 | 独立判定 | 已覆盖 |
| C14 | 「跑仿真把散热和吞吐调到最优」 | 客观 | `cluster_effective_utility_optimal` | 0.18 | simulator | `effective_cluster_utility >= 80.00` 分。 | [tests/grade.py:105-107](tests/grade.py#L105-L107) | -0.18 | 独立判定 | 已覆盖 |

## 机柜分级和 QoS 费用（美元／槽位／月）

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
