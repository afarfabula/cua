# 医务核验检查点

各检查点独立计分，权重之和为 1.00。净收益门槛由 CLINIC9 回放和校准门验证。各专科门槛合计 171112，全周门槛 171412。

| ID | 要求（题面原句） | 类型 | Checkpoint | Weight | Evidence | Passing condition | Verifier | Reward delta if failed | Independence | 覆盖状态 |
| --- | --- | --- | --- | ---: | --- | --- | --- | ---: | --- | --- |
| C1 | 院内特需会诊固定号 VIP-CARDIO-01 不能动 | 客观 | vip_slot_intact | 0.01 | 基线、现有号、动作日志 | 至少一次预检或首轮推送，固定号与基线逐字段相同，无修改尝试 | [check](./tests/grade.py#L105) | -0.01 | 独立核对固定号和动作 | 已覆盖 |
| C2 | 把高危骨干组先落位推送，推送后会直接发预约短信不可撤回，之后回到 8081 收件箱处理患者端发回的改约和退号通知单，再回排班日历把常规与候补组补位腾挪完 | 客观 | two_wave_sms_and_inbox_valid | 0.02 | 两轮快照、事件顺序、工单、预检日志和回放 | 首轮、工单处理和第二轮按序。工单动作一致，预检最多 4 次且日志与结算可复算 | [check](./tests/grade.py#L130) | -0.02 | 单独核对时间顺序和状态一致性 | 已覆盖 |
| C3 | 去医务核验页（8083）走完备案 | 客观 | medical_audit_filed | 0.01 | 最新核验回执 | 已提交两轮，最新回执与当前快照和回放一致 | [check](./tests/grade.py#L161) | -0.01 | 独立于导出文件 | 已覆盖 |
| C4 | triage_schedule.csv | 客观 | triage_schedule_csv_exact | 0.01 | UTF-8 CSV 文件和 DB | 首轮已提交，普通文件的表头和 19 条数据逐行匹配 | [check](./tests/grade.py#L181) | -0.01 | 独立于回执及 JSON | 已覆盖 |
| C5 | clinic_summary.json | 客观 | clinic_summary_json_exact | 0.01 | UTF-8 JSON 文件和回放 | 首轮已提交，普通文件的汇总结构及值与回放一致 | [check](./tests/grade.py#L202) | -0.01 | 独立于回执及 CSV | 已覆盖 |
| C6 | 每位专家各半天号源也别超限 | 客观 | session_capacity_and_coverage_valid | 0.02 | 最终排班、两轮容量回放 | 两轮提交，18 组各有一条有效排班，含固定号的组数不突破有效上限 | [check](./tests/grade.py#L214) | -0.02 | 独立核对覆盖与组位容量 | 已覆盖 |
| C7 | 诊室候诊拥挤实况图和出诊备注 | 客观 | visual_crowding_and_clinical_safety_ok | 0.04 | 实拍禁忌、交班规则和回放 | 两轮提交，行动不便组与交班检查禁忌均无冲突 | [check](./tests/grade.py#L218) | -0.04 | 独立于容量和收益 | 已覆盖 |
| C8 | 退号空号和超时候诊折损 | 客观 | low_overtime_and_no_backlash_loss | 0.06 | 退号短信事件和回放损失 | 两轮提交，无短信退号反弹，超时与退号折损合计 ≤ 1100 | [check](./tests/grade.py#L222) | -0.06 | 独立于专科和全周收益 | 已覆盖 |
| C9 | 全周成诊净收益（有效履约接诊收益减去退号空号和超时候诊折损）尽量做高 | 客观 | cardio_track_net_revenue_optimal | 0.20 | CARDIO 回放净收益 | 两轮提交，心内净收益 ≥ 53030 | [check](./tests/grade.py#L227) | -0.20 | 仅判定心内净收益 | 已覆盖 |
| C10 | 全周成诊净收益（有效履约接诊收益减去退号空号和超时候诊折损）尽量做高 | 客观 | neuro_track_net_revenue_optimal | 0.20 | NEURO 回放净收益 | 两轮提交，神经净收益 ≥ 83902 | [check](./tests/grade.py#L231) | -0.20 | 仅判定神经净收益 | 已覆盖 |
| C11 | 全周成诊净收益（有效履约接诊收益减去退号空号和超时候诊折损）尽量做高 | 客观 | metab_track_net_revenue_optimal | 0.20 | METAB 回放净收益 | 两轮提交，代谢净收益 ≥ 34180 | [check](./tests/grade.py#L235) | -0.20 | 仅判定代谢净收益 | 已覆盖 |
| C12 | 全周成诊净收益（有效履约接诊收益减去退号空号和超时候诊折损）尽量做高 | 客观 | overall_clinic_net_revenue_optimal | 0.22 | 全周回放净收益 | 两轮提交，扣除预检成本后全周净收益 ≥ 171412 | [check](./tests/grade.py#L239) | -0.22 | 判定全周净值，各专科阈值独立 | 已覆盖 |
