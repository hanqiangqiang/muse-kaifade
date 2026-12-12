# 影子验证并行跑法（2026-12-13 凌晨优化建立，08:00 黄金段生效）
- 只判断、不点按、不重复截图：复用每次 /ocr 已返回的 lines。
- 抽奖脚本每次拿到 ocr 结果后追加一条对比记录：
  ```python
  import sys; sys.path.insert(0, 'windows-bridge'); import shadow
  rec = shadow.compare(room, shadow.judge(d['lines']), main_decision)
  shadow.append_record('windows-bridge/shadow-records-20261213.jsonl', rec)
  ```
  main_decision = 主判断同字段 {has_bag,countdown_s,prize,tap_xy,page_open,joined}。
- 门槛：50–100 间房整体一致率 ≥95%（agreement_stats 的 pass_95）才考虑放手低风险点按；未达标不放手。
- 2026-12-13 01:39 凌晨样本：关注页无福袋 3 条，影子与主判断一致，n=3，pass_95=False（样本不足，非不一致）。
- 成功留证改用识图文字（/ocr lines 记台账），抽奖中禁用整图传输（约1.3MB曾冲断隧道）；整图仅空档/查问题时用。
- 通道：channel_keeper.sh 5秒轮询 15561/15564/15565、30秒探 health、连续3次失败重起隧道；识图隧道固定带 ServerAliveInterval=15、ServerAliveCountMax=3，不许手起无心跳隧道。15559/15560 仍归 forwarder-keeper，两边不重叠。
