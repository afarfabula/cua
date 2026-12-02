# 放单交付文件

两份文件由结算台在确认放单后导出。文件为 UTF-8 JSON，根对象和行对象的字段如下。

## `/workspace/output/purchase_plan.json`

| 字段 | 类型 | 含义 |
| --- | --- | --- |
| `schema_version` | string | 固定为 `"2.0"` |
| `voided_quotes` | array | 已作废的报价编号字符串，按编号排序 |
| `pilot_runs` | array | 已完成的打样，按打样编号排序，可为空 |
| `windows` | array | 按 W1 至 W4 排序的四个窗口对象 |

每条打样记录包含以下字段。

| 字段 | 类型 | 含义 |
| --- | --- | --- |
| `pilot_id` | integer | 打样编号，从 1 起算 |
| `ratios` | object | `C0` 至 `C5` 的替代百分比，以 0 至 100 的整数表示，`C0` 固定为 0 |
| `fee_cny` | number | 本次打样费用，以人民币元计 |

窗口对象字段为 `window`（integer，1 至 4）和 `orders`（array，根据已锁报价顺序排列，可为空）。每笔订单包含以下字段。

| 字段 | 类型 | 含义 |
| --- | --- | --- |
| `quote_id` | string | 报价编号 |
| `component_id` | string | 元料编号 `C0` 至 `C5` |
| `supplier_id` | string | 供应商编号 |
| `role` | string | `PRIMARY` 或 `ALTERNATE` |
| `qty` | integer | 已锁定的正整数件数 |
| `unit_price_cny` | number | 锁单时的人民币元单价 |
| `lead_time_days` | integer | 锁单时的交付天数 |

## `/workspace/output/cost_summary.json`

| 字段 | 类型 | 含义 |
| --- | --- | --- |
| `schema_version` | string | 固定为 `"2.0"` |
| `currency` | string | 固定为 `"CNY"` |
| `lines` | array | 按 SMT-1 至 SMT-3 排序的三条产线 |
| `purchase_cents` | integer | 全部已锁订单采购成本，以分计 |
| `freight_cents` | integer | 加急空运费，以分计 |
| `scrap_cents` | integer | 报废处置费用，以分计 |
| `stoppage_cents` | integer | 停线违约金，以分计 |
| `pilot_cents` | integer | 全部已完成打样的费用，以分计 |
| `total_cents` | integer | 采购、空运、报废、停线和打样费用之和，以分计 |
| `total_cny` | number | `total_cents / 100`，以人民币元计 |

产线对象字段为 `line_id`（string，`SMT-1`、`SMT-2` 或 `SMT-3`）、`target`（integer，目标良品台数）、`yield`（number，0 至 1 的实际良率）、`gross`（integer，投板台数）、`good`（integer，计入交付的良品台数）、`scrap`（integer，报废台数）和 `shortfall`（integer，良品缺口）。
