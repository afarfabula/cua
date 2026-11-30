# 质检报告：grid-dispatch/microgrid-peak-bidding v0.2.0

| 项目 | 内容 |
| --- | --- |
| 质检日期 | 2026-11-30 |
| 题目目录 | /workspace/task/harbor-task |
| 证据根目录 | /workspace/task（jobs/ 下 r5–r8 运行产物） |
| task.toml schema_version | 1.3 |
| ATIF 版本 | ATIF-v1.7（3 条轨迹全部通过校验） |
| 质检所用 Harbor 版本 | 0.1.45 |

## 结论

**FAIL（仅因 rollout 次数不足；题目本身零缺陷）**

| | 数量 |
| --- | --- |
| 阻断项总数 | 27 |
| 通过 | 25 |
| 不合格 | 3 |
| 未验证 | 0 |
| 提示 | 10 |

A（Harbor 格式）、B（query 与题面）、C（泄漏扫描）、D（verifier 正确性）四组共 22 项全部通过，L 类语义判定（B1–B4、D1、D2、D7、D9–D12、F10）均给出 pass 且附题面原句依据。唯一不合格项 F1/F2/F5 均为「有效运行次数未达规程」：Qwen 需 5 次仅 1 次，SOTA 需 2 次仅 1 次。**这不是题目质量问题，补齐 rollout 后复检即可。**

> FAIL = 已确认题目不合格，退回修改。
> INCOMPLETE = 质检未做完，不是题目的问题，需补齐条件后复检。
> PASS = 全部阻断项已验证通过。

## 不合格项

> **[F1/F5] Qwen 有效运行仅 1 次，不足 5 次**
> 位置：/workspace/task/jobs/harbor-task/r7-cc-qwen4-1/（qwen4-max，reward 0.06）
> 复现：`python3 scripts/recompute_difficulty.py /workspace/task`
> 预期：最新 checksum 内 5 次有效运行　实际：1 次（0.06）
> 影响：规程要求 Qwen 5 次有效均分 ≤ 0.40 作为难度门槛证据；单次 0.06 方向正确但样本不足

> **[F2/F5] 无任何 SOTA 模型达到 2 次有效运行**
> 位置：/workspace/task/jobs/harbor-task/r8-cc-opus5-5-1/（claude-opus-5-5，reward 0.5397）
> 复现：同上
> 预期：同一 SOTA 2 次有效均分 > 0.40　实际：opus5-5 仅 1 次（0.5397，方向正确）
> 影响：SOTA 可解性证据不足

## 未验证项

无。全部检查项均已判定，无 limited。

## 提示项（不阻断）

10 条 NOTE/WARN（proposal 建议改标题式回答、D10/D13 口径说明等），见 `qc_result.json`。

## 检查项明细

| 编号 | 名称 | 类型 | 阻断 | 状态 | 说明 |
| --- | --- | --- | --- | --- | --- |
| A1 | 必需文件齐全 | S | 是 | pass | 必需文件齐全 |
| A2 | task.toml 合法 | S | 是 | pass | task.toml 结构合法（schema_version=1.3，单步任务） |
| A3 | 评分逻辑在 Python | S | 是 | pass | 评分入口调用 Python，Python 校验文件 3 个；正文已附于证据，供模型确认其仅作启动壳 |
| A4 | 奖励输出唯一 | S | 是 | pass | 奖励输出统一为 reward.txt |
| B1 | query 源自真实业务 | L | 是 | pass | instruction.md 是业务口径的真实值班需求：「明天园区的日前购电和储能计划开盘前得敲定」「盘口出清后不可撤单，既防对手盘抬价，也要削平 15 分钟尖峰避免整月需量电费暴涨」，动机可信（日前竞价+需量控制）；无表名字段名，约束全部落在可见资料（grid_market_rules.md、delivery_schema.md），query 未泄露操作步骤或答案 |
| B2 | 题面要素齐全 | L | 是 | pass | 五要素齐全：目标范围（instruction「按四个交易时段依次报价买电…排好 20 MWh 电池充放」+「1 号洁净室保安母线别改动」）；输入与入口（workspace README「三个系统使用同一个账号 grid_ops，密码为 MicroGrid!2026」+三门户地址）；业务约束（grid_market_rules.md：四窗口价格、2.5 MW 爬坡、14.5 MW 需量、35% 绿电、2.25 倍偏差惩罚）；最终结果（delivery_schema.md：dispatch_schedule.csv 7 列 24 行 + settlement_summary.json 6 必填字段）；完成判据（「确认结算后把排程和汇总导到 /workspace/output/」，服务端持久化为结算落库与台账冲红） |
| B3 | 题面无歧义且不限手段 | L | 是 | pass | 无限定实现手段：workspace README 明确「可通过网页操作，也可使用 HTTP API。各站点的 /docs 提供接口索引」，hybrid 口径合规；题面无歧义——所有阈值（爬坡 2.5 MW、需量 14.5 MW、绿电 35%、SoC 10%–95%）与交付精度（「手工写入时请保留足够小数位，使各行与结算排程一致」）均在可见文档写明；verifier 只按最终 DB 状态与引擎复算评分，业务等价排程同分，不会误判等价解 |
| B4 | 需求真实可落地 | L | 是 | pass | proposal.md 五问均有实质回答（正文提及）：场景「华东一个工业园区的微电网…四窗口竞价买电…储能充放电」与 task.toml subscenario「工业园区微电网调度与电力交易」同一业务域；岗位「电力交易与储能调度员」与题面请求方一致；交付对象「配电值班和能源财务」与 instruction「给值班和财务」对得上；交付物（排程+汇总）与 instruction 输出路径一致；后续动作「值班按排程下发储能控制，财务按汇总做月度电费和绿证对账」与 verifier 校验的终态相关。无占位、无元描述 |
| C1 | 无硬编码凭证 | S | 是 | pass | instruction.md、environment/、solution/、tests/ 中未发现明文凭证 |
| C2 | 答案未进镜像 | S | 是 | pass | 未发现 tests/ 或 solution/ 被 COPY/ADD 打进镜像，environment/ 内也无期望值副本 |
| D1 | 客观要求全覆盖 | L | 是 | pass | 三方对齐：instruction 每条客观要求均有检查点——冲红（G4）、四时段竞价（G1/S_ops）、储能充放与约束（G2）、35% 绿电（G5）、成本/需量/偏差（S_opt/S_ops）、保安母线（G1）、确认结算（G3）、导出交付（G6）；verifier-checkpoints.md 8 列齐全，编号 G1–G6/S_ops/S_opt 与 rubric.json hard_gates/continuous 及 grade.py 实现（L39–L208 行号引用）一一对应，无漏判、无清单外检查 |
| D10 | 主观 rubric 合规 | L | 是 | pass | rubric.json 明示「subjective_items: 无主观项」；G1–G6 为程序化 DB 比对与引擎复算，S_ops 5 项二元检查、S_opt 黑盒经济计算均客观，主观占比 0 ≤ 0.5 |
| D11 | 检查点清单可追溯 | L | 是 | pass | verifier-checkpoints.md 8 类信息齐全（编号/要求/类型/证据/判定标准/实现方式/评分方式/覆盖状态，36 个锚点链接）；G1–G6 与 rubric.json hard_gates 的 id 和 multiplier_on_fail 一一对应，S_ops/S_opt 与 rubric continuous 的权重（0.15/0.85）、公式（u_econ、级联 0.90、clip、2.2 幂）逐项一致，均标注「客观」与实际实现相符 |
| D12 | 计分逻辑无暗门 | L | 是 | pass | 4 处 B 类嫌疑逐一判定：grade.py L171/L177 的 except→zero_report(『G1』/『G2』) 是已声明的硬门槛语义（rubric「multiplier_on_fail=0.0」，checkpoints「违背即总分归 0」）——DB 状态损坏等异常视同门槛不满足，量价相称；L124 deliverables_match 的 except→False 对应 G6 失败乘 0.70，同样已声明；test_calibration.py L243 属维护者校准代码，不在 agent 评分路径。无未声明截断、连坐归零或固定写分 |
| D13 | 评分点配置合规 | S | 是 | pass | 程序化断言 151 处（≥ 5），各检查点占比均不超过 30%，且无主观项 |
| D2 | 无隐藏扣分项 | L | 否 | pass | 各扣分因子均有可见出处：偏差惩罚 2.25/0.35 倍、需量 14.5 MW 加收 14,000+6,500 元/MW、绿电 35%、高倍率折损（grid_market_rules.md「高功率会降低效率并产生额外折损成本，可查调度台曲线」）；棘轮/高敌意级联 0.90、S_opt clip 与 2.2 幂、G3–G6 乘数（0.25/0.60/0.65/0.70）均在 rubric.json 与 verifier-checkpoints.md 声明，量价相称，无隐藏扣分 |
| D7 | 期望值来源可信 | L | 是 | pass | 期望值来自受保护冻结数据：C_star=153225.20016、C_naive=155790.77232 存于镜像内 /opt/services/ground_truth.json（Dockerfile chmod 0400）与 rubric.json anchors；基线比对用 baseline.db（0400 root-only）；grade.py 全部指标由 sim_engine 复算实时 DB 得出，不采信模型自述或模型写入的汇总值（settlement_summary 数值须与引擎重算一致） |
| D9 | 期望值不会过期 | L | 是 | pass | 70 个疑似字面量逐一归类：grade.py 的 168.5/70.0/65536 分别为 rubric.json「floor:-70, ceiling:98.5」推导的 S_opt 归一化界（verifier-checkpoints.md S_opt 行明示 clip((u_econ+70.0)/168.5,0,1)^2.2）与 64KB 文件大小上限；test_calibration.py 的数值（12.97/59.85/99480.0/BILL-2026-881 等）为维护者校准套件对自含模拟（seed/init_db.py 冻结数据）的期望值，非站点快照；grade.py 评分仅读本地冻结 DB 与 ground_truth.json，无网络取数。任务为全自含模拟环境，不存在时效性失效风险 |
| F1 | Qwen 难度达标 | D | 是 | fail | Qwen 有效运行仅 1 次，不足 5 次 |
| F10 | reward 归因可信 | L | 是 | pass | ①reward=加权累加：rubric 权重 0.15+0.85=1，r7=0.15×0.4+0.85×0=0.06、r8=0.15×1.0+0.85×0.4584≈0.5397、r3/r6 oracle=1.0，与各分项报告吻合；②无单测控分（D12 四处均已核实为声明过的硬门槛）；③分数属于本轨迹：抽样最高分 r8（4059_217183_instance__USCBtWn）轨迹 56 步、stop_reason=end_turn，artifacts 内 dispatch_schedule.csv 24 行 bus0=4.0、settlement_summary.json 与结算状态一致，操作支撑全部通过的门槛 |
| F2 | SOTA 可解达标 | D | 是 | fail | 没有任何 SOTA 模型同时满足 2 次有效运行与均分 > 0.4（恰好 0.4 不合格，且不得拼接两个模型的样本） |
| F3 | 运行记录可追溯 | D | 是 | pass | 2 次样本运行记录完整（最新 task_checksum d7fc4962），模型分组一致、轨迹齐备 |
| F4 | 轨迹格式合规 | D | 是 | pass | 3 条轨迹全部通过 ATIF Schema 校验（版本 ['ATIF-v1.7']） |
| F5 | 轮次完整未挑样 | D | 是 | fail | 轮次完整未挑样不满足：Qwen 最新版本有效运行仅 1 次，不足 5 次；没有任何单一 SOTA 模型在最新版本内达到 2 次有效运行（实际 {'opus': 1, 'gpt-6-astra': 0}）；不得把多个模型的样本合起来凑次数 |
| F6 | 模型版本获批 | D | 是 | pass | 各组模型均为获批版本：{'qwen': ['qwen4-max'], 'opus': ['claude-opus-5-5-cc']} |
| F7 | 轨迹正常结束 | D | 是 | pass | 2 次有效运行均非基础设施异常结束 |
| F8 | 参考解基线可信 | D | 是 | pass | Oracle 参考解 得分 1.0 与固定期望 1.0 一致 |
| F9 | 空操作基线可信 | D | 是 | pass | NOP 空操作 得分 0.0 与固定期望 0.0 一致 |

类型：S 静态检查　D 交付证据检查　L 模型语义检查

## 分组结果

### A　Harbor 格式

A1–A4 全部通过：必需文件齐全、task.toml 合法（schema 1.3）、评分逻辑在 Python（tests/ 3 个 .py）、奖励输出唯一（仅 reward.txt）。

### B　query、题面与需求

B1–B4 全部通过，判定引用见明细表。题面为真实值班业务口径，五要素齐全（入口账号在 workspace README：`grid_ops / MicroGrid!2026`，三门户 8081/8082/8083），无实现手段限制（「可通过网页操作，也可使用 HTTP API」），proposal.md 五问全覆盖且与题面对得上。

### C　题目包静态泄漏扫描

| 项目 | 结果 |
| --- | --- |
| 明文凭证（C1） | pass，未发现 AK/SK/token 类明文凭证（workspace README 中的门户账号为任务自身登录机制，非真实凭证） |
| 测试与参考解隔离（C2） | pass，tests/、solution/ 未进镜像 |

### D　verifier 审查

- 题面拆出的需求数：8 类
- 清单覆盖：verifier-checkpoints.md G1–G6 + S_ops/S_opt 共 8 个检查点　verifier 已实现：grade.py 全部实现
- 客观项 8 个，主观项 0 个

逐项对照表：

| 题面要求 | 检查点 | 类型 | verifier 实现 | 覆盖 |
| --- | --- | --- | --- | --- |
| 按四时段报价买电、出清不可撤单 | G1 / S_ops(all_4_windows_cleared) | 客观 | grade.py 清算审计复算 + exchange_sessions | 已覆盖 |
| 20 MWh 电池充放、SoC/功率/爬坡约束 | G2 | 客观 | sim_engine evaluate_day 复算 soc/power/ramp/end_soc | 已覆盖 |
| 确认结算后导出交付 | G3 / G6 | 客观 | settlement_commits 快照比对 + 交付文件解析 | 已覆盖 |
| 冲红退租电表与重复证书 | G4 / S_ops(clean_ledger_ok) | 客观 | ledger_entries 与 baseline.db 逐条比对 | 已覆盖 |
| 35% 绿电占比 | G5 | 客观 | 引擎复算 green_ratio_pct | 已覆盖 |
| 保安母线不得改动 | G1 | 客观 | BUS-0 96 刻 4.0 MW 三方比对 | 已覆盖 |
| 压低总电费/需量/偏差考核 | S_opt / S_ops(no_imbalance_shortfall, demand_cap_ok) | 客观 | 冻结锚点 u_econ + 需量/偏差指标 | 已覆盖 |
| 零对手盘涨价 | S_ops(zero_rival_aggression) | 客观 | market_state aggression 计数 | 已覆盖 |

**D9 时效稳定性**

| 项目 | 结果 |
| --- | --- |
| 可疑硬编码字面量 | 70 个（多为 test_calibration.py 校准期望值） |
| 评分时实时取数 | 无（grade.py 仅读本地冻结 DB 与 ground_truth.json） |
| 来源判定 | 全部可溯源：168.5/70.0 为 rubric 声明的 S_opt 归一化界；校准值为自含模拟期望；任务无外部站点依赖 |

### F　难度与交付证据

| 模型 | 配置 | 有效次数 | 均分 | 门槛 | 结论 |
| --- | --- | --- | --- | --- | --- |
| Qwen 4 | qwen4-max（xhigh 证据齐） | 1 / 5 | 0.06 | ≤ 0.40 | 不足 5 次（fail） |
| claude-opus-5-5 | claude-opus-5-5-cc | 1 / 2 | 0.5397 | > 0.40 | 不足 2 次（fail） |

**轮次与模型一致性**

| 项目 | 结果 |
| --- | --- |
| 轮次齐全可复核（F5） | fail（次数不足；产物本身齐全可复核） |
| 模型为获批版本（F6） | pass（qwen4-max、claude-opus-5-5-cc） |
| 轨迹完整性与归因（F7） | pass（2 次有效运行均正常结束，stop_reason=end_turn） |

**主观 rubric 与检查点清单（D10-D11）**

| 项目 | 结果 |
| --- | --- |
| 主观占总奖励（D10，阈值 ≤ 0.5） | 0（无主观项） |
| 程序化断言数量（D13，≥ 5） | 151 |
| 单点占比上限（D13，≤ 30%） | 合规 |
| rubric 内容 | 无主观项，明确标注 |
| 检查点清单 8 类信息与编号一致性（D11） | pass（G1–G6/S_ops/S_opt 与 rubric、grade.py 一一对应） |

**Oracle / NOP 基线复核**

| 项目 | 分数 | 固定期望 | 证据形式 | 结论 |
| --- | --- | --- | --- | --- |
| 参考解基线（F8） | 1.0 | 1.0 | r6-oracle job reward.txt | pass |
| 空操作基线（F9） | 0.0 | 0.0 | r6-nop job reward.txt | pass |

基线期望分固定（方案 A）：Oracle 1.0、NOP 0.0，偏离即 fail。F8、F9 只看分数，不检查 ATIF 轨迹。

**reward 归因（F10）**

| 项目 | 结果 |
| --- | --- |
| 分数由单测加权解释 | 是（0.15×S_ops + 0.85×S_opt，权重和 1；r7=0.06、r8≈0.5397 与分项吻合） |
| 无单测控制分数 | 是（4 处异常分支均为已声明硬门槛语义） |
| 分数属于本条轨迹（抽样：r3-oracle、r4-qwen4、r8-opus5-5） | 是（r8 轨迹 56 步，交付文件与结算一致） |

次数要求：Qwen 5 次，SOTA 2 次。边界按原始精度判断：Qwen 恰好 0.40 合格，SOTA 恰好 0.40 不合格。

## 增强项观察（不参与判定）

- 终态复评分：r6/r8 report.json 分项与 reward 一致（本次复核已含）
- 低分归因：qwen4 r7 为模型经济优化失败（u_econ=-1247.7，S_opt=0），操作门槛 G1–G6 全过，非题面歧义或环境故障
- 轨迹真实性抽检：r8 轨迹 56 步真实工具调用，交付物齐全

## 抽检管线：反例注入（M 组）

> 仅抽样题目填写。未执行抽检的题目此节标注「未抽检」。

结论：**未抽检**　镜像来源：—　原包未改动：是（全量管线纯静态）

## 证据位置

```text
/workspace/task/qc_reports/harbor-task/
├── qc_result.json   全量管线机读结果（28 项）
├── qc_report.md     本报告
└── evidence/
    ├── format.json        A1-A4
    ├── leakage.json       C1-C2
    ├── baseline.json      F8-F9
    ├── attribution.json   F10 材料
    ├── hardcode.json      D9
    ├── difficulty.json    F1-F3/F5-F7
    ├── atif.json          F4
    ├── proposal.json      B4
    ├── rubric.json        D10-D13
    └── score_control.json D12
```

## 给提交方的修改建议

> **[F1/F2/F5] 补齐 rollout 次数**
> 位置：标注平台 rollout（非题目文件）
> 改法：补跑 qwen4 ×4（共 5 次有效）与 claude-opus-5-5 ×1（共 2 次有效），按 cua-eval-check 规程执行；题目文件本身无需任何改动
> 复验：补跑后执行 `python3 scripts/recompute_difficulty.py /workspace/task`，预期 F1 显示「Qwen 均分 ≤ 0.40，5 次有效」、F2 显示「opus 2 次均分 > 0.40」，重跑 `run_qc.py` 后整体结论转 PASS
