# 工作台接口

各工作台的 `/openapi.json` 列出可用路由。`GET /api/session/status` 返回当前阶段及其剩余时间，业务请求共用同一会话。

| 端口 | 方法与路由 | 输入与结果 |
| --- | --- | --- |
| 8081 | `GET /api/reservations` | 业务时点及预订单状态、房型、入住夜和付款截止时间。 |
| 8081 | `GET /api/inventory/summary` | 各房型的物理房量和各夜剩余可售间数。 |
| 8081 | `GET /static/demand_cancel_heatmap.png` | 国庆需求与退订图表。 |
| 8081 | `POST /api/reservations/{id}/release` | 以实际逾期未付订单 ID 提交释放。 |
| 8082 | `GET /api/pricing/state` | 合法价档、竞品当前 OTA 价、下一轮及已发布数据。 |
| 8082 | `GET /api/pricing/history` | M-8 至 M-1 八期复盘的开盘数据和三轮台账。 |
| 8082 | `POST /api/pricing/publish` | JSON 包含 `round` 和 `rates`。`rates` 以 `DLX`、`STE`、`FAM` 为键，每项给出整数 `direct_price`、`ota_price`、`overbook_cap`，价格单位为元。 |
| 8083 | `POST /api/finance/confirm` | 确认三轮已完成的方案。 |
| 8083 | `POST /api/finance/export` | 将已确认的 CSV 与 JSON 写入 `/workspace/output`。 |

提交冲突时返回 `409`，字段越界时返回 `422`，窗口关闭或操作额度用完时返回 `410`。每次发布包含三种房型的完整计划。
