# Task #10 年度创作者周首页推荐流四日动态控盘

两个本地门户共享 SQLite 状态。8081 展示往届高赞帖、两张 CJK 监测图和次晨值班动态。8082 提供 12 条历史转移、晨间状态、在线发布、结算和归档。在线发布使用 SQLite 写事务协调不可撤回的四日状态推进。权威结算由确定性 C99 引擎生成。

[值班手册](environment/workspace_init/README.md) 描述用户可见的端口、状态、红线和导出格式。[验收检查点](verifier-checkpoints.md) 列出评分与校准变异。容器只复制值班手册、引擎和服务。

## Windows 本地运行

从仓库根目录执行。需要 Python 3.10 或更新版本、NumPy 和 GCC。重绘图表另需 Matplotlib 和中文字体。

```powershell
gcc -std=c99 -O2 -Wall -Wextra -Werror -s environment/engine/recsys10_engine.c -o environment/engine/recsys10_engine.exe
python environment/seed/generate_charts.py
python -m unittest discover -s tests -v
```

需要启动实际端口时，在同一环境变量配置下运行下列命令，把两个服务放在各自的终端。初始化后可用浏览器访问两个门户。

```powershell
$env:RECSYS10_ROOT = Join-Path (Get-Location) ".local/live-workspace"
python environment/services/recsys10_store.py
python environment/services/plaza_app.py
python environment/services/console_app.py
```

在另一个终端运行 `python solution/solve.py` 可通过真实 HTTP 逐天发布并归档。它从历史转移辨认整数响应参数，每天基于实测状态和当日告警重新规划剩余天数。评分命令为 `python tests/grade.py --json`，与服务使用相同的 `RECSYS10_ROOT`。

## 容器

```sh
docker build -t recsys10 environment
docker run --rm -p 8081:8081 -p 8082:8082 recsys10
```

容器内门户以独立的服务用户运行，评测用户可通过 HTTP 查看历史、发布和归档，归档输出保持可读。管理员可用 `environment/reset.sh` 从干净基线重置在线数据库并移除两份输出。测试为每条轨迹创建独立数据库和输出目录。

## 本地引擎接口

- `recsys10_engine --initial` 输出开场状态。
- `recsys10_engine --step A B C D E [A B C D E ...]` 从开场顺序结算一至四天。每五个参数代表一天。
- `recsys10_engine --replay A B C D E ...` 要求四天配比，输出四份日报和汇总。

`--historical` 由离线种子与图表生成脚本使用。门户只提供历史读取与正式发布、归档操作。
