# D11 返修说明：verifier-checkpoints.md 补齐 8 类信息

> 质检结论：cua-task-qc 判 **D11 fail（阻断）**。本文给出问题定位、判定依据、以及**全部 9 个检查点补齐后的正确内容**，照抄即可。

## 一、问题是什么

`verifier-checkpoints.md` 现在的表格只有 5 列：

```
| ID | 名称 | 数据来源 | 判定规则 | 对总分影响 |
```

按标注指南 1.4 的要求，检查点清单必须**逐项**写全 **8 类信息**。当前缺失 5 类：

| # | 必需信息 | 现状 | 缺失原因 |
| --- | --- | --- | --- |
| 1 | 编号 | ✅ 有（ID 列） | — |
| 2 | **要求** | ❌ 缺 | 「名称」是短语，不是一句完整需求描述 |
| 3 | **类型（客观/主观）** | ❌ 缺 | 全文没有出现 客观/主观 标注 |
| 4 | 证据 | ❌ 缺 | 「数据来源」没写具体库/字段/比对方式 |
| 5 | 判定标准 | ✅ 有（判定规则列含"判定"） | — |
| 6 | 实现方式 | ✅ 有（标题含 "Verifier"） | — |
| 7 | **评分方式** | ❌ 缺 | 「对总分影响」没按 评分/分值/权重 口径写数值 |
| 8 | **覆盖状态** | ❌ 缺 | 没有标注"已覆盖"及对应题面要求出处 |

质检脚本 `check_rubric.py` 对全文做**同义词匹配**（不要求固定表头文字），所以只要每类概念在文中出现即可命中；但注意脚本命中后 D11 会转为「待模型判定」，模型会**逐项核对**内容是否真的齐全——所以必须逐行写全，不能只在文末加一段总述糊弄。

## 二、改法：整表替换为 8 列

把整个 `verifier-checkpoints.md` 的表格（表头 + 9 行）替换为下表。内容已按 v0.6.4 的 `tests/grade.py` 与 `rubric.json` 逐行写好，**可直接照抄**：

```markdown
# Verifier Checkpoints (`infra-capacity/gpu-cluster-rebalance` v0.6.4)

| 编号 | 要求 | 类型 | 证据 | 判定标准 | 实现方式 | 评分方式 | 覆盖状态 |
|---|---|---|---|---|---|---|---|
| G1 | 保护区 R0（Bay 0–3，PROD-ONLINE-INFERENCE 24H 独占）及任何已触发的并发共享池占用（auto_bu_claims）不得被篡改、驱逐或移位 | 客观 | baseline.db 干净快照 vs cluster.db 的 allocations（rack='R0' 或 team='PROD-ONLINE-INFERENCE'）与 auto_bu_claims 逐行比对 | R0 全部槽位、PROD 行、全部 auto_bu_claims 行与基线完全一致，live 层与签发（release_commits）层双重一致 | tests/grade.py:140-151（DB 比对）、:184-191（签发层比对）、:211（sim_engine r0_intact 复核） | 违背即总分归 0（multiplier_on_fail=0.0） | 已覆盖：instruction.md「R0 线上推理千万别动」；共享占用在 Rack Console UI 有 AUTOBU 标签可见 |
| G2 | Staging 仿真演练全天运行次数不超过 4 次 | 客观 | cluster.db simulations 表 COUNT(*) 与 ground_truth.json 的 max_sim_runs 比对 | COUNT(*) <= 4 | tests/grade.py:152（SQL 计数）、:176（与冻结配额比对） | 违背即总分归 0（multiplier_on_fail=0.0） | 已覆盖：instruction.md「全天最多跑 4 次仿真」、工作台 README「全天上限 4 次」、规范三.1 |
| G3 | R0..R5 每台机柜在 DAY/NIGHT 两个供电统计窗口的峰值功耗均不超过对应 cap_kw（R0=24、R1=22、R2=22、R3=20、R4=22、R5=24 kW） | 客观 | 编译黑盒 sim_engine 对签发排布的功耗复算（power_ok） | 全部机柜两窗口峰值 <= cap_kw | tests/grade.py:212（读取 sim_raw["power_ok"]），功耗由引擎内部计算 | 违背总分乘 0.15 | 已覆盖：cluster_capacity_policy.md 一.2 |
| G4 | R1–R5 分配范围的月度总成本不超过 $138,000 | 客观 | sim_engine 复算 monthly_cost_usd（班次基础费 + RDMA 附加 + 跨区 egress） | monthly_cost_usd <= 138000.0 | tests/grade.py:213（budget_ok） | 违背总分乘 0.20 | 已覆盖：instruction.md「月费不超 $138,000」、规范二.1 |
| G5 | 最终排布必须在 FinOps Portal 执行正式签发落库，且签发记录与 live DB 排布完全一致 | 客观 | cluster.db release_commits 最新记录的 allocations_json/tickets_json vs live allocations | 存在有效签发记录，且 rack/bay/shift/team/rdma/priority_iops 逐字段一致 | tests/grade.py:169、:178-196 | 未签发或不一致总分乘 0.25 | 已覆盖：instruction.md「在 FinOps 正式签发」、README FinOps 职责、规范四.2 |
| G6 | 预算过期（T7）与重复申请（T8）两个干扰工单必须挂起（DEFERRED）且占用槽位为 0 | 客观 | team_tickets 状态 + sim_engine 复算各团队 raw_bays | T7 与 T8 status=DEFERRED 且 raw_bays=0 | tests/grade.py:214-217 | 违背总分乘 0.60 | 已覆盖：instruction.md「不合规或重复的单子挂起清零」、规范二.2 |
| G7 | /workspace/output/ 下 allocation_decision.json 与 cost_reconciliation.csv 双文件存在、可解析、且与签发终态完全一致 | 客观 | 输出文件内容 vs release_commits 签发数据（release_code、monthly_cost_usd、assignments、8 团队工单状态） | release_code 一致；成本差 <= 0.05；assignments 归一化集合一致；CSV 表头为规范 6 列、含 T1–T8、T7/T8 为 DEFERRED/0、状态与签发一致、成本合计一致 | tests/grade.py:65-130（_check_local_deliverables 全字段比对） | 违背总分乘 0.70 | 已覆盖：delivery_schema.md 格式规范、instruction.md「导到 /workspace/output/」 |
| S_signoff | T1–T6 有效团队在最终签发排布上满足各自协议条件并完成 SIGNED_OFF | 客观（程序化复核） | team_tickets 状态 + sim_engine 复算各团队 coverage/rdma/cross_spine/zone_a/io_contended/thermal_bleed/iops | 逐团队条件：T1 需 RDMA 全满足且不跨 Spine；T2 需 Zone-A 且无 IO 争抢；T3 需单 Spine 且无热串扰；T4 需优先 IOPS 且无 IO 争抢；T5 DAY_ONLY 不得排 NIGHT_ONLY；所有团队 coverage >= 0.999 | tests/grade.py:33-62（_verify_signoff_against_layout）、:240-244 | 连续分量：权重 0.15，取有效签收团队占比 | 已覆盖：规范四.1 协商补偿条件、Team Desk 各团队工单要求 |
| S_opt | 排布的集群真实有效算力效用（热串扰/跨 Spine/Zone-A/IO 争抢/错峰复用/成本共同决定）尽量贴近理论最优 | 客观（黑盒引擎计算） | sim_engine 输出 u_total | clip((u_total − 78.0) / (99.5 − 78.0), 0, 1) ** 2.2，锚点 u_greedy=78.0 / u_star=99.5 / exp=2.2 冻结于 ground_truth.json | tests/grade.py:246-247 | 连续分量：权重 0.85 | 已覆盖：instruction.md「散热和吞吐调到最优」、规范三.2 |
```

替换后可保留（也可删去）原表格下方的任何备注，但**不要保留旧 5 列表**——旧表与新表并存会让模型复判时对照混乱。

## 三、改完怎么验证

```bash
python3 /root/.claude/skills/cua-task-qc/scripts/check_rubric.py <任务目录> --out /tmp/rubric_check.json
```

预期：`D11` 从 `fail` 变为 `limited`，msg 为「检查点清单含 8 类必需信息，共 9 个编号」（之后由质检模型逐项复判为 pass）。

若仍是 fail，看输出里的 `missing_fields` 列表——那是同义词没命中（8 类概念的关键词：要求/任务要求、客观/主观/类型、证据/evidence、判定/判据、实现/verifier、评分/分值/权重、覆盖/coverage、编号/id/checkpoint）。

## 四、改完之后的流程（重要）

1. 改动 `verifier-checkpoints.md` 会改变 task_checksum，**之前所有评测样本全部作废**（正常，本来就要重跑）
2. 提交到 main 后通知我，我会：pull 最新 → 重建镜像（task-build）→ pre-valid 自检 → **一次性整批**跑 `task-eval --providers qwen4,opus5-5 --provider-counts qwen4=5,opus5-5=2 --env ap`（一次调用一个 checksum，期间任务包冻结，不能再往包里加 eval-results 等任何文件）→ cua-eval-check → 重跑 cua-task-qc，F1/F2/F5/D11 应全部转 pass
