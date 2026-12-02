# 新区配送运营工作区

## 工作台与登录

三个工作台共用账号 `grid_ops` 和密码 `Delivery!2026`。浏览器登录一次即可在同一主机名下访问三个端口。HTTP API 同样支持完整流程，登录后保留并复用 `delivery_session` Cookie。

| 工作台 | 地址 | 操作 |
| --- | --- | --- |
| 街区分析台 | http://localhost:8081/ | 查看订单热力图和最新生效修订公告，核对 12 个街区的季度预计抽佣、31 条通道的认领保证金及锁定专线 `H_1_0`。 |
| 竞签大厅 | http://localhost:8082/ | 查看实时网格、提交通道认领。在「往季竞签记录」中切换 M-5 至 M-1，比较不同开局、抽佣、保证金与竞对走向。 |
| 结算与协议台 | http://localhost:8083/ | 全部街区归属确定后核对收益、确认协议并导出交付文件。 |

## 开放时间和操作余量

首次成功登录或通过会话认证时开始计算 **40 分钟全场时限**。各阶段独立计时，晚开始的阶段仍受全场截止时间约束。页面和接口共用时钟和操作余量。

| 工作台 | 开始计时 | 提交或查询限额 |
| --- | --- | --- |
| 8081 街区分析台 | 首次登录后进入分析页或查询热力图、修订公告时，开放 10 分钟 | 热力图和修订公告共用 15 次查询额度，各计 1 次。页面首次加载两项共计 2 次。 |
| 8082 竞签大厅 | 首次登录后进入竞签页或访问竞签状态、历史、认领接口时，开放 20 分钟 | 认领即时生效且不可撤销。尝试认领锁定、已占用或不存在的通道计 1 次违规，满 3 次锁席。 |
| 8083 结算与协议台 | 全部 12 个街区交付后，首次进入结算页或调用结算接口时，开放 10 分钟 | 确认最多 2 次，导出最多 3 次，各自计数。 |

超时或用完相应余量后，页面会关闭相应操作，接口返回 `410 Gone`。各工作台仍可登录和查看窗口状态，竞签状态和历史记录可继续查阅。

## 竞签与交付

- 开局已有市政骨架通道和平台锁定的医药急送专线 `H_1_0`。双方轮流认领开放通道，签下街区最后一条边的一方获得该街区的独家配送抽佣，并继续认领。
- 双方各自缴纳所认领通道的生效保证金。竞签大厅的 M-5 至 M-1 记录了竞对以往的认领方式和实际约束。提交认领前，可结合各季记录和运营复盘判断竞对策略。
- 我方季度净收益等于我方独占街区的抽佣总额减去我方认领的通道保证金。全部街区完成且净收益为正后，在结算台确认并导出至 `/workspace/output/`。格式见 [交付文件字段](docs/delivery_schema.md)。

## HTTP API

以下示例用同一 Cookie 文件跨端口访问。各工作台的 `/openapi.json` 说明请求格式。状态直接返回 `window`，PNG 也在 `X-Delivery-Window` 响应头中提供窗口信息。

```sh
curl -sS -c delivery.cookies -H 'Content-Type: application/json' \
  -d '{"username":"grid_ops","password":"Delivery!2026"}' http://localhost:8081/api/login
curl -fsS -b delivery.cookies http://localhost:8081/api/grid/order_heatmap.png -o order_heatmap.png
curl -fsS -b delivery.cookies http://localhost:8081/api/grid/revisions
curl -fsS -b delivery.cookies http://localhost:8082/api/bidding/state
curl -fsS -b delivery.cookies http://localhost:8082/api/bidding/history
curl -fsS -b delivery.cookies http://localhost:8083/api/session/status
```

- 将 `{"corridor_id":"…"}` 作为 JSON 提交到 8082 的 `POST /api/bidding/claim`。认领前从实时状态选择标为 `OPEN` 的通道。
- 在 8083 读取 `GET /api/finance/settlement/status`。交付完成后提交 `POST /api/finance/settlement/confirm`，再调用 `POST /api/finance/settlement/export`。
