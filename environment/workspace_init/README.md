# 赛事广告运营

素材与合规 http://localhost:8081 、排播 http://localhost:8082 、商业财务 http://localhost:8083 。账号 `ad_ops`，密码 `AdOps!2026`。网页工作台与各站 `/docs` API 等效，同一主机的 cookie 跨端口共享。

先作废异常素材，依次保存并锁定 Q1 至 Q4，再确认结算并导出。四节播单含 AUTO-RTB 填补，须满足 `collisions == 0`（同频道相邻含跨赛节衔接，以及跨频道同片位同时播出，均须品类隔离）及 `fatigue == 0`（每品牌累计加权触达 `<= 5.0`，相邻赛节同频道同品牌不得重播）。

净收入四档为 `net >= 6200 CNY`、`net >= 6800 CNY`、`net >= 7100 CNY`、`net >= 7350 CNY`。详见 `/workspace/docs/ad_rules.md` 和 `/workspace/docs/delivery_schema.md`。
