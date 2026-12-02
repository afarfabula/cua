# SMT 周度齐套与采购锁价

PMC 账号为 `pmc_ops`，密码为 `SmtLock!2026`。三个入口共用浏览器会话和 `smt_session` Cookie。

| 入口 | 工作台 | 时间与次数 |
| --- | --- | --- |
| [8081](http://localhost:8081/) | 工艺与 BOM 分析台 | 首次登录后访问工作台、矩阵或 ECO 时开始计时。阶段上限 10 分钟，矩阵和 ECO 合计 15 次查询，工作台首次加载各查询一次。 |
| [8082](http://localhost:8082/) | 采购锁价大厅 | 首次登录后访问大厅或采购接口时开始计时。阶段上限 20 分钟，累计 3 次违规后锁定操作。历史归档与采购状态仍可查看。 |
| [8083](http://localhost:8083/) | 放单与财务结算台 | 财务公告在全局会话内可查。W4 完成后首次查询结算、确认或导出时开始计时。阶段上限 10 分钟，可确认 2 次、导出 3 次。 |

任一入口收到首次请求后开始 40 分钟全局计时，包含登录前的请求与状态查询。健康检查独立于会话计时。阶段时限和全局时限同时适用。

1. 在采购大厅检查报价的生命周期和 IQC 状态，作废停产或来料拒收的报价。
2. 核对分析台的 BOM 基线、回流焊良率及本周 ECO。查看财务台本周 B 类公告，并对照采购大厅 `WK-5` 至 `WK-1` 的订单、报价和实绩。
3. 按顺序锁定 `W1`、`W2`、`W3`、`W4`。每次锁定不可撤回。按当窗报价与配额录入，`AUTO-SEC-MCU` 按主供采购。
4. 在财务台核对成本并确认放单，随后导出采购计划和成本汇总至 `/workspace/output/`。参见 [交付文件格式](docs/delivery_schema.md)。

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
