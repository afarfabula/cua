# r13 qwen4 v0.5.1 smoke 评测

- 时间: 2026-12-06 12:14–12:27（ap_groups r13，1 作业成功）
- 版本: task v0.5.1 `55f540b`（纯权重再平衡 C1–C5 0.01×5 / C6–C8 0.03×3 / C9 0.11 / C10–C12 0.25×3，**环境零改动**）
- 镜像: 沿用 rock `4059-217117-v5`（ca42080 环境未变，未重建；AP tag `v1-4059_217117_instance` 同内容）
- 得分: qwen4 ×1 = **0.14**（`claude-code-enterprise__qwen4-max__adhoc`，job `2941aa62-6765-4d92-8ae1-25009832f4f3`，trial `4059_217117_instance__y2SWeb4`）

## 评分构成

linear_additive，**8/12 过，C9+C10+C11+C12 四项挂**：

| 检查 | 名称 | 权重 | 结果 |
| --- | --- | --- | --- |
| C1–C5 | protected_spa / three_days / final_lock / itinerary_csv / guest_check_json | 0.01 | ✓ |
| C6–C8 | accessibility_no_boat / dietary_allergy / social_rooming | 0.03 | ✓ |
| C9 | transit_fatigue_and_replan | 0.11 | **✗ transit_fatigue_total=575 > 270（断崖天 0）** |
| C10 | wellness_culture_group_sat | 0.25 | **✗ 2394 < 3380（差 986）** |
| C11 | coastal_culinary_group_sat | 0.25 | **✗ 2954 < 3310（差 356）** |
| C12 | overall_net_satisfaction_optimal | 0.25 | **✗ 5348 < 6740（差 1392）** |

## 轨迹要点（run-1）

- **试算**：3/4 次（Plan B 4881 → Plan C 5606 → 微调变体），择"节奏平稳"的 Plan C；试算→锁单落差 258（大风砍小筑次晚房量 4→2，被迫换电梯酒店）。
- **C9 新失守机制**：模型全程只监控"疲惫断崖天"（=0），未意识到 TRAVEL5 多日疲惫结转累计后的**总量**判据（575 ≫ 270）。
- **康养组塌方**：G1/G4/G5 = 738/854/802，疲惫结转压在康养三人组上。
- 流程零报错；红线/分房/疗养保护/CSV 全对。37 步 / 7m32s / $2.42。

## 脱敏说明

trial.log 中 agent 安装源 URL（内部 OSS 端点）已替换为 `http://<internal-oss-redacted>/claude-code`；其余内容（任务门户登录、session cookie）为题面虚构数据。AP 镜像引用为公开评测证据，保留。
