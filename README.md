# 六位老同学周末海岛古镇三日游

任务 `travel-ops/island-town-itinerary`，版本 `0.1.0`，任务配置规范 `1.3`。

- `8081` 提供成员资料、群聊和实拍图。 `8082` 提供公示、逐日预约、分房、确认和导出。两个门户各有 `/docs`。
- Day 1 提交与大风公告激活在同一 SQLite 事务生效。后续提交按当时容量校验。成功的写操作进入追加式审计。
- 参考解通过两个门户完成预约。判分器读取实时库、重放逐日审计并调用 C99 引擎独立计算交付与评分指标。检查点与权重见 [rubric.json](rubric.json) 和 [verifier-checkpoints.md](verifier-checkpoints.md)。

## 本地验证

安装 Python 3.12、GCC 和 `fastapi`、`uvicorn`、`python-multipart`、`pillow`。在仓库根目录运行。

```sh
python -m unittest discover -s tests -v
```

单测会在隔离目录编译引擎、建立全新 SQLite 数据库，并启动真实的 HTTP 门户。它们不使用你正在操作的预约库。

## 容器

```sh
docker build -t island-town environment
docker run --rm -d --name island-town -p 8081:8081 -p 8082:8082 island-town
bash solution/solve.sh
docker exec island-town /usr/local/bin/reset.sh
```

`reset.sh` 恢复预约库和两份交付文件的初始状态。无容器运行时，先用 `python -m environment.seed.init_db` 建立本地数据库，并用 GCC 编译 `environment/engine/travel_engine.c`。将 `TRAVEL_DB`、`TRAVEL_ENGINE`、`TRAVEL_OUTPUT` 指向本机对应路径，分别在设置 `PORT=8081` 与 `PORT=8082` 的两个进程运行 `python -m environment.services.app`。如设置自定义 `TRAVEL_PORTAL_PASSWORD` 或 `TRAVEL_SESSION_SECRET`，两进程需使用相同值。

验证运行时将 `tests/` 挂载到 `/tests/`，由 root 执行 `bash /tests/test.sh`。默认将得分写入 `/logs/verifier/reward.txt`，并在同一目录写入 `report.json` 与 `grading.json`。
