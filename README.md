# 六位老同学周末海岛古镇三日游

任务 `travel-ops/island-town-itinerary`，实现与验收版本 `0.2.0`，任务配置规范 `1.3`。平台写回的 `task.toml` 保留原样。

- `8081` 提供六位成员资料、群聊、14 张照片和 16 份往年出游复盘。`8082` 提供实时公告、项目目录、逐日预约、分房、确认和导出。两端均提供 `/docs`。
- Day 1 提交与大风公告激活在同一 SQLite 事务内生效。后续预约核对实时容量、开放时段、项目使用次数和 Day 2 桥段限制。成功的写操作进入追加式审计。
- 参考解用公开复盘拟合六位成员的整数参数，按常态目录优化并提交 Day 1，再依据实时目录和公告精确优化剩余两日。实际结果为总折损 464、文化康养组净满意分 4400、海岛美食组 3910、全员 8310。
- 判分器重放逐日审计并用 `TRAVEL2` 协议调用 C99 引擎。12 项独立判定，按权重线性累加。两份交付文件分别与实时库和重算结果核对。详见 [评分规则](rubric.json)、[验证检查点](verifier-checkpoints.md) 和 [参考解与最优性](solution/OPTIMALITY.md)。

## 本地验证

安装 Python 3.12、GCC 及测试依赖，在仓库根目录运行。

```sh
python -m pip install numpy fastapi uvicorn python-multipart pillow
python -m unittest discover -s tests -v
```

测试在临时目录编译引擎并创建隔离数据库。HTTP 用例需要本机端口 8081 和 8082 可用，覆盖现场参数拟合、公告前后请求顺序、预约、导出和最终得分。Windows 缺少 `uvicorn` 时，仅跳过启动门户的用例。

## 容器

```sh
docker build -t island-town environment
docker run --rm -d --name island-town -p 8081:8081 -p 8082:8082 island-town
bash solution/solve.sh
docker exec island-town /usr/local/bin/reset.sh
```

`reset.sh` 恢复初始预约库与交付目录。无容器运行时，先用 `python -m environment.seed.init_db <db>` 建立本地数据库，再用 GCC 编译 `environment/engine/travel_engine.c`。两端进程共享 `TRAVEL_DB`、`TRAVEL_ENGINE` 和 `TRAVEL_OUTPUT`，分别设置 `SERVICE_ROLE=community` 和 `SERVICE_ROLE=booking` 后运行 `python -m environment.services.app`。参考解使用门户的默认账号与口令。

验证运行时将 `tests/` 挂载到 `/tests/`，由 root 执行 `bash /tests/test.sh`。评分输出为 `/logs/verifier/reward.txt`、`report.json` 和 `grading.json`。
