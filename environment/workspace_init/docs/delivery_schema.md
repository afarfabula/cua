# 交付数据格式

`/workspace/output/corridor_claims.csv`：seq、corridor_id、owner、deposit_cny、captured，按认领顺序记录我方及竞对的新增通道。captured 为本次交付的街区编号。

`/workspace/output/franchise_summary.json`：revision 为最终认领记录数，net_profit_cny 为我方街区季度抽佣减我方通道保证金，our_blocks 为我方独家配送街区编号列表。须先完成全部认领并确认协议，再导出。
