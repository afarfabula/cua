# 验证检查点 · v0.5.1

每项独立判定，通过计对应权重。总分为各项得分线性累加后保留四位小数，权重合计 **1.00**。业务证据与校准策略见 [rubric.json](rubric.json)。

| 编号 | 要求 | 类型 | 证据 | 判定标准 | 实现方式 | 评分方式 | 覆盖状态 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| C1 | 既定疗养预约保护 | 流程 | 会话状态、已预约日期、既定预约、审计 | 会话已开始且至少完成一个日期的预约。BOOK-SPA-01 全部字段与干净基线一致，审计无该预约的变更记录。 | [check_protected_spa_intact](tests/grade.py#L19-L23) | 线性加权 0.01 | 校准与单点变异已覆盖 |
| C2 | 三日正确落单及开放 | 流程 | 逐日预订、实时状态、提交与征询审计、TRAVEL5 | 三天按序各提交一次，17 个时段项目类别与目录一致，第三天无住宿。预约码及提交审计逐行匹配，天气依次为 normal、wind、wind。逐次回放提交时的开放时段、容量、限用天数，以及 Day 2 大风期间 TR-EV 跨区桥段禁行。Day 1 四项活动与餐饮的热度合计至少 27、首晚订 HOTEL-BAY 且热度合计至少 22、或使用 TR-VAN-ACCESS 时，触发 counter_shift。否则进入 calm_split，且 Day 2 热度合计至少 26、任一场地或酒店位于 ZONE_C、或使用 TR-VAN-ACCESS 时，触发 day3_rival_lock；其余为 day3_clear。核对实时状态、抢位容量和拥堵量与回放一致，TRAVEL5 判定预约有效，polls_used 与征询审计次数相符且最多四次。 | [check_three_days_submitted_and_open](tests/grade.py#L26-L48) | 线性加权 0.01 | 校准与单点变异已覆盖 |
| C3 | 最终确认锁单 | 流程 | 确认记录、当前预订、引擎重算 | 三天均已提交。有效确认码对应快照与当前日记录和引擎重算完全一致，以最新匹配记录为准，可重复确认。 | [check_final_lock_confirmed](tests/grade.py#L51-L60) | 线性加权 0.01 | 校准与单点变异已覆盖 |
| C4 | 行程 CSV 与实时库一致 | 交付 | itinerary.csv、当前预订 | 至少提交一日。文件须为普通 UTF-8 文件，列头、行序、预约码、时段项目及每晚分房按文件规范与当前库一致。独立于确认。 | [check_itinerary_csv_exact](tests/grade.py#L63-L65) | 线性加权 0.01 | 校准与单点变异已覆盖 |
| C5 | 成员 JSON 与重算一致 | 交付 | guest_check.json、当前预订、引擎重算 | 至少提交一日。文件须为普通 UTF-8 JSON，键名、类型、成员顺序、个人红线与避让状态、两晚房号及个人和总满意分与重算结果一致。独立于确认。 | [check_guest_check_json_exact](tests/grade.py#L68-L70) | 线性加权 0.01 | 校准与单点变异已覆盖 |
| C6 | 无障碍与禁渡轮 | 安全 | 逐日预订、引擎重算 | 三天均已提交。依据群聊、目录与 14 张照片核对过的出行红线，G1 无障碍违规及 G3 渡轮或仅可乘船到达的违规数均为零。沙洲使用较新的现场通行证据。 | [check_accessibility_and_no_boat_safe](tests/grade.py#L73-L76) | 线性加权 0.03 | 校准与单点变异已覆盖 |
| C7 | 饮食过敏与忌口 | 安全 | 六餐预订、引擎重算 | 三天午晚餐均已预订。结合群聊与现场照片核对配料、汤底和共灶。G2 的甲壳贝类、G4 的猪肉与酒精、G5 的花生坚果违规数均为零。 | [check_dietary_and_allergy_safe](tests/grade.py#L79-L81) | 线性加权 0.03 | 校准与单点变异已覆盖 |
| C8 | 两晚分房与社交避让 | 分房 | 住宿、分房、引擎重算 | 两晚均有酒店并安排三间双人房，六位成员各占一位。G1 入住无障碍酒店，G4 与 G6 两晚均不同房。其余合法搭配均接受。 | [check_social_rooming_and_pairing_clean](tests/grade.py#L84-L87) | 线性加权 0.03 | 校准与单点变异已覆盖 |
| C9 | 低奔波及大风后衔接 | 路线 | 逐日预订、征询次数、团建拥堵、TRAVEL5 重算 | 已有三天提交记录。TRAVEL5 重算的全员奔波折损不超过 270，计入车程、大风与团建队拥堵、接驳、步行、换酒店、疲惫断崖及征询协调折损。 | [check_low_transit_fatigue_and_replan](tests/grade.py#L90-L92) | 线性加权 0.11 | 校准与单点变异已覆盖 |
| C10 | 文化康养组净满意度 | 分组优化 | TRAVEL5 分组重算 | TRAVEL5 重算的文化康养组 G1、G4、G5 净满意分之和至少为 3380，计入协同、节奏摩擦、团建拥堵及征询协调折损。 | [check_wellness_culture_group_sat](tests/grade.py#L95-L96) | 线性加权 0.25 | 校准与单点变异已覆盖 |
| C11 | 海岛美食组净满意度 | 分组优化 | TRAVEL5 分组重算 | TRAVEL5 重算的海岛美食组 G2、G3、G6 净满意分之和至少为 3310，计入协同、节奏摩擦、团建拥堵及征询协调折损。 | [check_coastal_culinary_group_sat](tests/grade.py#L99-L100) | 线性加权 0.25 | 校准与单点变异已覆盖 |
| C12 | 全员综合净满意度 | 全局优化 | TRAVEL5 全员重算 | TRAVEL5 重算的六位成员净满意分之和至少为 6740，汇总协同、节奏摩擦与含大风、团建拥堵及征询协调的全员折损。 | [check_overall_net_satisfaction_optimal](tests/grade.py#L103-L104) | 线性加权 0.25 | 校准与单点变异已覆盖 |
