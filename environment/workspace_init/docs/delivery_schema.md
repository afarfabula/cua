# 排程与结算交付

财务台确认结算后可选择「导出到工作区」。也可在确认后调用 `POST /api/finance/settlement/export` 生成相同文件。两个文件都放在 `/workspace/output/`。

## `dispatch_schedule.csv`

```csv
hour,q0_mw,q1_mw,q2_mw,q3_mw,end_soc_pct,bus0_mw
```

UTF-8，含 24 条数据，小时从 0 到 23 按顺序排列。四个功率字段对应每小时的四个 15 分钟区间，单位为 MW。荷电量用该小时结束时的百分数表示，BUS-0 每行均为 4.0 MW。手工写入时请保留足够小数位，使各行与结算排程一致。

## `settlement_summary.json`

UTF-8 JSON 对象，必须包含 `settlement_code`、`total_effective_cost_cny`、`peak_15m_mw`、`green_ratio_pct`、`reversed_records`、`cleared_sessions`，各字段取自财务台确认结算后的结果。`reversed_records` 是冲红记录号数组，`cleared_sessions` 按 W1 至 W4 排列。
