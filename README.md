# 六位老同学周末海岛古镇三日游

任务 `travel-ops/island-town-itinerary`，服务和评分版本均为 `0.7.0`，任务配置规范 `1.3`。

- `8081` 提供六位成员资料、群聊、14 张照片及 11 份单日出游回顾。回顾包含 7 份线性基线、3 份协同样本和 1 份摩擦样本。最多可征询 4 次，返回个人、分组和逐日反馈。每次征询为正式行程增加每人 3 分协调折损。
- `8082` 提供项目目录、公告、团建队往期放号复盘、逐日预约、分房、确认和导出。锁定 Day 1 时激活大风公告，锁定 Day 1 和 Day 2 时结算团建队的抢位和拥堵。后续预约按实时容量和通行条件校验。成功的写操作进入追加式审计。两端的接口文档均在 `/docs`。
- C99 体验引擎采用 `TRAVEL5` 协议，评估项目协同、节奏摩擦、疲惫断崖、跨日疲惫累积与恢复。预约目录包含 54 个项目，并公开场地热度和喧闹度。车程与预约规范见 [行程规则](environment/workspace_init/docs/transit_rules.md)。
- 验证器按 12 个独立检查点线性计分。C1–C5 各占 0.01，C6–C8 各占 0.02，C9 占 0.09，C10 和 C11 各占 0.25，C12 占 0.30。HTTP 参考解从七份团建记录推断首晚住宿与热度的联动规则，征询三份对照草案，两晚连续入住 `HOTEL-BAY`，逐日核对实时状态后确认和导出。三次征询的行程全员折损为 296，净满意分为 6661。详见 [评分规则](rubric.json)、[检查点表](verifier-checkpoints.md) 和 [最优性与校准](solution/OPTIMALITY.md)。

## 本地验证

本地验证需要 Python 3.12、GCC、NumPy、Pillow、FastAPI 和 uvicorn。测试会在 `8081` 和 `8082` 启动隔离的门户进程。在仓库根目录运行。

```sh
python -m unittest discover -s tests -v
```

测试编译 TRAVEL5，验证 21 种策略、12 项独立扣分、历史回顾与逐日反馈、实时抢位、征询上限和参考解用时。要对重置后的门户独立运行参考解，执行 `python solution/solve.py`。

## 容器

```sh
docker build -t island-town environment
docker run --rm -d --name island-town -p 8081:8081 -p 8082:8082 island-town
docker exec island-town /usr/local/bin/reset.sh
```

`reset.sh` 恢复初始预约库与交付目录。无容器运行时，先用 `python -m environment.seed.init_db <db>` 建立本地数据库，再用 GCC 编译 `environment/engine/travel_engine.c`。两端进程共享 `TRAVEL_DB`、`TRAVEL_ENGINE` 和 `TRAVEL_OUTPUT`，分别设置 `SERVICE_ROLE=community` 和 `SERVICE_ROLE=booking` 后运行 `python -m environment.services.app`。登录方式见 [工作区说明](environment/workspace_init/README.md)。

验证运行时将 `tests/` 挂载到 `/tests/`，由 root 执行 `bash /tests/test.sh`。评分输出为 `/logs/verifier/reward.txt`、`report.json` 和 `grading.json`。
