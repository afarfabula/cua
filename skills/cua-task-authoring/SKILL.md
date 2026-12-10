---
name: cua-task-authoring
description: Author novel CUA task instructions (instruction.md) and proposals (proposal.md) with distinct mathematical kernels, browser-native workflows, and SiriSer QC compliance.
---

# CUA 新题构思与题面/提案编写

## 何时使用
- 构思全新领域的 CUA 任务（编写 `instruction.md` 与 `proposal.md` 提交人工过审），**不负责直接写后端代码**。

## 必读参考（同仓库 `utility` 分支）
- 编写规范与已占领域避重表：`dev/PROMPT_AUTHORING_HANDOFF.md`
- 工程开发与最新质检红线：`dev/HANDOFF_NEXT_SESSION.md`（含 Task #0–#10 全量已占内核台账）

## 核心编写铁律
1. **真人职场口吻**：`instruction.md` 控制在 200–400 字，自然交代系统台子与端口、业务对象、保护项、核心目标、必做查阅动作及 `/workspace/output/` 具体交付文件名；严禁 `1./2./3.` 编号清单、严禁 `本任务旨在/考察智能体` 等元话术、严禁游戏或算法学术术语穿帮。
2. **`proposal.md` 五段必备**：依次正面回答 `业务场景：`、`什么岗位：`、`目的和意义：`、`交付给谁：`、`对方拿到后：`，与 `instruction.md` 100% 一致。
3. **Hybrid 与去歧义**：严禁出现“只能用 UI / 禁止 API / 不能用 DOM”限制；题面写出的每一个必做查阅动作（如看图表、查历史帖、次日看告警）后续都必须在服务端落库并进独立检查点（`CUA-D1`），不写无法落库核验的空泛要求。
4. **原生创新与领域多样**：严禁换皮复用已有 Task #0–#10 的底层内核；优先覆盖平台官方 6 类 `scenario`（`新闻媒体`、`教育学习`、`论坛社交`、`娱乐生活`、`健康医疗`、`其他`）中尚稀缺的场景。
