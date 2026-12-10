---
name: cua-task-dev
description: End-to-end CUA task engineering, calibration, SiriSer QC self-audit, and Codex silent-offload workflow for developing or reworking CUA tasks on quyanyi Linux (agy) or Windows.
---

# CUA 任务开发与质检闭环（`v6.3` 基准）

## 何时使用
- 开发全新 CUA 任务仓库（孤儿分支 `task/XX-<slug>`）；
- 对已有题目进行难度区分度迭代（拉低弱模型至 `<= 0.40`、保证强模型稳定 `> 0.40` / 冲刺 `1.00`）；
- 按 `origin/utility` 的 SiriSer 质检返修反馈进行全面合规自检与返修。

## 必读基准文档（同仓库 `utility` 分支）
- 全量开发与设计规范：`dev/HANDOFF_NEXT_SESSION.md`（`v6.3`）
- 题面与提案编写规范：`dev/PROMPT_AUTHORING_HANDOFF.md`
- 平台返修复盘与提交前清单：`docs/siriser-qc-rework.md`
- SiriSer 返修意见原文：`docs/siriser-qc-feedback-original.md`
- 省额度条件评测流程：`skills/conditional-eval-probe/SKILL.md`

---

## 一、不可逾越的平台质检硬红线（全部一票否决）

### 1. 纯线性相加 & `score-control-scan` P0 零嫌疑
- 总分必须严格等于独立检查点线性加权和：`reward = round(sum(weight * passed for ...), 4)`，其中 `passed in {0, 1}`、`sum(weight) == 1.00`、单项权重 `<= 0.30`（建议 `<= 0.22`）。
- 基础流程/查阅/安全红线权重保持紧凑（合计 `0.15–0.20`），核心优化按正交维度拆分占 `0.80–0.85`（单全局聚合标量最多 1–2 档且合计 `<= 0.35`）。
- **严禁**：`min`/`max` 总分截断（含 `max(0.0, min(1.0, score))`）、`**`/`pow` 幂次曲线、乘数/归零门、`allgood`/`_gated`/`_truth_ok` 隐性联动、同一错误跨检查点重复扣分、大 `try/except` 跳过后续检查、`except` 块内 `return`。
- **单点变异铁律**：单独破坏任一检查点 `i`，总分严格只减少 `-w_i`；`tests/grade.py` 自身含 `>= 20` 个可执行 `assert`；环境/基线/引擎故障必须显式抛 `InfraError` 非零退出（绝不伪装成模型 `0.0000` 分，也不扣 `C1`）。

### 2. `v6.3` SiriSer 返修零复发铁律（`CUA-D1 / CUA-D2 / CUA-B3`）
- **`CUA-D1` 必做查阅落库与跳过矩阵**：
  - 题面（`instruction.md`）明文要求查看的材料（图片、历史帖、工单、次日日报与告警）必须由服务端在 UI 与 API 双通道均落库留痕（带严格单调递增纳秒时间戳，`/health` 保持只读），并设独立检查点；
  - 单测必须覆盖**查阅跳过矩阵**（干净环境分别测「不访问」「只看部分」「发布后补看」「漏看某轮次日监控」，确认精确只扣对应检查点）。只供参考的材料在文案中写明可选。
- **`CUA-D2` 所有数值达标线必须三方公开**：
  - `tests/grade.py` 中所有作为判定边界的具体数值阈值、分维度目标线、成本/红线边界及**单位与比较符号（`>=` / `<=`）**，必须同步公开在 `/workspace/README.md`、概览 API 与前端页面；**严禁只写“尽量提高”而隐藏精确达标线**；
  - 防泄题边界严格限定为：严禁泄露 C99 内部闭式公式、隐参/拐点或最优解答案。
- **`CUA-D1` 交付全字段反例测试**：
  - CSV/JSON 交付校验必须覆盖 schema 声明的全部必填字段；单测必须逐项构造反例（缺列/缺字段、错类型、错值、数据不同步、重复键）确认对应检查点必败且不连坐其他项。
- **`CUA-B3` 零歧义 & 冻结保护 & Hybrid 合规**：
  - 引擎里实际扣分的每一条边界/冲突/零修改尝试规则必须在 `/workspace/` 可见文档无歧义写明；
  - 严禁出现“只能用 UI / 禁止 API”等限制手段措辞；
  - 过审的 `instruction.md`、`proposal.md`、`task.toml` 及冻结静态图必须用 SHA256 锁定，逐字节不变。

### 3. 容器与工程规范
- `environment/Dockerfile` 双阶段必须内置国内加速源 `ARG`（默认清华 TUNA `DEBIAN_MIRROR` / `PIP_INDEX_URL` + `npmmirror` `PLAYWRIGHT_DOWNLOAD_HOST`），末尾 `CMD ["sleep", "infinity"]`；
- `entrypoint.sh` 后台拉起服务、等待 `/health` 后 `exec "$@"`；`tests/test.sh` 清理 `/logs/agent/browser/*.{png,jpg,jpeg}` 后 `exec python3 /tests/grade.py`；
- C99 引擎按 `gcc -std=c99 -O2 -Wall -Wextra -Werror -s` 零警告编译，`root:service` `0750` 隔离；导出到 `/workspace/output/` 的文件显式 `chmod 0644`；
- 全仓库零顶级硬编码 `PASSWORD` / `SECRET` / `API_KEY` 常量（C1 合规）；所有 `*.sh` 保持 Git `100755` 且严格 LF (`\n`)；
- `verifier-checkpoints.md` 采用 11 列 D11 规范，题面原句逐字匹配 `instruction.md`，代码行号由 AST 单测自动核验。

---

## 二、反套壳设计与区分度校准原则

1. **拒绝套壳**：紧扣每题原生业务打造全新数学/交互内核（如离散匹配、状态化博弈、有限期 Markov 控盘等），不机械复制“固定历史 OLS + 4 次付费探测 + 两轮工单”模板。
2. **强模型可辨识性保护（Task #10 教训）**：
   - 历史/观测数据相对未知参数必须保持**充分富余自由度**（严禁 12 参数挤 12 行导致零自由度），并附带通用无特权特征回归单测（`RMSE` 可辨识）与带噪近似强模型代理（`ApproxStrongModelProxy == 1.00`）；
   - 视觉图表/文案的物理方向必须与 C99 引擎 100% 自洽，参考求解器必须按真实公开红线求解（严禁参考求解器人为缩水导致门槛偏松）。
3. **弱模型多代理本地门禁**：上云前本地跑通全套弱代理（追短期指标贪心、静态均分、照抄历史、手工启发式、纯线性 OLS、单步短视贪心、开环无重规划、以及已收集的真实弱模型轨迹重放），全部严格 `<= 0.38`，同时 `Oracle`、`Top-30` 邻域与近似强模型均稳定 `1.0000`、`NOP = 0.0000`。

---

## 三、`quyanyi` Linux（`agy` + Codex CLI）静默开发 SOP

1. **先评审再动工**：新题 `v0.1.0` 或大重构前先输出核心机制、图表方案与 Checkpoint/权重表由用户确认；
2. **Codex 静默投递（极低主会话 Token 消耗）**：
   - 将完整规格写入 `<repo>/.local/codex_prompt_<ver>.md`（严禁把 `.local/` 提交进 Git）；
   - 严禁 `--dangerously-bypass-approvals-and-sandbox`；按需用 `-s read-only` 或 `-s workspace-write`：
     ```bash
     cd "<repo>"
     mkdir -p .local
     codex exec -s workspace-write -C "<repo>" -o ".local/codex_<ver>_summary.md" - \
       < ".local/codex_prompt_<ver>.md" > ".local/codex_<ver>.log" 2>&1
     echo "CODEX_EXIT=$?"
     ```
   - 主会话**严禁读取完整 `.local/codex_<ver>.log`**，只读 `.local/codex_<ver>_summary.md`，再配合 `git status --short`、`git diff --stat`、核心文件 diff 与逐张 PNG 肉眼审图做独立复核。
3. **Linux 本地直接编译与全量测试**：
   ```bash
   cd "<repo>"
   gcc -std=c99 -O2 -Wall -Wextra -Werror -s environment/engine/*_engine.c -o environment/engine/*_engine
   PY=/home/quyanyi/cua-test-venv/bin/python; [ -x "$PY" ] || PY=python3
   "$PY" -m unittest discover -s tests -p "test_*.py" -v
   ```
4. **权限核验与推送**：
   ```bash
   git update-index --chmod=+x solution/solve.sh environment/entrypoint.sh environment/reset.sh tests/test.sh
   git push origin <task-branch>
   ```
   - 首版 `v0.1.0` 仅打包交付一次带 `.git/` 的初始化压缩包（在干净临时目录解压验净）；`v0.2.0+` 迭代一律直接 `git push` / `git pull --ff-only` 同步，不再重复打包。
   - 严禁在任务主分支提交 `eval-results/`，避免污染镜像构建上下文。
