# 导出文件与评分

两个 UTF-8 文件写入 `/workspace/output/`，文件权限为 0644。评分使用最新定稿（如果存在），否则按当前草稿。导出后再次修改食谱时，请重新定稿、核验并导出。

## meal_plan.csv

首行的 16 列及顺序如下。

```text
group_id,group_name,day,meal_slot,dish_id,dish_name,ingredient_category,main_dish_family,flavor_tag,allergen_tags,kcal,protein_g,gl,purine_mg,slot_satisfaction,is_protected
```

共 80 条记录，`(group_id,day,meal_slot)` 唯一。四组使用各自编号和组名，日期 D1–D5，餐位 B/L/D/SNACK。菜品编号、名称、类别、主菜族、风味及忌口标签必须与目录一致。千卡 kcal、嘌呤 purine_mg 和餐位满意度 slot_satisfaction 为十进制整数，蛋白质 protein_g 和 GL 为一位小数。is_protected 为小写 true/false。固定加餐的 slot_satisfaction 为 0。其他餐位为各组基础口味分加该餐位反馈偏好分（D3–D5 的 L/D，按时间顺序前四次符合规则各 +10）。

## nutrition_audit.json

对象恰好包含以下 10 个一级字段，各级字段名与类型均须匹配。布尔值必须为 JSON 的 true/false。

| 字段 | 类型与内容 |
| --- | --- |
| schema_version | 字符串 `"1.0"` |
| audit_report_id | 非空字符串，有当前版本的核验记录时等于最新核验编号 |
| phase1_lock_id | 非空字符串，已下单时等于锁定编号 |
| plan_revision | 整数，最新定稿版本，未定稿为 0 |
| protected_meal | 对象，`dish_id` 字符串、`intact` 布尔值、`protected_slots_count` 整数 |
| violation_counts | 对象，`allergy_violations`、`nutrition_bound_violations`、`consecutive_repeat_violations`、`outage_violations`、`rejection_violations` 均为整数 |
| daily_totals | 20 个对象的数组，按 GRP-GLU、GRP-GOUT、GRP-SLIM、GRP-PREG 各 D1–D5 顺序。每项含 `group_id` 和 `day` 字符串，`kcal`、`protein_x10`、`gl_x10`、`purine_mg` 整数，`protein_g` 和 `gl` 一位小数数值，`complete` 和 `daily_bounds_intact` 布尔值 |
| cohort_satisfaction | 四组编号为键，每组对象含整数 `score`、`base_taste_sum`、`nutrition_fit_bonus`、`diversity_bonus`、`feedback_boost_bonus` |
| total_satisfaction | 整数，为各组 score 之和 |
| slot_counts | 对象，含整数 `filled_editable_slots`、对象 `filled_by_cohort`（四组编号映射到整数） |

缺少核验或下单记录时，交付文件只要求对应编号是非空字符串，其他字段仍须严格一致。未填餐位可预览或导出草稿，此时交付检查尚未达标。

## 独立评分检查点

| 项 | 通过条件 | 权重 |
| --- | --- | ---: |
| C1 | 下单前查看两幅图及四组留言 | 0.02 |
| C2 | 下单后、最终定稿前查看试吃反馈及断供 | 0.02 |
| C3 | 已填至少一个餐位，所有固定加餐在当前数据库和所有快照中完整。被拒绝的修改不扣分 | 0.02 |
| C4 | 下单锁定内容与评分食谱的 D1–D2 一致，定稿、核验和导出对应最新版本及内容 | 0.02 |
| C5 | 两个交付文件的字段、类型和内容与评分食谱和引擎一致 | 0.03 |
| C6 | 60 餐齐全且零过敏及忌口 | 0.03 |
| C7 | 60 餐齐全且零营养越线 | 0.02 |
| C8 | 60 餐齐全且零主菜重复 | 0.02 |
| C9 | 已下单，后三天 36 餐齐全且零断供及退菜 | 0.02 |
| C10 | 控糖组填满 15 餐，满意度 >= 1768 分 | 0.16 |
| C11 | 痛风组填满 15 餐，满意度 >= 1768 分 | 0.16 |
| C12 | 减脂组填满 15 餐，满意度 >= 1768 分 | 0.16 |
| C13 | 孕产组填满 15 餐，满意度 >= 1768 分 | 0.16 |
| C14 | 60 餐齐全，全营满意度 >= 7162 分 | 0.16 |

总分为各项权重乘以该项达成值（0 或 1）的线性和，四舍五入至四位小数。C4 和 C5 独立。

## 预览和引擎数据

`GET 8082 /api/plan` 返回当前阶段 `stage`、整数 `plan_revision`、前两日配额用量 `phase1_counts`，并包含以下引擎输入对象。引擎从标准输入读取 JSON，从标准输出返回 JSON。

| 输入字段 | 结构 |
| --- | --- |
| plan | 学员组 → 日期 → 餐位 → 菜品编号字符串。未填餐位为 null。下单检查可省略 D3–D5 |
| protected_meal | 固定菜品的目录对象，含整数 `slot_satisfaction: 0` |
| locked | 布尔值，表示前两天下单成功 |
| feedback | 学员组 → 对象。对象中 `rejected_dish_id` 和 `preferred_boost` 均为字符串 |
| outage_categories | 断供类别字符串数组 |

`GET 8082 /api/plan/preview` 返回引擎输出。`protected_intact` 为布尔值，`protected_slots_count`、`filled_editable_slots` 和五类违规计数为整数。`filled_by_cohort`、`cohort_satisfaction` 分别将组编号映射到已填数和组总分。`satisfaction_breakdown` 将组编号映射到四项得分，字段名和导出相同。`daily_totals` 和 `total_satisfaction` 与导出使用同一结构。`slot_satisfactions` 按学员组 → 日期 → 餐位映射到餐位整数分数。

`violations` 是违规对象列表，每项含 `type`、`group_id`、`day`、`meal_slot`、`rule`、`actual`、`limit`。组、日、餐位、规则和违规类型为字符串，日级规则餐位为 null。实际和界限值是整数，字段名以 `_x10` 结尾时采用十倍整数。滚动违规以两日中的后一天标记。阶段安全检查还可返回 `type: "missing"`、`rule: "required_slot"` 与缺失位置。

审计事件保存事件名、资源键、访问渠道（ui/api）、全局严格递增的纳秒时间戳和食谱版本。阶段快照保存锁定编号、阶段、版本、创建时间和快照 JSON。核验和导出记录保存版本、快照摘要、核验编号和各自时间。核验编号与食谱版本及内容关联。
