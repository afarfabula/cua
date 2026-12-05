# 六位老同学周末海岛古镇三日游

任务 `travel-ops/island-town-itinerary`，实现版本 `0.3.0`，任务配置规范 `1.3`。

- `8081` 提供六位成员资料、群聊、14 张照片、6 份单日出游回顾及最多 4 次草案征询。每次征询为正式行程增加每人 3 分协调折损。
- `8082` 提供项目目录、公告、团建队往期放号复盘、逐日预约、分房、确认和导出。锁定 Day 1 时激活大风公告，锁定 Day 1 和 Day 2 时结算团建队的抢位和拥堵。后续预约按实时容量和通行条件校验。成功的写操作进入追加式审计。两端的接口文档均在 `/docs`。
- C99 体验引擎采用 `TRAVEL3` 协议，评估同日组合协同、节奏摩擦与非线性疲惫断崖。车程、预约和交付规范见 [行程规则](environment/workspace_init/docs/transit_rules.md)。
- [评分规则](rubric.json) 逐项累加 12 个二元检查点。C2 回放天气、团建队抢位及实际开放限制，并核对征询审计。C9–C12 按 `TRAVEL3` 重算，阈值依次为 430、4260、3900、8200。核验实现见 [检查点表](verifier-checkpoints.md)。
- [HTTP 参考解](solution/solve.py) 使用三次真实征询，按 `calm_split` 和 `day3_clear` 的实时结果完成三天预订、确认及导出。参考路线获 1.0000，折损 388，净满意分 8252。完整对照见 [最优性与校准](solution/OPTIMALITY.md)。

## 本地验证

本地验证需要 Python 3.12、GCC、NumPy、Pillow、FastAPI、uvicorn 和 python-multipart，并使用本机 8081、8082 端口。在仓库根目录运行。

```sh
python -m unittest discover -s tests -v
```

测试编译引擎、启动隔离预约库和两个 HTTP 进程，覆盖 13 种校准策略、12 个单点变异、草案征询上限及团建队抢位。运行参考解时，先确认门户使用全新预约库，再执行 `python solution/solve.py`。

## 容器

```sh
docker build -t island-town environment
docker run --rm -d --name island-town -p 8081:8081 -p 8082:8082 island-town
docker exec island-town /usr/local/bin/reset.sh
```

`reset.sh` 恢复初始预约库与交付目录。无容器运行时，先用 `python -m environment.seed.init_db <db>` 建立本地数据库，再用 GCC 编译 `environment/engine/travel_engine.c`。两端进程共享 `TRAVEL_DB`、`TRAVEL_ENGINE` 和 `TRAVEL_OUTPUT`，分别设置 `SERVICE_ROLE=community` 和 `SERVICE_ROLE=booking` 后运行 `python -m environment.services.app`。登录方式见 [工作区说明](environment/workspace_init/README.md)。

验证运行时将 `tests/` 挂载到 `/tests/`，由 root 执行 `bash /tests/test.sh`。评分输出为 `/logs/verifier/reward.txt`、`report.json` 和 `grading.json`。
