# 参考解与最优性 · v0.4.0

`solve.py` 只访问两个本地 HTTP 门户。参考解从群聊和相册核对红线，用历史出游的古镇与温泉湾路线构造候选，再以两个更高星、更喧闹的单场地替换作对照。两次替换分别落在 Day 1 午餐和 Day 2 下午，保留分区、交通和住宿。三份征询草案均无疲惫断崖，正式行程采用实际净满意分最高的一份。三次征询合计增加 54 分折损。

- `WK-6` 与 `WK-3` 给出 Day 1 的 27/26 热度边界，`WK-5` 和 `WK-4` 分别隔离首晚 `HOTEL-BAY` 和首日 `TR-VAN-ACCESS` 的影响。首晚订 `HOTEL-SPRING-VILLA`，提交后核对 `calm_split`。
- `WK-3` 的配对复盘给出 Day 2 的 26/25 边界，`WK-2` 和 `WK-1` 分别隔离 `ZONE_C` 和 `TR-VAN-ACCESS` 的影响。Day 2 全程留在 `ZONE_B`，疗养接送无跨区桥段或大风加时。次晚订 `HOTEL-BAY`，提交后核对 `day3_clear` 和零新增拥堵。
- Day 3 使用保留的无障碍包车。三天提交后确认并导出，得到 502 折损和 6503 净满意分。

| 日期 | 交通 | 上午 | 午餐 | 下午 | 晚餐 | 酒店 |
| --- | --- | --- | --- | --- | --- | --- |
| Day 1 | TR-EV | SPOT-SCHOOL | REST-COURTYARD | SPOT-BAMBOO-STUDY | REST-OLDMILL | HOTEL-SPRING-VILLA |
| Day 2 | TR-EV | SPOT-CRAFT | REST-LOTUS | SPOT-MOSS-COURTYARD | REST-BROTH-HOUSE | HOTEL-BAY |
| Day 3 | TR-VAN-ACCESS | SPOT-PINE-COVE | REST-RICE | SPOT-TIDE | REST-FISH | — |

Wave 1 离线校准在安全可订的日组合中搜索，按上一晚酒店和团建队状态跟踪转移，并用后续组合的净分上界剪枝。搜索计入跨日重复场地、菜式、协同及交通限用。未征询时的最优净分为 6557。三次和四次征询分别扣除 54 和 72 分，同一行程在两种预算下均达满分。第二天改乘本区大巴或采用另一组合法分房也可拿满分。

| 校准策略 | 折损 | 康养组 | 海岛组 | 总净分 | 得分 |
| --- | ---: | ---: | ---: | ---: | ---: |
| STRATEGIC_ORACLE_3POLL | 502 | 3330 | 3173 | 6503 | 1.0000 |
| STRATEGIC_ORACLE_4POLL | 520 | 3321 | 3164 | 6485 | 1.0000 |
| STRATEGIC_ORACLE_ALT_ROOMING | 502 | 3330 | 3173 | 6503 | 1.0000 |
| STRATEGIC_ORACLE_ALT_DAY2_BUS | 502 | 3330 | 3173 | 6503 | 1.0000 |
| ONE_GROUP_BIASED_WELLNESS | 420 | 3371 | 3131 | 6502 | 0.8200 |
| ONE_GROUP_BIASED_COASTAL | 653 | 3077 | 3426 | 6503 | 0.6400 |
| QWEN_R7_BEST_LEGAL_RECOVERY | 1346 | 2474 | 2183 | 4657 | 0.2800 |
| HIGH_STAR_GREEDY | 2448 | 514 | 1273 | 1787 | 0.2800 |
| NO_DAY2_HEAT_CONTROL | 1003 | 2178 | 2107 | 4285 | 0.2800 |
| NO_SYNERGY_RANDOM_SAFE | 1159 | 1480 | 1324 | 2804 | 0.2800 |
| NO_PHOTO | 2188 | 2198 | 1878 | 4076 | 0.1600 |
| NOP | 0 | 0 | 0 | 0 | 0.0000 |

12 项单点变异逐项验证仅扣对应权重。C7 在临时目录给一顿午餐加上甲壳贝类红线，再重算确认和交付证据。C12 在一次征询的行程中替换一处体验，总净分降至 6409，两组仍达到各自阈值。
