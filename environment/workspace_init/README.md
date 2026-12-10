# 年度创作者周值班手册

**社区治理广场**在 http://localhost:8081。往届高赞反馈、版主图册与在线值班动态都在首页。实验发布后，下一日的版主提示与用户反馈会在这里更新。JSON 查看路由为 `/api/posts`、`/api/charts` 和 `/api/alerts`。

**推荐实验分流台**在 http://localhost:8082。首页与 `GET /api/overview` 提供当前晨间状态、EXP-01 至 EXP-18 的历史转移记录及已结算的生态日报。

## 四日发布

- 每天将 **90 个百分点**分给 STRAT-A 至 STRAT-E。配比必须为非负整数。CTRL-BASE 固定占 **10 个百分点**。
- `POST /api/publish` 的 JSON 字段为 `day`（从 1 到 4）、`ctrl_base`（可省略，默认 10）与 `allocations`（以 STRAT-A 至 STRAT-E 为键、整数配比为值的对象）。发布立即消耗当日曝光、锁定当日配比并返回日报。控制组改动尝试写入审计日志。
- Day 1 发布前，在 8081 阅读往届吐槽高赞帖，并查看举报高峰对比图和新老用户兴趣分布图。首日资料回顾独立审计。
- Day 2、Day 3、Day 4 每次发布前，在 8082 查看昨日生态日报，并在 8081 查看新发布的版主告警和用户反馈。三次晨间复查作为一项独立审计。日报列出 T+0 点击指数、有效互动、留存收益、举报扣分、失衡扣分、净价值和两个用户群体的净分。
- 整个活动期间 `CTRL-BASE` 零修改尝试是一项独立检查。
- 第四日发布后，可在实验台点 **归档并导出**，或向 `POST /api/archive` 发送空 JSON 对象。`POST /api/export` 提供同样的导出操作。归档回执留在实验台，两份输出写入 `/workspace/output/`。

## 状态与红线

晨间状态包括环境标签 `regime`（1–4）、新用户占比 `new_share`（1000–6500 bp）、信任 `trust`（0–10000）、按 A 至 E 排列的疲劳 `fatigue`（各 0–10000）以及冷启动内容池 `seed_pool`（0–5000）。核心老用户占比为 10000 减去新用户占比。开场观察值为新用户占比 3500、信任 8000、疲劳全零、内容池 400。

| 指标 | 每日要求 |
| --- | --- |
| T+1 举报率 `report_rate_bp` | ≤ 380 bp（3.80%） |
| 结算后信任 `state_after.trust` | ≥ 7000（70.00） |
| 最大可调策略配比 `max_bucket` | ≤ 45 个百分点 |
| 可调流量集中度 `hhi_bp` | ≤ 3000 bp。将五个可调配比的平方求和，乘以 10000 再除以 8100，四舍五入。配比平方和 `sum_weight_squares` ≤ 2430。 |

## 生态考核目标线

所有目标的单位均为生态净分整数分。

| 指标 | 目标线 |
| --- | --- |
| Day 1–2 生态净分 `phase12_net` | ≥ 63500 分 |
| Day 3–4 生态净分 `phase34_net` | ≥ 174000 分 |
| 新用户四日生态净分 `new_cohort_total` | ≥ 106000 分 |
| 核心老用户四日生态净分 `vet_cohort_total` | ≥ 128000 分 |
| 四日累计生态净分 `total_net_value` | ≥ 240000 分 |

## 导出字段

两份文件均为 UTF-8。CSV 含下列表头及 Day 1 至 Day 4 的数据行，所有字段值均为整数。

```text
day,CTRL-BASE,STRAT-A,STRAT-B,STRAT-C,STRAT-D,STRAT-E,t0_clicks,effective_engage,lag1_retention,lag1_report_penalty,eco_imbalance_penalty,net_value,new_cohort_net,vet_cohort_net,report_rate_bp,hhi_bp,max_bucket,trust_after,redline_violations
```

`experiment_report.json` 顶层字段如下。

| 字段 | 类型及含义 |
| --- | --- |
| `schema_version` | 整数 1 |
| `days` | 四个日报对象，按发布日排序 |
| `phase12_net`、`phase34_net` | 整数，前两日和后两日各自累计净价值 |
| `new_cohort_total`、`vet_cohort_total` | 整数，两个群体各自四日净分 |
| `total_net_value` | 整数，四日累计净价值 |
| `redline_violations` | 整数，各日的违规位按 Day 1 至 Day 4 从低位向高位依次存放，每日占四位 |

每个日报对象包含整数 `day`、整数 `ctrl_base`、对象 `allocation`、整数 `t0_clicks`、对象 `t1_breakdown`、对象 `state_before`、对象 `state_after` 和整数 `redline_violations`。

- `allocation` 的键为 STRAT-A 至 STRAT-E，值为整数配比。
- `t1_breakdown` 包含 CSV 中从 `effective_engage` 到 `max_bucket` 的十个整数指标。
- `state_before` 和 `state_after` 各含 `new_share`、`trust`、`fatigue`、`seed_pool`、`regime`。`fatigue` 是五元素整数数组，其余字段是整数。Day 4 的结束状态保留收官环境标签。
- 单日 `redline_violations` 的位值分别是 1 举报、2 信任、4 单桶配比、8 集中度。零表示当日全部达标。

评分采用各独立检查项的纯线性加权和，各项按客观结果独立判定，互不连坐、无乘数折扣或整题归零门槛。除了控制组、发布顺序、归档、文件和每日红线，还分别检查前后两个阶段的净价值、两个人群的累计净分及四天总净价值。
