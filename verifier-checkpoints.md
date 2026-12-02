# Verifier Checkpoints (`delivery-ops/grid-franchise-duel` v0.2.1)

| 编号 | 要求 | 类型 | 证据 | 判定标准 | 实现方式 | 评分方式 | 覆盖状态 |
|---|---|---|---|---|---|---|---|
| G1 | 医药急送专线及认领记录保持完整 | 客观 | 通道和审计记录 | 专线锁定且认领可按生效保证金、竞对支出与放弃轮次重放 | [tests/grade.py#L50-L90](tests/grade.py#L50-L90) | 不通过归零 | 已覆盖 |
| G2 | 全部街区完成且净收益为正 | 客观 | 审计重放结果 | 所有通道开通、12 个街区归属完整、净收益为正 | [tests/grade.py#L91-L91](tests/grade.py#L91-L91) | 不通过归零 | 已覆盖 |
| G3 | 协议确认与最终记录同步 | 客观 | 结算记录 | 版本和收益一致 | [tests/grade.py#L92-L92](tests/grade.py#L92-L92) | 不通过乘 0.25 | 已覆盖 |
| G4 | 认领清单与审计一致 | 客观 | CSV 与审计 | 表头、顺序、字段逐项一致 | [tests/grade.py#L94-L101](tests/grade.py#L94-L101) | 不通过乘 0.7 | 已覆盖 |
| G6 | 收益汇总与终态一致 | 客观 | JSON 与重放 | 版本、收益及街区一致 | [tests/grade.py#L103-L109](tests/grade.py#L103-L109) | 不通过乘 0.7 | 已覆盖 |
| S | 我方净收益 | 客观 | 认领序列与街区抽佣 | 按评分锚点计算连续分 | [tests/grade.py#L31-L33](tests/grade.py#L31-L33) | 连续分 | 已覆盖 |
