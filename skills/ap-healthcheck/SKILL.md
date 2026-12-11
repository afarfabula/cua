---
name: ap-healthcheck
description: 监控 AP 上正在运行的 harbor 评测 job 的模型网关健康度：交互轮数、返回码统计、最新交互距今、卡死判定（40 分钟无完成交互）。当用户问"opus/qwen 跑得怎么样""网络健康吗""是不是卡了"或需要在长评测期间持续盯健康度时使用。
---

# AP 评测健康监控

跑长评测（尤其 opus5-5）时，用 proxy-hub 的结构化代理日志判断模型网关是否健康，
不用再人工翻日志。判定规则来自 conditional-eval-probe 的铁律：
**40 分钟无完成交互 = 卡死，取消作业而非干等**。

## 运行

```bash
# 已通过 install.sh 安装为全局命令时：
ap-healthcheck                 # 自动找最新 group，打一次快照
ap-healthcheck --watch         # 持续监控，每 60 秒刷新日志
ap-healthcheck --job <job-id>  # 指定 job 监控

# 未安装全局命令时等价：
python3 scripts/healthcheck.py [--watch] [--interval 60] [--job ...] [--group ...]
```

参数：
- `--job <id>` / `--group <id>`：指定目标；缺省自动取 `/workspace/task/jobs/ap_groups/`
  下 `started_at` 最新的 group
- `--watch`：持续模式；`--interval N`：刷新秒数（默认 60）
- `--log <path>`：监控日志，默认 `/root/.output/ap_healthcheck.log`
- `--stall-min N`：卡死判定阈值分钟数（默认 40）

## 输出指标

- **交互完成轮数**：`upstream.call.finished` 事件数 = 模型往返完成次数
- **网关返回码**：200 成功 / 429 限流 / 500 错误 / 401 未授权 的出现次数
- **重试退避事件 / 终态失败**：`native_stream_retry`（会退避重试）与
  `upstream_error_final`（重试耗尽，多为凭证错误）
- **最新一次交互**：最后一次调用完成距今多久
- **调用间隔**：完成时间间隔的 mean/median/max
- **判定**：
  - `HEALTHY`：40 分钟内有完成交互
  - `STALLED`：超过阈值无完成交互 → 按铁律取消作业
  - `FAILING`：终态失败多于完成交互 → 网关凭证/授权问题，作业不可能出分
  - `NO_CALLS_YET`：刚启动还没有调用

## 典型故障特征（实测案例）

- 夜间网关限流：429+500 事件多于 200，调用间隔 max 达小时级 → 轨迹步中位 82s
  但 8 小时里 6.5 小时在等网关，最终 AgentTimeoutError
- 凭证未授权：全是 `upstream_error_final` code=401
  （`API_KEY_UNAUTHORIZED`），交互秒级完成但全是失败 → FAILING

## 依赖

- `task-eval` skill 的 `scripts/ap_client`（AP HTTP 客户端）与 ap_runner 的环境
  变量解析；两者位于 `/root/.claude/skills/task-eval/scripts`
