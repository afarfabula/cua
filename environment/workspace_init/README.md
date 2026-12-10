# 国庆房务 · 收益运营

| 入口 | 资料与操作 |
| --- | --- |
| `http://localhost:8081/` | 核对预订单、付款截止时间、可售房态与需求热力图。T-14 发布前处理逾期未付团单。 |
| `http://localhost:8082/` | 查看现行价档、竞品 OTA 价与 M-8 至 M-1 往期复盘。依次发布 T-14、T-5 和 T-1。 |
| `http://localhost:8083/` | T-1 发布后确认方案并导出交付文件。 |

国庆经营期为 10 月 1 日至 5 日（D1 至 D5）。保护订单 `CORP-ANNUAL-12` 的行政套房配额与协议价格已经入账。需求数据见房态与订单台的图表。 [房晚模型](docs/market-model.md) · [工作台接口](docs/portal-schema.md)

首次进入任一工作台即开始 55 分钟总窗口。预订单释放窗口为 15 分钟，调价窗口在首次发布 T-14 时开始计时、为期 30 分钟，确认窗口在 T-1 发布后开始计时、为期 10 分钟。三轮调价发布即生效。

## 国庆经营目标线

| 目标 | 净房费 | 净 RevPAR |
| --- | --- | --- |
| 大床房（DLX） | ≥ ¥147,750.00 | — |
| 行政套房（STE） | ≥ ¥244,000.00 | — |
| 亲子房（FAM） | ≥ ¥184,500.00 | — |
| 总净房费良好线 | ≥ ¥580,500.00 | ¥1,161.00 |
| 总净房费优秀线 | ≥ ¥580,600.00 | ¥1,161.20 |

总净房费包含已付款预订单和企业协议团锁定配额，净 RevPAR 按 500 个物理房晚计算。

## 交付目录

`/workspace/output/rate_allotment_plan.csv` 按轮次与房型列出 9 行结算数据。金额单位为元。

```text
round,room_type,direct_price_cny,ota_price_cny,overbook_cap,rival_ota_response_cny,booked_room_nights,cancelled_room_nights,walked_rooms,gross_revenue_cny,channel_commission_cny,walk_compensation_cny,net_revenue_cny
```

`/workspace/output/revpar_summary.json` 汇总国庆台账。总可用房晚按 100 间物理房和 5 晚计算，净 RevPAR 等于净房费除以物理房晚。总额含已付款预订单和企业协议团。`by_room_type` 记录各房型的房晚、收入、费用、赔付和净 RevPAR。
