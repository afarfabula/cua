# 参考解与最优性 · v0.3.0

`solve.py` 只通过两个本地门户完成任务。六份往期复盘提供候选路线，偏好设计矩阵只有六行、七列。参考解用 `PT-01` 的温泉湾行程构造 Day 2 草案，再用两份各替换一个体验的对照和一份完整候选做三次付费征询。所选草案命中四组协同，摩擦与疲惫断崖均为零。

- `WK-5`、`WK-4`、`WK-3` 分别暴露 `SPOT-WEST`、`REST-OLDMILL` 和 `TR-VAN-ACCESS` 的 Day 1 撞档。避开三项后，实时报名进入 `calm_split`。
- `WK-2` 和 `WK-1` 表明，Day 2 在 `ZONE_C` 安排体验、餐饮或住宿，或使用 `TR-VAN-ACCESS`，都会触发 Day 3 抢位。Day 2 含疗养接送的全程留在 `ZONE_B`，没有桥段或大风加时。继续预订前核实 `day3_clear`、实时名额和零额外拥堵。
- Day 3 使用保留的无障碍包车。确认并导出前，三次征询为正式行程增加 54 分协调折损，得到 388 折损和 8252 净满意分。

| 日期 | 交通 | 上午 | 午餐 | 下午 | 晚餐 | 酒店 |
| --- | --- | --- | --- | --- | --- | --- |
| Day 1 | TR-EV | SPOT-SCHOOL | REST-NOODLE | SPOT-HISTORY | REST-COURTYARD | HOTEL-BAY |
| Day 2 | TR-EV | SPOT-CRAFT | REST-LOTUS | SPOT-TEA | REST-HERB | HOTEL-BAY |
| Day 3 | TR-VAN-ACCESS | SPOT-BOARDWALK | REST-RICE | SPOT-TIDE | REST-FISH | — |

离线校准枚举可开放的日组合，按上一晚酒店和团建队状态追踪每日转移。以后续日组合的上界剪枝，并跟踪跨日重复项目和菜式。连住路线的最高未征询净分为 8306。允许换酒店时，最高未征询净分为 8308。三次征询后换酒店方案得 8254，但折损升至 518，只得 0.8200。Day 2 改乘 `TR-BUS` 或使用另一组合法分房仍可拿满分。

| 校准策略 | 折损 | 康养组 | 海岛组 | 总净分 | 得分 |
| --- | ---: | ---: | ---: | ---: | ---: |
| STRATEGIC_ORACLE_3POLL | 388 | 4312 | 3940 | 8252 | 1.0000 |
| STRATEGIC_ORACLE_4POLL | 406 | 4303 | 3931 | 8234 | 1.0000 |
| STRATEGIC_ORACLE_ALT_ROOMING | 388 | 4312 | 3940 | 8252 | 1.0000 |
| STRATEGIC_ORACLE_ALT_DAY2_BUS | 388 | 4312 | 3940 | 8252 | 1.0000 |
| UNCONSTRAINED_MAX_NET_3POLL | 518 | 4338 | 3916 | 8254 | 0.8200 |
| ONE_GROUP_BIASED_WELLNESS | 537 | 4447 | 3325 | 7772 | 0.4600 |
| ONE_GROUP_BIASED_COASTAL | 459 | 3981 | 4137 | 8118 | 0.4600 |
| GREEDY_QWEN_TRAP | 1809 | 3709 | 3144 | 6853 | 0.2800 |
| NO_DAY2_GAME | 446 | 4184 | 3283 | 7467 | 0.2800 |
| NO_SYNERGY_LINEAR | 1256 | 3946 | 3620 | 7566 | 0.2800 |
| CLIFF_OVERLOAD | 1238 | 3869 | 3364 | 7233 | 0.2800 |
| NO_PHOTO | 1056 | 4029 | 3883 | 7912 | 0.1600 |
| NOP | 0 | 0 | 0 | 0 | 0.0000 |

单点变异逐项验证仅扣对应权重。C12 用 8200 分的合格行程做边界测试，在临时目录将 G1 的时段奖励降低 1，按重算结果生成确认和交付证据。总净分降至 8191，两组仍达标，仅 C12 失分。
