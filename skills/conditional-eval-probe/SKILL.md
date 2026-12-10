---
name: conditional-eval-probe
description: opus 推理太慢（单次 40-60 分钟，限流时更久）时的省钱评测流程：先用 qwen4×1 探针判定难度方向，再按分数分支决定是否继续烧 opus，任何一次分数不符预期立即停止。目标是在不修改文件的前提下让 qwen×5 与 opus×2 被 0.4 分隔。
---

# 条件分支评测流程（qwen 探针 → opus → 5+2）

## 背景与动机

opus5-5 单次评测要 40-60 分钟（mr-gateway 限流时可达数小时），一次全量 5+2
= 5×qwen + 2×opus 并行也要约 1 小时。返修调难度阶段分数方向未知，
直接跑全量会频繁浪费 opus 额度。因此改为**条件分支式**：用便宜的 qwen 探针
（约 15-20 分钟）先判方向，符合预期才逐级追加投入。

## 前置（每次返修后固定流程）

1. skill-update 更新 5 个 skill（cua-pre-valid / task-build / task-eval / cua-eval-check / cua-task-qc）
2. `cua-pre-valid`：nop=0.0、oracle=1.0 双过才继续
3. `task-build`：重建镜像并写回 task.toml
4. 以上任一失败 → 停下报告，不进入评测

## 评测分支（严格按序，任一不符立即停）

```bash
# 第一步：qwen 探针（环境变量按公网链路惯例加载）
eval "$(grep '^export ' ~/.bashrc)" && cd /root/.claude/skills/task-eval
task-eval --providers qwen4 --provider-counts qwen4=1 --env ap
```

| 探针结果 | 动作 |
| --- | --- |
| **qwen > 0.4**（题目偏易） | 把该模型推理轨迹推送远端（eval-results 约定目录）作为证据，**停止**，等调难度 |
| **qwen ≤ 0.4**（方向正确） | 继续第二步：`task-eval --providers opus5-5 --provider-counts opus5-5=1 --env ap` |

| 第二步结果 | 动作 |
| --- | --- |
| **opus ≤ 0.4**（题目偏难） | **停止**，报告等调难度 |
| **opus > 0.4** | 继续第三步：补齐剩余样本 `task-eval --provider-counts qwen4=4,opus5-5=1 --env ap`（与已有 1+1 合成 5+2） |

## 终态判定

理想终态：**不改任何文件**的情况下，同一题 qwen×5 均分 ≤ 0.4、opus×2 均分 > 0.4
（两线把强弱模型分开）。终态用 `cua-eval-check` 出正式结论（result=1）。

## 铁律

- 任何一次分数不符合该步预期 → **立即停在该步**，不要继续推理烧额度
- 每步之间不修改题目文件；改了文件等于换题，前面样本作废
- opus 作业观察期按 agent 超时上限预估（本链路 5 小时），网关限流时用
  proxy-hub 日志判健康（40 分钟无 200 = 卡死，取消作业而非干等）
- 分数落地后轨迹按 `eval-results/<模型>-r<轮次>/run-N/` 约定上传 git 分支
