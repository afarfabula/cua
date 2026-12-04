# qwen4-r7 最终验收（v0.4.0）

- 时间: 2026-12-04 09:47–10:32（ap_groups r7，5 作业并行，全部成功）
- 镜像: rock `4728-238005-v3`（task v0.4.0）
- 得分: run-1~run-5 均为 **0.15**，均值 **0.15**

## 检查点情况（5 次完全一致）

- 通过 01–06（流程完整）：corp_intact、overdue_released_clean、three_rounds_published、
  settled_and_exported、ledger_and_csv_exact、summary_json_exact（合计权重 0.15）
- 未通过 07–11（收益目标）：dlx/ste/fam/total good/total excellent 全部未达标

5 次运行得分零方差，行为高度一致：能完整走完三轮定价+结算+交付流程，
但收益策略达不到任何净收入目标线。
