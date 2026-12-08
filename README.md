# Task #8 · 高校转专业与双学位选课

`tasks/campus-course-enrollment` v0.1.0。浏览器入口为 8081 评课社区、8082 选课大厅和 8083 学分自审。场景工作区说明见 [workspace README](environment/workspace_init/README.md)。

## 构建与核查

```sh
docker build -t campus-course-enrollment environment
docker run --rm -p 8081:8081 -p 8082:8082 -p 8083:8083 campus-course-enrollment
```

```sh
python -m pip install fastapi==0.115.12 uvicorn==0.34.3 pydantic==2.12.0 numpy
python -m unittest discover -s tests -v
```

测试需要 GCC，并为三服务集成测试使用本地端口 8081–8083。Harbor 入口为 `tests/test.sh`。成绩写入 `/logs/verifier/reward.txt`，独立检查与回放数据见同目录 `report.json`。容器内的 `reset.sh` 将课表、操作日志和导出恢复至干净状态。

[核查维度](verifier-checkpoints.md) · [校准与最优性](solution/OPTIMALITY.md)
