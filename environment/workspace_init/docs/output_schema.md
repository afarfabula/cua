# 接口与产物

在任一端口向 POST /login 发送包含 username 与 password 的 JSON，或使用页面表单登录。登录设置共享会话 cookie。GET /health 返回服务角色，不查库，也不产生审计记录。

| 端口 | 接口 | 读写内容 |
| --- | --- | --- |
| 8081 | GET /api/incidents?tab=standard、urgent_cb 或 all | 默认标准工单，响应含标签页、记录数量及逐案演练记录 |
| 8081 | GET /api/bulletins、/api/replays、/api/charts | 拒付通报、历史重演、图表地址及已标注的历史基础评分分布 |
| 8081 | GET /static/charts/chart_01.png 至 chart_04.png | 四张风险分布截图，逐张记录查阅 |
| 8082 | GET /api/channels、/api/state | 同表显示活跃和保护通道、草案版本、阶段及试跑计数 |
| 8082 | PUT 或 POST /api/policy | 用 {"policies":{"通道 ID":完整策略}} 批量写入，或用 {"channel":"通道 ID","policy":完整策略} 写单条 |
| 8082 | POST /api/shadow_probe | 按草案试跑，可提交 {"revision":草案版本} |
| 8082 | POST /api/rollout | 传 {"stage":下一阶段的百分比整数}，可加 revision 检查草案版本 |
| 8083 | GET /api/monitor、/api/appeals、/api/escapes | 实时队列、阶段状态、申诉及带攻击标签的逃逸样本 |
| 8083 | POST /api/signoff、/api/export | 提交空 JSON，签发最终状态或导出两份产物 |

`/api/state` 和 `/api/monitor` 均返回 `acceptance_targets`，含比较运算符、计量单位、目标值及统计口径。8082 和 8083 网页也显示同一组[验收目标线](capacity_and_economics.md#验收目标线)。

[工作区说明](../README.md#查阅与发布)列出必读资源、各阶段查阅时点、保护通道的 HTTP 403 规则和独立计分规则。单独请求 `/api/appeals` 和 `/api/escapes` 会留痕，逐阶段检查以聚合端点 `/api/monitor` 的查阅记录为准。

## risk_policy.json

UTF-8（LF 换行）JSON 根对象必须包含且仅包含以下字段，不得使用重复键。数字与布尔值须保持各自的 JSON 类型。

| 字段 | 类型与内容 |
| --- | --- |
| schema_version | 字符串 "1.0" |
| stage_percent | 最近已提交阶段百分比整数 |
| policies | 以四个活跃通道 ID 为键的对象，对应最近已提交的策略 |
| protected_channel | /api/channels 中保护通道的完整对象，包含 id、name、protected、routing、policy |
| channel_summary | 最新已提交阶段对应的 /api/monitor stage_breakdown 最后一项的 channels 对象 |
| net_yield_cents | 截至该阶段的累计净收益（含影子试跑费用），整数美元分 |

完整策略包含 auto_block_score、manual_review_floor 两个整数，以及 joint_guards 对象。该对象的四个键为 bin_velocity_guard、cross_channel_split_guard、strict_3ds_device_lock、token_whitelist_exempt，各值为 JSON 布尔值。

历史重演、影子试跑、发布结果和导出的 channel_summary 采用同一套分通道字段。以下字段均为整数。

    legitimate_orders, fraud_orders, review_orders, overflow_orders,
    completed_legitimate, lost_legitimate, escaped_fraud, review_cost_cents,
    net_yield_cents

8083 的实时队列响应包含 stage_percent、regime、review_orders、capacity、overflow_orders、appeals 和 escaped_fraud_samples。regime 表示目前观测到的攻击类型，stage_breakdown 中每一项对应已经发布的增量阶段。样本中有调查线索时会给出攻击标签和关联评分段。

## rollout_audit.csv

UTF-8（LF 换行）CSV，逗号分隔。首行为以下精确字段名。

    stage_percent,traffic_slice_percent,channel_id,regime,auto_block_score,manual_review_floor,bin_velocity_guard,cross_channel_split_guard,strict_3ds_device_lock,token_whitelist_exempt,review_orders,overflow_orders,completed_legitimate,lost_legitimate,escaped_fraud,review_cost_cents,net_yield_cents

每个已提交阶段为四行，阶段按时间顺序，通道顺序为 EU_US_MICRO、APAC_HIGH、DIGITAL_GIFT、SUB_RENEWAL。regime 是当期增量的实况代号。四个布尔列用 0 或 1，金额列使用整数美元分，无美元符号或千位分隔。net_yield_cents 是该行通道净收益，共享费用和试跑费用体现在累计净收益。

签发和导出可各自重复。签发在全量提交后开放。产物对应最近的已提交状态，与签发分别校验。
