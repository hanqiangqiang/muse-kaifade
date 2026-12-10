# muse-kaifade — 抖音福袋项目同步仓库

快照时间：2026-12-10 11:25（Asia/Shanghai）
来源：Muse 本地工作目录 `~/workspace/douyin-fudai/` 的当前全部台账与运转逻辑代码，原样同步。

这个仓库的目标：另一个 bot 只读这个仓库，不依赖聊天记录，也能接手继续抽。

## 成绩（以台账为准，截至 2026-12-10 11:06）

- 累计参加成功 **133 轮**（手机 130＋MacBook 3），中奖 **0 轮**，待查 4 轮
- 2026-12-10 白天：4 轮，均为 iPhone 17（刘媛媛约 10:33:01、彩虹夫妇约 10:49:15、刘媛媛约 11:03:37、彩虹夫妇约 11:04:20）
- 2026-12-09 全天：59 轮（手机 56＋MacBook 3），全部确认未中；真错过 18 轮
- 2026-12-09 21:41 时累计 129 轮；12-08 早 5 轮全部确认未中

## 先读这几份（接手顺序）

1. `project-background-2026-12-10.md` — 项目背景，大白话
2. `current-logic-2026-12-10.md` — 现在的运转逻辑（时间表、奖品范围、巡房、参加步骤、失灵处理、付费、结果核查、记录、设备、故障分层）
3. `CURRENT-STATUS-2026-12-10.md` — 当前碰到的情况（本快照的实时状态）
4. `ledger.md` — 台账，唯一数据真相源（1335 行）；`ledger-archive-2026-12-05-to-2026-12-07-morning.md` 是 12-05 至 12-07 上午的归档
5. `docs/RULES.md`、`docs/OPERATIONS.md`、`docs/DEVICE.md`、`docs/LEDGER.md`、`docs/TROUBLESHOOTING.md`、`docs/ARCHITECTURE.md`

## 代码（以代码形式运转的逻辑）

- `douyin_fudai_runner.py` — 抽奖执行器主循环
- `adb_tailscale_forward.py` — Tailscale ADB 中转程序（本地 15559/15560 转手机 5555）
- `keep_forwarders.sh` — 中转程序保活（每 2 分钟检查，死了就地重起）
- `poll_and_join.py` / `poll_and_join_v3.py` — 巡房与参加的早期实现
- `statistics_core.py` / `statistics-core.md` — 统计核心
- `build_fudai_xlsx.py` / `build_excel.py` — 从台账生成 Excel（正式入口是 `build_fudai_xlsx.py`，读最新 `ledger.md`）
- `test_runner.py` / `test_statistics_core.py` / `test_build_fudai_xlsx.py` — 测试
- `diag_ace6.py`、`huawei_termux_setup.sh`、`ocr_watch.sh` — 诊断与手机侧 setup

执行器默认拒绝做 ADB 操作（返回码 2），需显式 `--allow-run` 才放行。

## 台账（全部）

- `ledger.md` — 主台账，12-07 10:47 之后
- `ledger-archive-2026-12-05-to-2026-12-07-morning.md` — 12-05、12-06 全天及 12-07 10:43 之前
- `ledger-2026-12-08-2255.txt`、`ledger-2026-12-09-0115.txt` — 历史快照文本
- `summary-2026-12-09-morning.md`、`summary-2026-12-09-evening.md` 等 — 日总结

## 当前情况（摘要，详见 CURRENT-STATUS）

- 主力红米 K100 在线，备用华为 Mate 20 Pro 自 2026-12-09 约 21:22 起 offline（无线调试掉了，需用户回家 USB 重跑 `adb tcpip 5555`），至 11:06 已断约 13 小时 45 分
- 2026-12-10 11:07–11:21「正在直播」列表页卡片点按 6 次全部无反应，关注列表行点按进了主页、头像与直播动态点按也无反应，正在走 force-stop 抖音重进复位；11:15 左右虚拟机重启过一次，ADB 曾中断
- Windows 本地 ADB 方案：三轮讨论 11:10 走完，结论值得做、第一轮数字全部作废改待验证，是否开工等用户决定（见 `brief-windows-adb-2026-12-10.md` 与 `windows-plan/`）

## 没同步进来的东西（有意排除）

- `shots/`（约 1.2 GB 截图）：只在台账条目里写了路径，参加成功的三张面板图在 `shots/draw-20261210-1030/` 等目录，本地留存
- `*.xlsx`（福袋统计表）：二进制文件，本次快照推送只支持 UTF-8 文本；Excel 由 `build_fudai_xlsx.py` 从 `ledger.md` 生成，可随时重建
- `*.apk`（Tailscale / Termux 安装包，约 137 MB）、`forward-*.log`（中转日志）、`__pycache__/`：体积大或纯日志，不进仓库
- 任何密码、密钥都没有进仓库：`adb_tailscale_forward.py` 的代理凭证只从 `HTTPS_PROXY` 环境变量读，不硬编码、不打印

## 新增分类目录（第二批，2026-12-10 11:30）

- `redmi/` — 红米 K100 专属：`logs/forwarder/`（24 个中转日志）、`watchdog/`（30 秒看门狗定义、脚本、449 条运行记录）、`setup/`（USB 调试设置对话记录）、`discussions/`（多 AI 红米优化 brief 与综合结论）、`results/`（凌晨结果核查笔记）、`shots/INDEX.md`（103 张截图的完整清单；图片本身约 93.6 MB 是 PNG 二进制、推不进仓库，只留索引）。设备总结与反思在根目录 `redmi-summary-2026-12-10.md`、`huawei-to-redmi-reflection-2026-12-10.md`，不重复放
- `faults/` — 卡点、故障、中转器、ADB 断连：`forwarder-logs/`（66 个中转日志，华为 62 个＋通用 2 个＋home 根目录 2 个）、`watchdog/`（华为看门狗定义、脚本、933 条运行记录）、`diagnosis/`（一加诊断日志）、`discussions/`（三家关于华为中转总死的综合结论）。审计与排查手册在根目录 `audit-2026-12-10-contradictions.md`、`docs/TROUBLESHOOTING.md`，中转本体与保活脚本在根目录 `adb_tailscale_forward.py`、`keep_forwarders.sh`

## 全部对账（第三批，2026-12-10 11:36）

- `TOTAL-2026-12-10.md` — 全部台账对账总表：不管核实与否，现有记录全列入。台账已核实 133 轮＋通知证据 3 轮（董先生 16:37、国岳 18:38、ally 23:48）＝全部参与记录 **136 轮**，中奖 0；刘媛媛约 11:33:37 轮一键已点、复核截图损坏，待确认，如确认则 137 轮。12-08 全面对账已用现有记录做完：ally 23:48 整轮在台账行 746–771，国岳 18:38 的袋子在行 195，只有董先生 16:37 在台账里无痕迹
- `records/excel/` — 两份表格的全文转写（二进制 xlsx 原件未进仓库）：`福袋统计-20261210.md`、`抖音福袋记录.md`，加 1929 备份里独有的 `2026-12-09当日` sheet 转写
- `records/shots-inventory-2026-12-10.md` — 截图全量总表：1204 个文件约 1.18 GB，图片原件在本地
- `records/chat-exports/` — 项目相关对话记录：03 Tailscale 远程控制、05 御三家、06 远程抽取福袋、08 一加诊断、10 台账整理；与台账无关或涉账号信息的导出未收入
- 另补：`ledger-2026-12-08-2252.txt`（与已同步的 2255 版内容不同，是更早的快照）；`ledger.md` 已更新到 1338 行（截至 11:34，新增 11:22–11:29、11:30–11:32、11:34 三条）

## 关键规则（摘录，完整版见台账与 docs）

- 只抽一等奖是手机（iPhone / 小米 / 红米 / 其他手机）或 MacBook 的福袋；平板、相机等跳过；有观看时长要求的不抽
- 黄金时段 08:00–15:00、20:00–次日 01:30；按开奖时间从近到远排队；下一轮 5 分钟内要开就提前约 2 分钟进房、不巡房
- 参加成功以面板「任务已完成 等待开奖」＋「请勿离开直播间」为准；参加完立刻退出，不等开奖；结果一律记待查，每天 03:00 走首页左上角通知查
- 每轮立刻记进台账，时间精确到秒；只记手机实测、二次核实过的数据，不编数字
