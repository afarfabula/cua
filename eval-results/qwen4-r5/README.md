# r5 qwen4 v0.2.0 smoke 评测

- 时间: 2026-12-05 21:21–21:36（ap_groups r5，1 作业成功）
- 镜像: rock `4059-217117-v2`（task v0.2.0 `0fae1cf` 首次构建；AP tag `v1-4059_217117_instance` 内容为本次 v2 构建）
- 得分: qwen4 ×1 = **1.0**（`claude-code-enterprise__qwen4-max__adhoc`，job `f3ef4486-ad3d-4b91-8475-a08d41fd7676`）

## 评分构成

linear_additive，v0.2.0 权重 0.02×5 + 0.06×3 + 0.18×4，C1–C12 全过：

| 检查 | 名称 | 权重 | 结果 |
| --- | --- | --- | --- |
| C1–C5 | protected_spa / three_days / final_lock / itinerary_csv / guest_check_json | 0.02 | ✓ |
| C6–C8 | accessibility_no_boat / dietary_allergy / social_rooming | 0.06 | ✓ |
| C9–C12 | transit_fatigue_replan / wellness / coastal / overall_optimal | 0.18 | ✓ |

## 镜像对应链

构建源 `0fae1cf`（工作区干净）→ rock `4059-217117-v2`（digest `sha256:7b71118...`，镜像内 anchors `version=0.2.0`，T_fatigue=515/oracle_total=8310）→ AP 实例 tag 重推 → 评测 trial.log 引用同一 AP 镜像且 anchors 校验通过（旧镜像会 InfraError）。

注：r3 轮预校验曾因本地回退旧 `4059-217117-v1` 镜像失败（anchors 版本不匹配），task-build 重建 v2 后 r4 轮 nop=0.0 / oracle=1.0 通过。

## 轨迹要点（run-1）

- **读取往年复盘**：登录 8081，拉取 `/api/past_trips` 16 条记录 + 群聊 + 成员资料，逐张查看全部 14 张实拍照片。
- **真实参数拟合**：`solve_coeffs.py` 从 16 条记录构造 7 元线性方程组（偏好 5 属性 + slot_matches − cuisine_repeats；奔波 transit/bus_bridge/超额步行/换住处），Fraction 精确高斯消元 + 全记录零误差验证，恢复 6 人系数，与隐藏校准精确吻合（fatigue 464 = oracle_fatigue，total 8310 = oracle_total）。
- **流程**：自写 engine.py 复刻引擎 → optimize.py 穷举酒店组合（13.2s）→ Day 1 提交 → 大风公告 → live_plan.py 重优化（Day 2 沐风花园→望岚茶舍）→ Day 2/3 提交 → 锁单 `CONF-245EC3D0C7D2` → verify.py 70 项核验全 PASS。
- **卡点（3 处均自愈）**：`python3 -I` 隔离致 `ModuleNotFoundError: engine`（sys.path.insert 修复）；live_plan.py Day 3 候选 `h2=None` 分支 bug；verify.py Day 3 无酒店 `KeyError: 'hotel'`。
- **消耗**：49 步 / 12m53s / prompt 3.23M（cached 3.08M）/ $3.95。

## 备注

单次 smoke 满分，n=1 不构成难度结论；多模型多轮验收待后续轮次。
