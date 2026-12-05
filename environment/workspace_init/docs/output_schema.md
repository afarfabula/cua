# 交付文件格式

文件放入 `/workspace/output/`，使用 UTF-8 编码并保存为普通文件。预约网的导出功能会按此格式生成当前行程和成员核对表。更新预约后可再次导出。

## itinerary.csv

列头严格按此顺序排列。

```csv
day,reservation_code,transport,am_spot,lunch,pm_spot,dinner,hotel,rooms
```

- 每个已提交日期一行，按数字日期升序排列。完成版依次包括 `1`、`2`、`3`。
- `reservation_code` 直接使用该日提交返回的预约码，形如 `BK-D1-0123456789AB`，中间日期与当前行一致，后缀为十二个大写十六进制字符。
- `transport`、`am_spot`、`lunch`、`pm_spot`、`dinner`、`hotel` 写项目目录 ID，分别表示当日交通、上午体验、午餐、下午体验、晚餐与住宿。
- 前两天 `rooms` 单元格内是按提交顺序保存的三组双人房成员 ID，例如 `[["G1","G2"],["G3","G4"],["G5","G6"]]`。房间编号按数组位置从 1 起算。请用标准 CSV 引号规则包住包含逗号与双引号的单元格。
- 第三天 `hotel` 与 `rooms` 留空。

## guest_check.json

顶层对象含 `guests` 和 `total_net`。键名与下表一致，JSON 对象的键顺序任意，键名不得重复。

| 字段 | 类型 | 内容 |
| --- | --- | --- |
| `guests` | 对象数组 | 六位成员，按 G1 至 G6 顺序 |
| `guests[].id` | 字符串 | 成员 ID |
| `guests[].personal_redline_ok` | 布尔值 | 当前行程是否避开该成员自己的出行与饮食红线 |
| `guests[].pairing_ok` | 布尔值 | 两晚的已登记分房是否符合该成员的社交避让约定 |
| `guests[].rooms` | 长度为 2 的数组 | 两晚房间编号，按日期顺序。每个元素是从 1 起算的整数，尚未安排时为 `null` |
| `guests[].preference` | 整数 | 按体验规则计算的个人偏好总分 |
| `guests[].fatigue` | 整数 | 个人奔波折损 |
| `guests[].net` | 整数 | 个人净满意分，等于 `preference - fatigue` |
| `total_net` | 整数 | 六个 `net` 的和 |
