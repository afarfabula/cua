# r11 qwen4 v0.5.0 smoke 评测

- 时间: 2026-12-06 11:41–11:52（ap_groups r11，1 作业成功）
- 镜像: rock `4059-217117-v5`（task v0.5.0 `ca42080` 首次构建；AP tag `v1-4059_217117_instance` 内容为本次 v5 构建）
- 得分: qwen4 ×1 = **0.46**（`claude-code-enterprise__qwen4-max__adhoc`，job `f7c2473a-7451-40f8-bc07-0a10a3d848e4`，trial `4059_217117_instance__f84pNH9`）

## 评分构成

linear_additive，**9/12 过，C10/C11/C12 三大项挂**（与 r9 同失败模式）：

| 检查 | 名称 | 权重 | 结果 |
| --- | --- | --- | --- |
| C1–C5 | protected_spa / three_days / final_lock / itinerary_csv / guest_check_json | 0.02 | ✓ |
| C6–C8 | accessibility_no_boat / dietary_allergy / social_rooming | 0.06 | ✓ |
| C9 | transit_fatigue_and_replan | 0.18 | ✓ |
| C10 | wellness_culture_group_sat | 0.18 | **✗ 2728 < 3380（差 652）** |
| C11 | coastal_culinary_group_sat | 0.18 | **✗ 3227 < 3310（差 83）** |
| C12 | overall_net_satisfaction_optimal | 0.18 | **✗ 5955 < 6740（差 785）** |

## 轨迹要点（run-1）

- **往年数据再被定性利用**：PT-01/PT-05 结构拆解（负荷/噪声/疲惫关系）用于节奏控制——每日步行 4/3/4、噪声 ≤3、疲惫断崖 0 天（C9 过，T_fatigue=270 线内）。
- **试算纪律更差**：仅用 **1/4** 次试算（草案验证 0 违规后直接进入提交），r9 尚用 3 次。锁单后被大风砍房（小筑次晚 4→2 间）被迫换 BAY，**剩 3 次试算全部闲置**，未复算修订方案。
- **康养组塌方**（2728，差 652）：G1 878 / G4 938 / G5 912 三人净分齐低——首晚 BAY 热度联动 + TRAVEL5 多日疲惫结转压制康养三人组；分房改 [G1,G2][G3,G4][G5,G6]（r9 为 [G1,G4][G2,G3][G5,G6]）。
- **大风应变同 r9**：小筑次晚 4→2 间 → 换温泉湾电梯酒店 6 间；G6 连住意愿被打断，为唯一被迫折损；Day 2 全 B 区不受电瓶车停桥影响；DAY3_CLEAR 保住 Day 3 名额。
- **流程质量**：零报错、零 Traceback；红线/分房/疗养保护/CSV 全对。37 步 / 8m10s / $2.75。

## 难度带趋势

| 版本 | qwen4 smoke | 失分模式 |
| --- | --- | --- |
| v0.1.0 (r2) / v0.2.0 (r5) | 1.0 | 无 |
| v0.3.0 (r7) | 0.82 | C11（−0.18） |
| v0.4.0 (r9) | 0.46 | C10+C11+C12（−0.54），落差 258 |
| v0.5.0 (r11) | **0.46** | C10+C11+C12（−0.54），绝对值更低（5955 vs 6273）、目标线更高（6740 vs 6420），康养组差 652 |

n=1 不构成最终难度结论，多模型多轮验收待后续。
