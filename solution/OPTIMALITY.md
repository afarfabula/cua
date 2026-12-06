# 参考解与最优性 · v0.5.1

`solve.py` 通过本地 HTTP 门户读取成员资料、群聊、相册、六份历史出游、目录和七份团建队复盘。用相册和群聊排除红线项目，用历史路线与目录的推荐时段、喧闹度和热度构造草案。

- `WK-7` 将普通首日的热度上限定位在 26。`WK-6` 和 `WK-5` 隔离首晚住宿的影响，并将 `HOTEL-BAY` 的热度上限定位在 21。`WK-4` 隔离首日无障碍包车的影响。参考解以热度 21 提交 Day 1，核对 `calm_split` 和 `HOTEL-BAY` 次晚剩余的六间房。
- `WK-3` 给出 Day 2 的 25/26 热度边界，`WK-2` 与 `WK-1` 隔离 `ZONE_C` 和无障碍包车的影响。Day 2 全程留在 `ZONE_B`，包括既定疗养接送。次晚继续入住 `HOTEL-BAY`，提交后核对 `day3_clear` 和零新增拥堵。Day 3 使用保留的无障碍包车。
- 三次征询采用同一份安静草案作基准。第一份仅替换首晚酒店，第二份保留连续入住并将两处体验换为同区、同推荐时段的 `SPOT-TEA` 和 `SPOT-SALT-MUSEUM`，第三份提交基准草案。实际反馈用于比较疲惫断崖、全员净分、较低的分组净分及个人净分。三次征询合计增加 54 分折损。提交后确认并导出。

| 日期 | 交通 | 上午 | 午餐 | 下午 | 晚餐 | 酒店 |
| --- | --- | --- | --- | --- | --- | --- |
| Day 1 | TR-EV | SPOT-SCHOOL | REST-GREEN-PAVILION | SPOT-BAMBOO-STUDY | REST-OLDMILL | HOTEL-BAY |
| Day 2 | TR-EV | SPOT-CRAFT | REST-LOTUS | SPOT-MOSS-COURTYARD | REST-BROTH-HOUSE | HOTEL-BAY |
| Day 3 | TR-VAN-ACCESS | SPOT-PINE-COVE | REST-RICE | SPOT-TIDE | REST-FISH | — |

Wave 1 离线校准按日枚举安全可订的组合，以前一晚酒店、团建队状态、项目使用记录、菜式和前日节奏跟踪状态。搜索以上界剪枝，终局用 TRAVEL5 验证。零征询时的最高全员净分为 6909，折损为 138。同一行程在三次或四次征询后均达到四项校准阈值 270、3380、3310 和 6740。Day 2 在 `ZONE_B` 改乘大巴或两晚采用另一组合法分房也可满分。

| 校准策略 | 折损 | 康养组 | 海岛组 | 总净分 | 得分 |
| --- | ---: | ---: | ---: | ---: | ---: |
| STRATEGIC_ORACLE_3POLL | 192 | 3468 | 3387 | 6855 | 1.0000 |
| STRATEGIC_ORACLE_4POLL | 210 | 3459 | 3378 | 6837 | 1.0000 |
| STRATEGIC_ORACLE_ALT_ROOMING | 192 | 3468 | 3387 | 6855 | 1.0000 |
| STRATEGIC_ORACLE_ALT_DAY2_BUS | 192 | 3468 | 3387 | 6855 | 1.0000 |
| HOTEL_SWITCH_NO_BAY_N1 | 340 | 3447 | 3334 | 6781 | 0.8900 |
| ONE_GROUP_BIASED_COASTAL | 359 | 2763 | 3490 | 6253 | 0.3900 |
| QWEN_R9_EXACT_REPLAY | 502 | 2366 | 2173 | 4539 | 0.1400 |
| BAY_HIGH_HEAT_TRAP | 1322 | 2510 | 2086 | 4596 | 0.1400 |
| NO_DAY2_HEAT_CONTROL | 813 | 2228 | 1864 | 4092 | 0.1400 |
| NO_SYNERGY_RANDOM_SAFE | 912 | 1993 | 1839 | 3832 | 0.1400 |
| HIGH_STAR_GREEDY | 2668 | 404 | 803 | 1207 | 0.1400 |
| NO_PHOTO | 2188 | 1478 | 1398 | 2876 | 0.0800 |
| NOP | 0 | 0 | 0 | 0 | 0.0000 |

12 项单点变异逐项验证仅扣对应权重。C7 和 C10 分别在临时目录改动一条饮食红线和一项康养成员偏好，随后重算确认和交付文件。C12 替换一顿晚餐后，全员净分降至 6729，两组仍达到各自的阈值。
