# infra-capacity/gpu-cluster-rebalance (v0.7.3)

精简高区分度 CUA 任务：**编译隐藏非线性物理内核 + 4 次仿真预算门禁 + 三站点跨系统协商与可视化热力图诊断 + 不可逆并发占位 + 12 项客观检查点线性加权评分**。

## 目录结构
- `environment/engine/sim_engine.c`：C99 编译态黑盒集群物理与成本引擎（构建阶段编译为 stripped 二进制 `chmod 700`，运行态镜像无源码）。
- `environment/services/`：3 个独立轻量 FastAPI 业务台（`:8081` Rack Console、`:8082` Team Negotiation Desk、`:8083` FinOps & Release Portal）共享受保护 SQLite 数据库。
- `tests/grade.py` & `tests/test_cluster_calibration.py`：12 项二元检查点独立计分，按权重求和（总权重 1.00）。测试通过历史提交回放和单项故障验证评分。
- `solution/solve.py`：端到端 Oracle 求解验证脚本。
