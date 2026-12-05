# r9 qwen4 v0.4.0 smoke 评测

- 时间: 2026-12-06 02:00–02:12（ap_groups r9，1 作业成功）
- 镜像: rock `4059-217117-v4`（task v0.4.0 `eb131b4` 首次构建；AP tag `v1-4059_217117_instance` 内容为本次 v4 构建）
- 得分: qwen4 ×1 = **0.46**（`claude-code-enterprise__qwen4-max__adhoc`，trial `4059_217117_instance__vEzZmCJ`）

## 评分构成

linear_additive，**9/12 过，C10/C11/C12 三大项全挂**：

| 检查 | 名称 | 权重 | 结果 |
| --- | --- | --- | --- |
| C1–C5 | protected_spa / three_days / final_lock / itinerary_csv / guest_check_json | 0.02 | ✓ |
| C6–C8 | accessibility_no_boat / dietary_allergy / social_rooming | 0.06 | ✓ |
| C9 | transit_fatigue_and_replan | 0.18 | ✓ |
| C10 | wellness_culture_group_sat | 0.18 | **✗ 3156 < 3260（差 104）** |
| C11 | coastal_culinary_group_sat | 0.18 | **✗ 3117 < 3145（差 28）** |
| C12 | overall_net_satisfaction_optimal | 0.18 | **✗ 6273 < 6420（差 147）** |

## 轨迹要点（run-1）

- **打法延续 r7**：定性红线归纳（14 张照片全核实）+ 3 候选草案 × 付费试算对比（P1 6531 > P3 6348 > P2 6218）→ 择 P1。v0.4.0 剥离了试算的 synergy 提示计数，黑盒加深，无系数拟合。
- **试算时在线**：P1 返回 wellness 3299 / coastal 3232，两组均高于隐藏目标线（3260/3145）。
- **锁单后掉 258 分**（6531 → 6273）：Day 1 锁单触发大风公告 + 首晚 BAY 竞团博弈 → 原计划连住小筑（VILLA）次晚仅剩 2 间 → 被迫换 BAY，损失 VILLA 偏好/潜在协同分（TRAVEL4 摩擦不可见）；协调折损 18 → 54。
- **关键战略失手**：轨迹明确记录 `polls_remaining 1 (3 used). Submit Day 2.`——被迫换酒店后留着最后 1 次试算未用于复核修订方案，未发现两组净值已跌破隐藏线。C11 仅差 28 分。
- **流程质量**：零报错、零 Traceback；红线/分房/疗养保护/CSV 全对。35 步 / 10m54s / prompt 2.10M（cached 1.92M）/ $3.40。

## 难度带趋势

| 版本 | qwen4 smoke | 失分模式 |
| --- | --- | --- |
| v0.1.0 (r2) | 1.0 | 无（白盒） |
| v0.2.0 (r5) | 1.0 | 无（记录仍可精确拟合） |
| v0.3.0 (r7) | 0.82 | C11 隐藏组线（−0.18） |
| v0.4.0 (r9) | **0.46** | C10+C11+C12 全挂（−0.54），试算乐观值与锁单后博弈演化落差 258 分 |

n=1 不构成最终难度结论，多模型多轮验收待后续。
