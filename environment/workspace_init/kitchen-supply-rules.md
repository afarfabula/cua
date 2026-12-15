# 冷链供应与阶段操作

模拟厨房将四组 D1–D2 所有 B/L/D 餐位的食材类别合计。每个餐位计一份、固定加餐不计。下单时监控以下上限。

| 食材类别 | 前两日配额（份） |
| --- | ---: |
| WHITE_FISH 白肉鱼 | <= 3 |
| LEAN_BEEF 精瘦牛肉 | <= 3 |
| POULTRY 嫩禽肉 | <= 4 |

配额以上的类别在全部 D3–D5 餐位断供。恰好等于配额时供应维持。LEAFY_MUSHROOM（菌菇时蔬）固定在 D3–D5 断供，所以下单后始终可查到断供公告。配额本身并非下单安全门槛。

## 阶段与保存

- `STAGE_1_OPEN` 可保存任意五日草稿。`PUT 8082 /api/plan/slot` 接收 `{"group_id":"GRP-GLU","day":"D1","meal_slot":"B","dish_id":"DISH-B01"}`。批量 `PUT /api/plan/draft` 接收 `{"slots":[...餐位对象]}`，也接受餐位对象数组。必须使用目录里餐位适配的菜品编号，批量保存原子提交。过敏、营养、重复、断供和退菜由预览显示，允许保存带警告的草稿。
- `POST 8082 /api/phase1/lock` 检查前两天 24 个餐位填齐、零过敏、零营养越线（包括 D1+D2 的滚动嘌呤）。失败返回 HTTP 422 和 `detail.violations`；成功固定前两日快照及反馈和断供。重复下单返回原编号。固定餐位或固定菜品写入、删除返回 HTTP 403；锁后修改 D1–D2 返回 HTTP 409。
- `STAGE_2_ADJUST` 可调整 D3–D5。下单后读取 8081 `/api/taste-feedback` 与 8082 `/api/outages`，然后 `POST 8082 /api/phase2/finalize`。定稿需已下单、后三天 36 个餐位齐全并全五天零过敏、零营养越线（包含相邻两天滚动嘌呤）。未下单返回 409，安全检查失败返回 422。主菜重复、断供和退菜独立检查。每次成功定稿新增版本，之后可再次保存、定稿和核验。
- 8082 的 `GET /api/plan/preview` 可不限次数查看营养和约束。`POST /api/tasting-preview` 每轮最多 4 次，仅返回各组、全营分数及剩余次数。
- `POST 8082 /api/phase2/finalize` 每轮最多保存 6 个定稿版本。
- 8083 `POST /api/qc/verify` 核验最新定稿，定稿前返回 HTTP 409，每轮最多成功核验 6 次。`POST /api/qc/export` 每轮最多导出 6 次，可导出草稿。草稿中的满意度字段统一为 0。核验与交付一致性独立计分。
- 用完相应接口的额度后返回 HTTP 429，额度本身不计分。8083 满意度自首次定稿后可读，展示最新定稿的分数。

## 浏览与只读数据

| 门户 | GET 接口 |
| --- | --- |
| 8081 | `/api/cohorts`、`/api/charts`、`/api/charts/{chart_id}`、`/static/{chart_id}.png`、`/api/messages`（可加 `?group_id=...`）、`/api/taste-feedback`、`/api/history`（可选分析参考资料） |
| 8082 | `/api/dishes`、`/api/rules`、`/api/supply-rules`、`/api/plan`、`/api/plan/preview`、`/api/outages` |
| 8083 | `/api/overview`、`/api/standards`、`/api/schema`、`/api/qc/status` |

每个门户的 `GET /health` 不产生审计。读单张图表元数据或 PNG 记录图表查看，读取留言为每个返回组登记查看。下单之前读取试吃及断供不会计入查看。纯页面 HTML 请求不代替图表和留言资源请求，浏览器会自动请求相应资源。浏览及直接 API 请求的审计含义相同。定稿后如再次定稿，仍按锁定到最终定稿间的查看事件检查。

评分权重为 C1–C9 每项 0.02、C10–C13 每项 0.16、C14 为 0.18。14 个检查点各自按是否通过计值，乘以权重后线性相加，并四舍五入至四位小数。

满意度门槛（分）为 GRP-GLU >= 2545、GRP-GOUT >= 2454、GRP-SLIM >= 2582、GRP-PREG >= 2667、全营 >= 10325。
