# 卡点 · 故障 · 中转器 · ADB 断连（faults/）— 分类索引

快照时间：2026-12-10 11:30。数据真相源仍是根目录 `ledger.md`；这里是故障侧的全部原始材料，按类归档。

## 故障时间线（来源：台账，逐条可查）

- **2026-12-09 白天：华为中转程序悄悄死 16 次**，看门狗约 1 分钟重起，无一轮因此丢失；疑似外部杀进程，未定论
- **2026-12-09 约 21:22 起：华为手机侧断连至今**。Tailscale 显示已连接，但 100.109.174.37:5555 无响应，需用户回家 USB 重跑 `adb tcpip 5555`；至 12-10 11:06 已断约 13 小时 45 分
- **2026-12-10 08:00 前：红米 Tailscale 本身掉线**（Not Connected），用户重连后 10:10 恢复在线
- **2026-12-10 当天：虚拟机重启三次**（约 07:24、约 09:18、约 11:15），每次都杀掉全部中转程序与看门狗；保活 keeper（每 2 分钟）会重起中转程序
- **2026-12-10 10:45：华为看门狗一轮跑 `adb kill-server`，顺带断了红米**（已重连恢复）；此后华为轮次不再用 kill-server
- **2026-12-10 11:07–11:21：红米「正在直播」列表页卡片点按 6 次全部无反应**，关注列表行点按进主页、头像与直播动态点按也无反应，判定抖音应用内点按通道异常，正在走 force-stop 抖音重进复位；11:15 虚拟机重启过，11:15:01 那次长按失败可能是连接断、不是页面卡死

## 分类

- `forwarder-logs/` — 中转程序日志 66 个：华为 62 个（12-08 至 12-10，`forward-20261208-huawei*.log`、`forward-20261209-huawei*.log`、`forward-20261210-huawei*.log`）、通用 `forward.log` 与 `forward-20261208.log`、另 2 个原放在 home 根目录的华为日志（`forward-20261210-huawei-0300.log`、`forward-20261210-huawei-0815.log`）。典型报错：`upstream connect failed: proxy closed the connection during CONNECT`（手机侧 5555 不可达）与 `Connection refused`
- `watchdog/` — 华为 30 秒看门狗：定义 `huawei-adb-watch.json`、脚本 `huawei-adb-watch.sh`、运行记录 `huawei-adb-watch.jsonl`（933 条）。红米的看门狗在 `../redmi/watchdog/`，与华为同规则
- `diagnosis/` — `diag-log-ace6-20261208.jsonl`：一加 Ace 6 诊断日志（2026-12-08，截图传回慢、点按失灵的实测记录）；一加已放弃，诊断结论见根目录 `ace-slow-transfer-summary-for-gemini.md`
- `discussions/` — `multi-ai-huawei-forwarder-synthesis-2026-12-09.md`：三家关于华为中转程序总死的综合结论（2026-12-09 21:37）

## 已在仓库根目录的故障材料（不重复放）

- `audit-2026-12-10-contradictions.md` — 矛盾审计：14 处问题，高 2 处（计数口径、巡房冷却冲突）
- `audit-2026-12-08-phase1.md` — 12-08 第一阶段审计
- `docs/TROUBLESHOOTING.md` — 故障排查手册；`docs/OPERATIONS.md` — 运维（含保活与看门狗）
- `adb_tailscale_forward.py`（根目录）— 中转程序本体；`keep_forwarders.sh`（根目录）— 保活脚本，每 2 分钟检查一次两台中转程序，死了就地重起
- `current-logic-2026-12-10.md` 第十二节 — 故障排查逻辑：同一办法连续失败 2 次就停，换层诊断（中转进程/端口 → 代理连接 → 手机虚拟专用网络状态 → 5555 端口 → ADB 命令 → 截图）

## 分层判断（台账实测结论）

- 中转程序活着、日志刷 `proxy closed` ＝ 手机侧 5555 不可达（Tailscale 掉或无线调试掉），服务端修不了
- `adb devices` 显示 offline 但 `connect` 报 `already connected` ＝ 滞留的旧连接条目，先 `disconnect` 再 `connect`
- 看门狗和保活只能修电脑这边（中转重起、重连），修不了手机侧；手机侧要用户在手机上处理（重连 Tailscale、回家 USB 重跑 `adb tcpip 5555`）
