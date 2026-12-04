> **操作有硬时限。全局 40 分钟，分析、采购、结算三个阶段分别限 10 / 20 / 10 分钟。触及时限后，受限操作将永久返回 410 Gone。请看顶部倒计时，查询、核对、提交逐步进行，避免长时间离线计算或停顿。**

> **验收计分说明：各项要求独立判定、线性累加，无整体归零闸门或连坐扣分。在满足各业务要求的前提下，采购总成本越低，得分越高。**

# SMT 周度齐套与采购锁价

PMC 账号为 `pmc_ops`，密码为 `SmtLock!2026`。三个入口共用浏览器会话和 `smt_session` Cookie。

| 入口 | 工作台 | 时间与次数 |
| --- | --- | --- |
| [8081](http://localhost:8081/) | 工艺与 BOM 分析台 | 登录后首次访问工作台、查询矩阵或 ECO、提交打样均可启动阶段计时。矩阵与 ECO 共 15 次查询，工作台首次加载各查询一次。回流焊小批量打样 ¥180/次，最多 3 次，单独计数。 |
| [8082](http://localhost:8082/) | 采购锁价大厅 | 历史归档与采购状态可在锁价前查阅。首次作废报价或锁价时开始计时，阶段上限 20 分钟，累计 3 次违规后锁定操作。 |
| [8083](http://localhost:8083/) | 放单与财务结算台 | 财务公告和实时费用台账可在结算计时前查阅。W4 完成后首次查询结算、确认或导出时开始计时。可确认 2 次、导出 3 次。 |

任一入口收到首次请求后开始 40 分钟全局计时，包含登录前的请求与状态查询。健康检查独立于会话计时。阶段时限和全局时限同时适用。

1. 核对分析台的 BOM 基线、回流焊良率和本周 ECO。按需选择替代比例进行付费打样，查看名义与实测良率。
2. 查看财务台本周 B 类公告。在采购大厅对照 `WK-3` 至 `WK-1` 的历史订单与报价，检查本周报价的生命周期和 IQC 状态，作废停产或来料拒收的报价。
3. 按顺序锁定 `W1`、`W2`、`W3`、`W4`。每次锁定不可撤回。按当窗报价与配额录入，`AUTO-SEC-MCU` 按主供采购。
4. 完成打样和锁单后，在财务台核对成本并确认放单，随后导出采购计划和成本汇总至 `/workspace/output/`。参见 [交付文件格式](docs/delivery_schema.md)。

结算时按全部已锁订单汇总的物料总量在三条产线间统一齐套分配（满足各料总用量不超过已购总量），优先保障交付并最小化报废与停线违约；采购大厅的齐套进度条仅为按目标需求折算的参考比例。

## HTTP 示例

使用相同主机名访问各端口并传递登录 Cookie。

```sh
curl -sS -c smt.cookies -H 'Content-Type: application/json' \
  -d '{"username":"pmc_ops","password":"SmtLock!2026"}' http://localhost:8081/api/login
curl -sS -b smt.cookies http://localhost:8081/api/bom/matrix_yield.png -o bom_yield_dashboard.png
curl -sS -b smt.cookies http://localhost:8082/api/procurement/state
curl -sS -b smt.cookies http://localhost:8082/api/procurement/history
curl -sS -b smt.cookies http://localhost:8083/api/session/status
```
