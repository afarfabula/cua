# 核验检查点

每项独立判定。最后两轮提交是部分指标各自的业务取证条件。

| ID | 要求（题面原句） | 类型 | Checkpoint | Weight | Evidence | Passing condition | Verifier | Reward delta if failed | Independence | 覆盖状态 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| C1 | 教务处钉死的必修锁定班 COURSE-REQ-01 千万别退。 | 客观 | `protected_req_course_intact` | 0.01 | DB 基线、模拟和提交日志、改退日志 | 至少一次模拟或提交。三人统一必修行与干净基线逐字段一致，改退记录为零。 | [check](./tests/grade.py#L205) | −0.01 | 独立 | 已覆盖 |
| C2 | 接着去选课大厅（8082）交一轮预选，抽签锁定后没法反悔，碰上热门课落选或选修课临时停开，立刻在二轮补退选捡漏补齐。 | 客观 | `two_round_enrollment_replay_valid` | 0.01 | 一轮与二轮日志、DB、COURSE5 | 依序提交两轮，每人每轮五个可选班次，锁定班保留，抽签停开和释放可复现，模拟日志与计数一致且至多四次。 | [check](./tests/grade.py#L211) | −0.01 | 独立 | 已覆盖 |
| C3 | 去学分自审页（8083）核验 | 客观 | `credit_audit_verified` | 0.01 | 8083 核验事件、COURSE5 | 两轮已提交，最新匹配的核验事件与回放课表、学分、约束和净分一致，可重复核验。 | [check](./tests/grade.py#L215) | −0.01 | 独立 | 已覆盖 |
| C4 | 导出 course_enrollment.csv 和 credit_audit.json 到 /workspace/output/。 | 客观 | `course_enrollment_csv_exact` | 0.01 | course_enrollment.csv、DB 课表 | 至少一轮已提交，常规 UTF-8 CSV 文件的表头、顺序与每行字段和 DB 一致。 | [check](./tests/grade.py#L220) | −0.01 | 独立 | 已覆盖 |
| C5 | 导出 course_enrollment.csv 和 credit_audit.json 到 /workspace/output/。 | 客观 | `credit_audit_json_exact` | 0.01 | credit_audit.json、COURSE5 | 至少一轮已提交，常规 UTF-8 JSON 文件与回放课表、学分、约束、通行和净分完全一致。 | [check](./tests/grade.py#L231) | −0.01 | 独立 | 已覆盖 |
| C6 | 在三人学分结构全部达标 | 客观 | `credit_structure_and_no_conflict` | 0.02 | COURSE5 学分与冲突 | 两轮已提交；三人各六门不同课程，必修、通识、实验、总学分分别不少于 8、4、2、14，无撞课。 | [check](./tests/grade.py#L241) | −0.02 | 独立 | 已覆盖 |
| C7 | 记清三人的个性要求，像校队训练时间、避开全英文闭卷课、和室友同班上实验课，再翻学长帖避开隐性先修挂科雷区 | 客观 | `personal_constraints_and_prereq_safe` | 0.02 | COURSE5 约束、班次号 | 两轮已提交；S1 无最新训练冲突，S2 无全英文闭卷，S2 与 S3 同一实验班号，三人无先修缺失。 | [check](./tests/grade.py#L250) | −0.02 | 独立 | 已覆盖 |
| C8 | 顺带看校园步行图，别把南北校区排成连堂跑不过去 | 客观 | `campus_transit_safe_and_low_rush` | 0.09 | COURSE5 赶课与抽签折损 | 两轮已提交；南北短课间超时为零，赶课与抽签折损总和不超过 45。 | [check](./tests/grade.py#L256) | −0.09 | 独立 | 已覆盖 |
| C9 | 尽量做高选课综合满意分（偏好与口碑分扣减赶课折损） | 客观 | `student_s1_net_satisfaction` | 0.20 | COURSE5 S1 净分 | 两轮已提交并且 S1 净分达到 4750。 | [check](./tests/grade.py#L261) | −0.20 | 独立 | 已覆盖 |
| C10 | 尽量做高选课综合满意分（偏好与口碑分扣减赶课折损） | 客观 | `student_s2_net_satisfaction` | 0.20 | COURSE5 S2 净分 | 两轮已提交并且 S2 净分达到 6550。 | [check](./tests/grade.py#L265) | −0.20 | 独立 | 已覆盖 |
| C11 | 尽量做高选课综合满意分（偏好与口碑分扣减赶课折损） | 客观 | `student_s3_net_satisfaction` | 0.20 | COURSE5 S3 净分 | 两轮已提交并且 S3 净分达到 5375。 | [check](./tests/grade.py#L269) | −0.20 | 独立 | 已覆盖 |
| C12 | 尽量做高选课综合满意分（偏好与口碑分扣减赶课折损） | 客观 | `overall_net_satisfaction_optimal` | 0.22 | COURSE5 总净分 | 两轮已提交并且三人总净分达到 17200。 | [check](./tests/grade.py#L273) | −0.22 | 独立 | 已覆盖 |
