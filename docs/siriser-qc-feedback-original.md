# SiriSer 返修意见原文

仅收录返修意见正文，不含平台题目 ID、账号信息或返修沟通记录。GPU 调度、赛事广告、跨境风控来自 SiriSer 返修页面；酒店动态定价来自提交者转贴。仅调整换行以便阅读。按题归类和提交前检查清单见 [质检返修复盘](siriser-qc-rework.md)。

## #0 GPU 机柜调度

> 不通过的质检项如下：
>
> 1、CUA-D1 测试是否覆盖充分 —— task/environment/workspace_init/docs/delivery_schema.md 第 6—18 行要求 allocation_decision.json 包含 effective_cluster_utility、simulations_used、deferred_teams、signed_off_teams 等字段，但 tests/grade.py 第 235—252 行只核对 release_code、monthly_cost_usd 和 assignments；这些必填字段缺失或错误仍可通过本地交付检查
>
> 待复核的质检项如下：
>
> 2、CUA-D2 测试是否过严 —— tests/grade.py 第 42 行还要求 concurrency-triggered shared-pool allocations 与 auto_bu_claims 一致并计入 C1，但题面和 `/workspace/` 可见文档只明文要求保护 R0，未说明 shared-pool 或 auto_bu_claims 也是扣分条件

## #5 酒店动态定价

> 老师您好，当前有如下问题：
>
> 1、题面写明的两个操作步骤在验证里没有检查，会漏判。题面（instruction.md 第 1 行）明确要求执行者“并查看需求弹性与退订分布热力图”，以及“对照历史假期调价复盘”。但验证侧的 11 个检查点（verifier-checkpoints.md 第 9 至 19 行）和全部判定代码（tests/grade.py 第 107 至 188 行）只核对释放逾期团单、三轮价格发布、企业锁房保护、结算导出、CSV/JSON 交付和收益数值，没有任何一项判断执行者是否看过热力图或复盘过历史调价；环境数据库本身也只记录释放、发布、结算这类写操作，浏览动作没有落库，验证侧无从核对。也就是说，执行者把这两步全部跳过也能拿满分，这两项题面要求在评分中可能形同虚设。
>
> 2、占总分 85% 的收益达标线没有向执行者表达。题面只写了“尽量做高假期净房费收益”，没有给出任何数字达标线；执行者可见的全部资料（/workspace 下的 README、market-model.md、portal-schema.md、demand-model.json，以及 8081、8082、8083 三个门户页面）里也都没有分数线。但 tests/grade.py 第 21 至 25 行写死了五个阈值——大床房 14,775,000 分、行政套房 24,400,000 分、亲子房 18,450,000 分、总净房费良好线 57,810,000 分、优秀线 57,910,000 分——作为第 07 至 11 号检查点的扣分边界，合计权重 0.85。这些数字只存在于评分侧文件里，执行者做题时无从知晓，属于未向执行者表达的评分条件。

## #7 跨境风控灰度

> 不通过的质检项如下：
>
> 1、CUA-D1 测试是否覆盖充分 —— 题面要求“先到安全事件工单库（8081）过一遍过去七起盗刷案的调查工单、发卡行拒付通报和异常交易风险分布截图”，并要求每级切流后到 8083 查看队列、申诉和逃逸样本再补防；但 tests/grade.py 只核对最终数据库状态、签发、产物、队列经济指标和收益，不核对是否读取七起工单、通报、截图，也不核对每级发布后是否查看 8083 的监控材料，因此完全跳过这些题面明文要求也不会被发现
>
> 待复核的质检项如下：
>
> 2、CUA-D2 测试是否过严 —— 模型可见资料只要求把净收益“尽量拉高”、避免全量队列溢出并控制成本，没有公布具体达标线；但 tests/grade.py 实际要求队列成本不超过 480000 分、复核量不少于 800 单，四条通道收益分别不少于 2230000、46960000、10800000、9270000 分，总收益不少于 69350000 分。这些精确门槛只在私有 calibration_anchors.json 中，提交者无法从题面或 /workspace/ 可见文档得知

## #2 赛事广告排播

> 不通过的质检项如下：
>
> 1、CUA-B3 题面无歧义且不限手段 —— 口径歧义：task/instruction.md 第 1 行只写“同品类竞品别挨着”，通常指相邻片位；但 task/environment/engine/ad_engine.c 第 53 至 55 行还把同一片位跨频道的同品类组合计为 collisions，tests/grade.py 第 232 至 234 行要求 collisions 必须为 0。执行者即使完全避免相邻竞品，仍可能因题面未说明的跨频道同时段规则丢分。手段方面题面未明文排除任何合法等价渠道，不构成手段限制
>
> 2、CUA-D1 测试是否覆盖充分 —— 题面需求与检查点、代码并非三方完整对齐。task/instruction.md 第 1 行只要求“同品类竞品别挨着、别超频控”，但 task/environment/engine/ad_engine.c 第 48 至 60 行把相邻赛节同频道重复品牌计为 fatigue，并把同一片位跨频道同品类计为 collisions；tests/grade.py 第 232 至 239 行据此要求两项都为 0。另有 C1 在 tests/grade.py 第 155 至 163 行检查数据库 schema、triggers 和历史表与私有 baseline 完全一致，这些精确要求没有在题面或 /workspace/ 可见资料中表达
>
> 待复核的质检项如下：
>
> 3、CUA-D2 测试是否过严 —— tests/grade.py 第 158 至 160 行会因数据库 schema、triggers、historical_broadcasts 或 creatives 与私有 baseline 不完全一致而扣 C1 的 0.03 分；公开题面只要求固定公益片位别动、异常素材作废，/workspace/ 资料只说明素材状态和历史可查询，没有要求这些私有基线逐项完全相等。tests/grade.py 第 232 至 239 行采用的跨频道同时段碰撞和相邻赛节同频道重复疲劳规则也未在公开文字中完整说明
