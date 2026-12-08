# 心脑代谢专病门诊排班

## 服务入口

| 服务 | 网页入口 | REST 资源 |
| --- | --- | --- |
| 医患服务与交班台 | `http://127.0.0.1:8081` | `GET /api/desk/complaints`、`GET /api/desk/handover`、`GET /api/desk/history`、`GET /api/desk/sms-logs`、`GET /api/desk/inbox` |
| HIS 排班日历 | `http://127.0.0.1:8082` | `GET /api/his/catalog`、`GET /api/his/schedule`、`POST /api/his/simulate`、`POST /api/his/wave1/push`、`POST /api/his/wave2/submit` |
| 医务核验与备案台 | `http://127.0.0.1:8083` | `GET /api/audit/status`、`POST /api/audit/verify`、`POST /api/audit/export` |

## 两轮工作流程

1. 阅读投诉、交班备注、诊室巡检实拍、历史结算和短信复盘。核对行动不便组所需的候诊通行条件以及交班中注明的检查限制。历史台账列出当周全部登记组及当周的半日预算。
2. 在排班日历为 P01、P02、P07、P08、P13、P14 落位并推送第一轮短信。推送不可撤回。VIP-CARDIO-01 永久锁定在 D1_AM，固定占用一个组位及 45 分钟。每个半日的组位上限以号池为准。
3. 在交班台处理所有短信工单。`POST /api/desk/inbox/{ticket_id}/resolve` 接收 `action`。改约工单可选择 `APPROVE_SWAP` 或 `KEEP_FIXED`，候补释放工单用 `CLAIM_RELEASE` 认领，退号通知用 `ACKNOWLEDGE` 确认。以工单和 HIS 更新后的可用组位为准。
4. 提交全部 18 个患者组。已发短信的号位继续有效，获批改约的组可以换专家或时段。排班提交请求的 `assignments` 是患者组号到时段号的映射，如 `{"P01":"D1_AM"}`。
5. 到核验台核验备案并导出两份文件。核验可以重试。导出的文件保存在 `/workspace/output/`。

全周可运行至多 4 次排班预检，每次产生小额运营成本。预检请求使用 `assignments` 提供全部排班，可用 `wave1_assignments` 指定计划中首轮发短信的时段，并用 `ticket_actions` 模拟工单选择。预检与提交分别操作。

## 履约与运营

- 各专病方向对专家接诊风格的偏好不同。专业特点与患者诉求错配会降低履约收益。
- 周转速度和候补释放会影响半日可用分钟。超时越长，额外候诊损失增加得越快，候诊敏感组受影响更大。
- 跨科共病配对由两位达到协作准备要求的专家在同一半日分别接诊，可产生 MDT 协作收益。
- 同科首诊与随访可由不同专家按上午首诊、下午随访衔接。全日接诊组数过多会增加下午疲劳退号折损。
- 第一轮短信按固定规则触发退号、改约和候补释放工单。历史短信复盘记录了触发条件及工单处理效果。

## 导出格式

两个文件均使用 UTF-8 与 LF 换行。

`/workspace/output/triage_schedule.csv` 的字段顺序固定。首行数据是锁定的院内特需会诊，随后为 P01 至 P18，按组号升序。普通组记录为 `SCHEDULED`，经审批换位的首轮组记录为 `RESCHEDULED`。

~~~csv
booking_id,group_name,track,wave,doctor_id,room_no,half_day,cohort_size,consult_mins,status
VIP-CARDIO-01,院内特需会诊固定号,CARDIO,FIXED,D1,308,AM,1,45,LOCKED
~~~

`/workspace/output/clinic_summary.json` 使用以下字段。数值由核验回放生成。

~~~json
{
  "wave1_pushed": true,
  "wave2_submitted": true,
  "probes_used": 0,
  "probe_cost": 0,
  "vip_intact": true,
  "inbox_tickets_resolved": 0,
  "backlash_count": 0,
  "track_net_revenue": {"CARDIO": 0, "NEURO": 0, "METAB": 0},
  "overtime_loss": 0,
  "cancel_loss": 0,
  "total_net_revenue": 0,
  "hard_checks": {
    "capacity_ok": true,
    "visual_crowding_ok": true,
    "handover_rules_ok": true
  }
}
~~~

## 核验方法

12 项检查独立判定并严格线性加总。检查覆盖固定号、两轮短信与工单流程、核验回执、两份导出文件、号池容量与患者组覆盖、诊室通行与交班安全、运营折损控制、三个专病方向的净收益与全周净收益。每一项仅影响该项分数，各项不存在连带扣分、隐藏乘数或整体清零门槛。
