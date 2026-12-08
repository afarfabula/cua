# 导出文件格式

8083 的核验记录对应当时课表与净分等核查数据。两轮完成后可重复核验；请在最终状态完成核验与两项导出。导出分别保存到固定路径，一轮提交后也可生成阶段性文件。文件为常规 UTF-8 文件。

## `/workspace/output/course_enrollment.csv`

表头按下列顺序。每个实际保留的班次占一行，按 `student_id` 和 `section_id` 升序排列。

```csv
student_id,section_id,course_code,title,category,credits,time_slot,building,status,round_added
```

| `status` | `round_added` | 含义 |
| --- | --- | --- |
| `LOCKED_REQUIRED` | 0 | 教务统一锁定 |
| `LOCKED_R1` | 1 | 一轮保留并锁定 |
| `ENROLLED_R2` | 2 | 二轮补入 |

## `/workspace/output/credit_audit.json`

- `schema_version` 为 `"1.0"`。另含已提交的 `round_committed`、当期 `lottery_branch`、`schedule`（按学生列出实际班号）及 `metrics`。
- `metrics.students` 按 `S1`、`S2`、`S3` 记录课程数 `course_count`、分项及总学分 `credits`、撞课数 `time_conflicts`、训练冲突数 `training_conflicts`、全英文闭卷数 `english_closed_book`、缺先修的课程数 `missing_prerequisites`、整天空闲数 `free_days`、南北赶课超时数 `cross_campus_rush_violations`、赶课折损 `transit_penalty` 及净分 `net`。
- `metrics` 另有 `roommate_lab_match`、`total_net`、`transit_penalty`、`cross_campus_rush_violations`、`lottery_disruption`、`transit_with_disruption` 及 `probes_used`。
