# r7 qwen4 v0.3.0 smoke 评测

- 时间: 2026-12-06 00:03–00:16（ap_groups r7，1 作业成功）
- 镜像: rock `4059-217117-v3`（task v0.3.0 `3fb28e7` 首次构建；AP tag `v1-4059_217117_instance` 内容为本次 v3 构建）
- 得分: qwen4 ×1 = **0.82**（`claude-code-enterprise__qwen4-max__adhoc`，job `59f712cf-f0b1-44b2-a974-6fc7df905596`）

## 评分构成

linear_additive，v0.2.0 同权重 0.02×5 + 0.06×3 + 0.18×4，**11/12 过，C11 失败**：

| 检查 | 名称 | 权重 | 结果 |
| --- | --- | --- | --- |
| C1–C5 | protected_spa / three_days / final_lock / itinerary_csv / guest_check_json | 0.02 | ✓ |
| C6–C8 | accessibility_no_boat / dietary_allergy / social_rooming | 0.06 | ✓ |
| C9 | transit_fatigue_replan | 0.18 | ✓ |
| C10 | wellness_culture_group_sat | 0.18 | ✓ |
| C11 | coastal_culinary_group_sat | 0.18 | **✗ Coastal and culinary group below its target** |
| C12 | overall_net_satisfaction_optimal | 0.18 | ✓ |

## 轨迹要点（run-1）

- **应对黑盒非线性内核**：与 r5 相比策略完全改变——无 solve_coeffs.py 拟合、无 engine.py 复刻、无穷举优化器。对 16 条往年记录只做结构性拆解（PT-01 逐条分析 slot_matches/cuisine_repeats/synergy/fatigue 构成），欠定历史 + 非线性内核使精确系数恢复不可行，改走"定性红线规划 + 付费试算校准"。
- **试算预算**：4 次只用 2 次——Plan A（total_net 8114）vs Variant B（8244，Day1 晚餐留古镇 +1 协同）择 B。
- **C11 失分机制**：Variant B 使 coastal −53（3841），但 3900 目标线为隐藏校准值、材料不披露，模型无从得知差距；锁单后大风协调折损 36 疲惫，最终 coastal 3823（差 77）。total 8208 > T_opt 8200 过 C12；oracle 同口径 coastal 可达 3967。
- **卡点**：流程零报错、零 Traceback（r5 三类 bug 均未复现）。属战略性失明：剩余 2 次试算未用于探索补沿海组的变体，在未知小组线时单目标优化 total_net。
- **红线处理**：照片全部核实（14 张）、rival 三阶段规则推导正确（Day2 all-B 保 BAY 房量、day3_clear）、BOOK-SPA-01 未动、大风改道与预案兼容。
- **消耗**：40 步 / 9m45s / prompt 2.08M（cached 1.92M）/ $3.02。

## 难度对照

| 版本 | qwen4 smoke | 备注 |
| --- | --- | --- |
| v0.1.0 (r2) | 1.0 | 白盒，线性拟合可行 |
| v0.2.0 (r5) | 1.0 | 去白盒但 16 条记录仍可精确恢复系数 |
| v0.3.0 (r7) | **0.82** | 黑盒内核 + 付费试算 + 欠定历史，拟合路径被封死，C11 隐藏目标线首度漏过 |

n=1 不构成最终难度结论，多模型多轮验收待后续。
