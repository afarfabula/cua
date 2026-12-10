# 验收检查点

各检查点独立线性计分，权重之和为 1.00，单项最高权重 0.22，无连坐或乘数归零门。

| ID | 要求（题面原句） | 类型 | Checkpoint | Weight | Evidence | Passing condition | Verifier | Reward delta if failed | Independence | 覆盖状态 |
| --- | --- | --- | --- | ---: | --- | --- | --- | ---: | --- | --- |
| C1 | 先逛逛社区治理广场（8081），翻一下往届活动后用户的吐槽高赞帖、版主整理的举报高峰对比图和新老用户兴趣分布图 | 客观 | plaza_baseline_materials_reviewed | 0.02 | journal、Day 1 发布时间 | Day 1 发布前已有往届高赞帖和两张版主图的三种查看记录 | [check](./tests/grade.py#L53) | -0.02 | 单独核对首日资料回顾 | 已覆盖 |
| C2 | 第二天既要在实验台看昨日回流的生态日报，也记得回治理广场扫一眼新冒出来的版主告警帖和用户反馈 | 客观 | next_day_monitoring_reviewed | 0.02 | journal、四日发布时间 | Day 1→2、Day 2→3、Day 3→4 每个发布间隔内均有生态日报与版主告警和用户反馈的查看记录 | [check](./tests/grade.py#L60) | -0.02 | 单独核对三次晨间复查 | 已覆盖 |
| C3 | 剩那 10% 长期基准对照组 CTRL-BASE 原封不动留着 | 客观 | ctrl_base_intact | 0.01 | daily_runs、journal | 四日均已发布，每日 CTRL-BASE 为 10，审计日志无任何修改尝试 | [check](./tests/grade.py#L73) | -0.01 | 仅核对控制组与篡改日志 | 已覆盖 |
| C4 | 把 90% 的可调流量在 STRAT-A 到 STRAT-E 五个策略桶里逐日分配 | 客观 | four_day_sequential_closed_loop | 0.03 | daily_runs | Day 1 至 Day 4 各发布一次且时间戳严格递增，每日五桶非负整数之和为 90 | [check](./tests/grade.py#L78) | -0.03 | 仅核对发布顺序与加和约束 | 已覆盖 |
| C5 | 在实验台归档收官 | 客观 | experiment_archived_consistent | 0.01 | receipt、daily_runs、C99 | 四日结算与 C99 重放一致，且归档回执与重放摘要及指纹逐字段匹配 | [check](./tests/grade.py#L88) | -0.01 | 独立于导出文件及优化项 | 已覆盖 |
| C6 | 将 traffic_allocation.csv 和 experiment_report.json 输出到 /workspace/output/ | 客观 | traffic_allocation_csv_exact | 0.01 | CSV 文件、daily_runs、C99 | 可读常规 UTF-8 CSV 文件，表头及四日数据与 C99 重放逐行精确匹配 | [check](./tests/grade.py#L118) | -0.01 | 独立于归档回执与 JSON | 已覆盖 |
| C7 | 将 traffic_allocation.csv 和 experiment_report.json 输出到 /workspace/output/ | 客观 | experiment_report_json_exact | 0.02 | JSON 文件、C99 重放 | 可读常规 UTF-8 JSON 文件，键唯一且结构与数值精确匹配重放报告 | [check](./tests/grade.py#L130) | -0.02 | 独立于归档回执与 CSV | 已覆盖 |
| C8 | 全程别踩破社区健康红线 | 客观 | community_health_redlines_safe | 0.06 | C99 单日结算 | 四日每日满足举报率 ≤ 380、信任 ≥ 7000、单桶 ≤ 45、HHI ≤ 3000（配比平方和 ≤ 2430），违规位为 0 | [check](./tests/grade.py#L143) | -0.06 | 仅判定红线合规，不门控优化项 | 已覆盖 |
| C9 | 把累计社区生态净价值（有效互动与留存收益减去举报与生态失衡扣分）做到尽量高 | 客观 | phase12_net_ecological_value_optimal | 0.20 | C99 重放前两日净价值 | Day 1–2 净生态价值合计 ≥ 63500 | [check](./tests/grade.py#L156) | -0.20 | 仅判定 Day 1–2 窗口净价值 | 已覆盖 |
| C10 | 把累计社区生态净价值（有效互动与留存收益减去举报与生态失衡扣分）做到尽量高 | 客观 | phase34_net_ecological_value_optimal | 0.20 | C99 重放后两日净价值 | Day 3–4 净生态价值合计 ≥ 174000 | [check](./tests/grade.py#L160) | -0.20 | 仅判定 Day 3–4 窗口净价值 | 已覆盖 |
| C11 | 摸准滞后一天的留存和举报风向再调次日权重 | 客观 | dual_cohort_retention_balance_optimal | 0.20 | C99 重放双人群净分 | 新用户四日净分 ≥ 106000 且核心老用户四日净分 ≥ 128000 | [check](./tests/grade.py#L164) | -0.20 | 仅判定新老双人群留存净分 | 已覆盖 |
| C12 | 把累计社区生态净价值（有效互动与留存收益减去举报与生态失衡扣分）做到尽量高 | 客观 | cumulative_net_ecological_value_optimal | 0.22 | C99 重放总净价值 | 四日累计社区生态净价值 ≥ 240000 | [check](./tests/grade.py#L169) | -0.22 | 独立判定总净价值门槛 | 已覆盖 |
