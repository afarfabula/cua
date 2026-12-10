---
name: siriser-rework-monitor
description: Monitor SiriSer CUA rework, recover the task-specific Claude session, enforce AP rollout stop rules, and hand off blocked fixes to the owner.
---

# SiriSer 返修监控

## 范围
- 返修经 quyanyi 常驻 Chrome/noVNC 进入 SiriSer 工作台和各题 WebIDE；原验收状态监控独立运行，不切换。
- 当前负责 #0 GPU、#2 赛事广告、#7 跨境风控。#5 酒店由用户处理，不操作。
- 返修原文：同仓库 utility 分支的 `docs/siriser-qc-feedback-original.md`。读取资料用 `git show origin/utility:<path>` 等只读方式，不在有改动或跑任务的工作树强切分支。
- 恢复当前题工作目录下最新的对应 Claude 对话。先看现有终端；有活跃会话或任务不另起、不发 Ctrl+C。不能确认对应会话时停下来报告，不恢复别的题。
- 检查 GitHub SSH 对目标仓库是否可访问。优先使用现有公钥。有需要才生成单独命名的新 key，不覆盖旧 key、不更换已有配置。只汇总 `.pub` 整行和所属题，绝不读取或转发私钥、令牌或登录态；由用户统一添加。若等待添加，暂停后续步骤。

## 状态与执行
1. 每题记录分支、完整 commit、环境/镜像、run ID、模型、分数及结果路径。fix 未完成时先查 SSH 和读返修资料，然后停住；不 build、不推理。若已完成，先确认目标提交和干净工作树，不覆盖任何用户改动。
2. 依次执行 `skill-update cua-pre-valid`、`skill-update task-build`、`skill-update task-eval`、`skill-update cua-eval-check`、`skill-update cua-task-qc`，再执行 `cua-pre-valid`、`task-build`。失败则停。
3. 先 `task-eval --providers qwen4 --provider-counts qwen4=1 --env ap`。Qwen > 0.40：归档该次非敏感轨迹到当前题的远端，再停。Qwen < 0.40：再启动一次 Opus 5.5；Qwen 恰等于 0.40 未授权分支，停并报告。
4. Opus > 0.40 才继续补四次 Qwen、一次 Opus；任何新结果不符合预期即停止，不为凑批次继续跑。补跑用可逐次观察的方式，不提前排队无法停止的一批。平台错误不作模型零分，记录错误并暂停；不要自作主张重跑。最终以同一冻结提交、同一环境/镜像、未修改任务文件的 5 次有效独立 Qwen 和 2 次有效独立 Opus 结果报告分数、均值（Qwen ≤ 0.40，Opus > 0.40）及证据。
5. 异常、未达标或需要修改：现在仅通知用户，不擅自指挥 AGY，等用户处理。盯对应题远端分支；只有新 commit 确认为该题返修且没有在跑的旧任务时才续跑。续跑发原句：「拉取最新commit，重新按照我们的规则开始跑ap遇到分数有问题停下来」。不得自行提交返修。
6. 监控优先读任务状态、日志或结果文件；按题、commit、run ID 去重，仅在结果、阻塞和新 fix 时报告。WebIDE 断连只能标记未知，不等于推理失败；不靠定时刷新、模拟输入或重置在线会话保活。没有可信证据就不启动下一步。

## 未修好时的开场
告诉 Claude 本题需返修、utility 上有原文和本 skill、fix 尚未完成；只检查 SSH 和准备，等用户确认新 fix。不得混用其他题的会话或产物。
