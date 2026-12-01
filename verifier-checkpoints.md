# D11 客观验证检查点 v0.3.0

| 编号 | 要求 | 类型 | 证据 | 判定标准 | 实现方式 | 评分方式 | 覆盖状态 |
|---|---|---|---|---|---|---|---|
| G1 | PSA、历史与审计完整 | 客观 | 数据库与基线 | PSA 保持原位，历史和合同数据匹配基线，事件可重放 | [tests/grade.py#L65-L86](tests/grade.py#L65-L86) | 不通过为零 | 已覆盖：PSA、历史、事件重放、基线 |
| G2 | 四节全部锁定且直销合规 | 客观 | 排播来源与锁定记录 | 四节锁定、每格有效、品牌直销次数在合同上限内 | [tests/grade.py#L79-L87](tests/grade.py#L79-L87) | 不通过为零 | 已覆盖：超上限、未锁及初始状态 |
| G3 | 结算一致 | 客观 | 快照与引擎 | 当前状态和指标与确认记录相同 | [tests/grade.py#L88-L92](tests/grade.py#L88-L92) | 不通过乘 0.25 | 已覆盖：结算一致性 |
| G4 | 清理问题素材 | 客观 | 素材状态及排期 | 两项素材已作废且未排播 | [tests/grade.py#L89-L89](tests/grade.py#L89-L89) | 不通过乘 0.60 | 已覆盖：问题素材 |
| G5 | 大客户有效曝光 | 客观 | 合同目标与引擎曝光 | 三项大客户合约均达到有效曝光目标 | [tests/grade.py#L90-L90](tests/grade.py#L90-L90) | 不通过乘 0.65 | 已覆盖：曝光不足 |
| G6 | 导出一致 | 客观 | CSV 和 JSON | 文件与快照及引擎结果一致 | [tests/grade.py#L93-L99](tests/grade.py#L93-L99) | 不通过乘 0.70 | 已覆盖：交付物 |
| S_ops | 操作得分 | 客观 | 锁定状态、引擎指标及 G4/G5 | `quarters_locked`、`zero_collisions`、`zero_fatigue`、`clean_creatives`、`vip_exposure` | [tests/grade.py#L109-L116](tests/grade.py#L109-L116) | 通过项数除以 5 | 已覆盖：操作项与违规指标 |
| S_opt | 收益得分 | 客观 | 引擎净收益、碰撞数和疲劳数 | `u = 100 × (net − V_NAIVE) / (V_STAR − V_NAIVE)`。有碰撞或至少两次疲劳时 `u × 0.70`，零碰撞且一次疲劳时 `u × 0.85`，零碰撞且零疲劳时 `u × 1.0` | [tests/grade.py#L51-L53](tests/grade.py#L51-L53)、[tests/grade.py#L117-L122](tests/grade.py#L117-L122) | `min(1, max(0, (u + FLOOR) / (98.5 + FLOOR))) ** 2.0`，`FLOOR = 0.0` | 已覆盖：校准锚点与分档系数 |
| S | 最终得分 | 客观 | 门槛系数及操作、收益得分 | 通过 G1 和 G2 后，将加权得分乘以 G3 至 G6 各未通过项系数的乘积 | [tests/grade.py#L100-L105](tests/grade.py#L100-L105)、[tests/grade.py#L123-L123](tests/grade.py#L123-L123) | `round(factor × (0.15 × S_ops + 0.85 × S_opt), 4)` | 已覆盖：参考解、基准与退化策略 |
