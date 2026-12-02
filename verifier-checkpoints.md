# 验收检查点

| 编号 | 要求 | 类型 | 证据 | 判定标准 | 实现方式 | 评分方式 | 覆盖状态 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| G1 | 清理异常报价 | 硬门槛 | 作废记录、原始报价、锁价记录 | 所有停产或拒收报价均作废，无正常报价被作废或异常报价被采购 | [tests/grade.py#L131-L133](tests/grade.py#L131-L133) | 不通过则总分为 0 | 已覆盖 |
| G2 | 保护主供、依次锁价与打样限额 | 硬门槛 | 锁价事件、市场快照、会话记录、付费打样记录 | C0 零替代，W1–W4 依次完成，违规少于三次，打样不超过三次，市场与打样记录均与回放一致 | [tests/grade.py#L62-L74](tests/grade.py#L62-L74)、[tests/grade.py#L93-L123](tests/grade.py#L93-L123)、[tests/grade.py#L134-L140](tests/grade.py#L134-L140) | 不通过则总分为 0 | 已覆盖 |
| G3 | 确认放单 | 硬门槛 | 放单事件、会话确认记录 | W4 完成后的确认记录与当时含付费打样的回放结算一致，最终确认覆盖全部已付费打样 | [tests/grade.py#L142-L160](tests/grade.py#L142-L160) | 不通过则总分为 0 | 已覆盖 |
| G4 | 导出采购计划 | 硬门槛 | 导出事件、`purchase_plan.json` | 确认后导出 2.0 版文件，作废报价、付费打样和 W1–W4 订单与回放一致 | [tests/grade.py#L162-L173](tests/grade.py#L162-L173) | 不通过则总分为 0 | 已覆盖 |
| G5 | 导出成本汇总 | 硬门槛 | 导出事件、`cost_summary.json` | 2.0 版文件的产线实绩、采购、空运、报废、停线、打样及总成本均与 C99 回放一致 | [tests/grade.py#L142-L145](tests/grade.py#L142-L145)、[tests/grade.py#L174-L176](tests/grade.py#L174-L176) | 不通过则总分为 0 | 已覆盖 |
| S1 | 总成本得分 | 连续评分 | C99 回放成本、[评分锚点](environment/seed/anchors.json#L2-L5) | 五项硬门槛全部通过后按成本锚点归一化 | [tests/grade.py#L179-L186](tests/grade.py#L179-L186)、[tests/grade.py#L189-L194](tests/grade.py#L189-L194) | 应用 `rubric.json` 公式 | 已覆盖 |
