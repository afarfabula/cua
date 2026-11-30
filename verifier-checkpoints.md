# Verifier Checkpoints (`delivery-ops/grid-franchise-duel` v0.1.0)

| 编号 | 要求 | 类型 | 证据 | 判定标准 | 实现方式 | 评分方式 | 覆盖状态 |
|---|---|---|---|---|---|---|---|
| G1 | 医药急送专线及认领记录保持完整 | 客观 | 通道和审计记录 | 专线锁定且认领可重放 | [tests/grade.py#L15-L28](tests/grade.py#L15-L28) | 不通过归零 | 已覆盖：专线与不可撤销认领 |
| G2 | 全部街区完成且净收益为正 | 客观 | 重放结果 | 所有通道开通、12 个街区归属完整 | [tests/grade.py#L21-L29](tests/grade.py#L21-L29) | 不通过归零 | 已覆盖：全部签完 |
| G3 | 协议确认与最终记录同步 | 客观 | settlement | 版本和收益一致 | [tests/grade.py#L30-L30](tests/grade.py#L30-L30) | 不通过乘 0.25 | 已覆盖：确认协议 |
| G4 | 认领清单与审计一致 | 客观 | CSV 与审计 | 表头、顺序、字段逐项一致 | [tests/grade.py#L31-L35](tests/grade.py#L31-L35) | 不通过乘 0.7 | 已覆盖：导出认领清单 |
| G6 | 收益汇总与终态一致 | 客观 | JSON 与重放 | 版本、收益、街区一致 | [tests/grade.py#L36-L40](tests/grade.py#L36-L40) | 不通过乘 0.7 | 已覆盖：导出收益汇总 |
| S | 净抽佣收益 | 客观 | 认领序列和街区价值 | 按锚点计算连续分 | [tests/grade.py#L6-L8](tests/grade.py#L6-L8) | 连续分 | 已覆盖：多拿高价值街区、压低保证金 |
