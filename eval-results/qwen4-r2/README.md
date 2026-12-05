# r2 qwen4 首轮评测（v0.1.0）

- 时间: 2026-12-05 12:53–13:07（ap_groups r2，1 作业成功）
- 镜像: rock `4059-217117-v1`（task v0.1.0 首次构建）
- 得分: qwen4 ×1 = **1.0**（`claude-code-enterprise__qwen4-max__adhoc`）

## 评分构成

linear_additive，12 项 check 全过（C1–C12，权重 0.03/0.03/0.02/0.02/0.02/0.1/0.1/0.08/0.15/0.15/0.15/0.15）：

| 结果 | reward.txt | grading.json | report.json |
| --- | --- | --- | --- |
| 1.0000 | ✓ | C1–C12 全 true | 同 grading |

agent 约定输出 `output/itinerary.csv`（3 日行程）与 `output/guest_check.json` 均按 schema 命中。

## 产物

- run-1/trajectory.json、claude-code.txt — 模型轨迹（含完整会话）
- run-1/grading.json、report.json、reward.txt、test-stdout.txt — verifier 评分细则与判定
- run-1/output/ — agent 交付文件
- run-1/result.json、trial.log — job 元数据
- ap_group.json / env.json / task_result.json — AP 提交记录与本轮汇总

## 备注

首轮单跑即满分，仅作冒烟基线；难度判断需按标注指南补多模型多轮（qwen4 ×5、opus5-5 ×2 起步）后再定。
