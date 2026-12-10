# 抖音福袋项目 GitHub 仓库规则一致性审查报告（第一阶段：只审查）

- 审查日期：2026-12-08（UTC+8）
- 审查对象：https://github.com/hanqiangqiang/douyin-fudai，分支 main，远程 head `defdc78956880ae535444f75c701bcfc2257ad4e`（2026-12-08 01:42:58Z 提交“抖音福袋项目全量更新”）
- 本地核查基线：`~/workspace/douyin-fudai-github/`（staging，与远程 head 一致）；live 目录 `~/workspace/douyin-fudai/` 与 staging 的 7 个 `.py` 文件 diff 全部相同，以下结论同时适用于两处
- 最高规则依据：`~/workspace/douyin-fudai/ledger.md` 顶部最新用户决定（截至 2026-12-08 09:13 前后），不能以旧 README、旧 RULES 或历史代码覆盖
- 审查方式：只读。三路分工核查（代码调用链、文档、定时任务/安全/测试），复盘报告 `analysis-2026-12-08.md` 只作线索，每项结论均经 grep / 读代码 / cron 实时查询重新核实
- 本阶段不修改任何代码、文档、定时任务，不操作手机，不推送

## 0. 最高规则依据（台账顶部，2026-12-08 最新）

| 时间 | 决定 |
|---|---|
| 2026-12-07 20:03 | 只抽 iPhone（任何型号）；小米/红米暂停抽，取代 10:36 的扩大范围 |
| 2026-12-07 20:06 | 森觅美学不纳入福袋监测，扫房跳过 |
| 2026-12-07 13:35（重申） | 结果回查走抖音首页左上角消息通知，不走底部消息页「超级福袋助手」会话 |
| 2026-12-08 08:33 | 效率三改：① 一键评论同一轮连续失灵 3 次就放弃该轮该直播间，去下一间，不重进、不死等、不手动输入（陈泽除外）；② 记录全记（后被 08:59 纠正为全部记清楚，取代一行记录做法）；③ 空档只扫房、不刷视频，确认无在播 iPhone 房才刷视频 |
| 2026-12-08 08:41 | 看板已删，不再同步；15 分钟同步任务已停；要看数据时用 `build_fudai_xlsx.py` 更新 Excel |
| 2026-12-08 08:59 | 记录全部记清楚（时间、动作全记），分析总结只在用户要时再产出 |
| 2026-12-08 09:00 | 华为手机暂停抽；今早 08:00 这轮已停，不再进新房间 |
| 2026-12-08 09:13 | 用户说要抽小米/红米时最多保持 2 小时，2 小时后自动恢复只抽 iPhone，不用用户再说 |
| 2026-12-08（未核实） | 用户说已买新手机、下午到；型号、订单、付款均未核实，到货以实机为准，不能记为已确认是 Ace 6（MEMORY.md 今日更新；复盘按首选一加 Ace 6 16+256G、备选红米 K90 至尊版写切换清单） |

台账内仍存在的旧规则（未被最新决定取代，审查时保留）：开奖时间精确到秒、二次核实（两次截图间隔约 25 秒、倒计时减少量与实际经过时间误差 ≤10 秒，否则标约数）；按开奖时间从近到远、参加完去下一间、不留房等开奖；有观看时长要求、要付费的跳过；免费加粉丝团/点亮灯牌可做，要付费先停下汇报；参与成功须面板状态证据。

主循环调用链（实测，`douyin_fudai_runner.py`）：
`main()` L854 → `while True` L900 → `run_round()` L774 → `scan_follow_list()` L732 → `scan_room()` L712 → `open_bag_panel()` L572 / `check_eligible()` L436 → `build_schedule()` L778 → `participate()` L633 → `append_participation()` L799；每轮结束后 `idle_browse(60.0)` L903。
不在链上的函数：`verify_opening`、`check_result`、`assess`、`estimate_cadence`、`calibrated_lead_seconds`、`gap_action`、`stat_section`。

---

## 1. 规则对照表（10 条逐项）

### 1. 只参与 iPhone 福袋（小米、红米全部排除；2 小时窗口）——不符合（P0）

| 项 | 证据 |
|---|---|
| 最新规则 | 20:03 只抽 iPhone；09:13 说要抽小米/红米时最多 2 小时，2 小时后自动恢复只抽 iPhone |
| 对应文档 | `docs/RULES.md` §1 L9–10 仍写“只抽一等奖是 iPhone（任何型号）或小米/红米手机”，引 10:36 扩大范围；§7 L73 “目标奖品（一等奖 iPhone / 小米 / 红米）”；`docs/ARCHITECTURE.md` L60–62 “应用 2026-12-07 10:36 的小米/红米扩大范围”；`docs/DASHBOARD.md` L8、L85 同样写 iPhone + 小米/红米；README L5–6 只写“恢复抽小米/红米需用户再说”，缺 2 小时上限 |
| 对应代码 | `douyin_fudai_runner.py` L127 `ELIGIBLE_PRIZE_RE = re.compile(r"iphone\|i\s*phone\|苹果\|小米\|红米\|redmi\|xiaomi")`；`is_eligible_prize()` L432–433、`check_eligible()` L436–466（ELIGIBLE 理由 L466 仍写“iPhone / 小米 / 红米”）；模块 docstring L7–8 与注释 L426 仍写 10:36 扩大版；`statistics_core.py` L100 `_XIAOMI_RE`，L192、L220 `assess()` 同样把小米/红米判 ELIGIBLE；runner L427 注释称 `assess()` 是“iPhone-only” primitive 是错的，实测 `assess()` 也含小米 |
| 是否接入主流程 | **是，已接入且会抽错范围**：`check_eligible()` 由 `scan_room()` L730 调用 |
| 2 小时机制 | 全仓无任何时限机制（grep `7200` / `2h` / expiry 无命中；`--until` 只是停抽时刻，与奖品范围无关） |
| 测试情况 | 测试反而锁定错误口径：`test_runner.py` L78–80、L88–93 与 `test_statistics_core.py` L46 断言红米/小米 eligible。`test_statistics_core.py` `test_redmi_and_xiaomi_are_eligible`、`test_runner.py` `test_redmi_and_xiaomi_eligible` / `test_redmi_observation_is_eligible` 与现行规则直接冲突。不得为让测试通过而改测试预期迁就旧代码——应改代码与测试以符合最新规则 |

### 2. 评论失败处理：连续确认失败 3 次放弃；状态不明先复核，不直接重复点击——部分符合（P0 补齐项）

| 项 | 证据 |
|---|---|
| 最新规则 | 08:33 同一轮一键评论连续失灵 3 次就放弃该轮该直播间，去下一间，不重进、不死等、不手动输入（陈泽除外）；失灵次数按轮次记进台账 |
| 对应文档 | `docs/RULES.md` §2 L20–22 仍写“等一等、重进一次、试购物车入口，再不行就如实记下并汇报”，与 3 次放弃冲突；`docs/TROUBLESHOOTING.md` “一键评论失灵”L9–14：等几秒再点（最多 3 次）、退出重进一次、试购物车入口，且写“用户尚未授权”——错误，用户 12-07 11:55 已明确定夺“还是只用一键评论”，是不手动输入的决定，不是未授权 |
| 对应代码 | `douyin_fudai_runner.py` L108 `COMMENT_TAP_RETRIES = 3`；`participate()` L633–658：每次点按前先查 UI dump/裁切截图是否已含“任务已完成/等待开奖/已参与”（L637–639、L645–647），点后终检（L655–658），3 次无果返回 `"action_failed"`；`run_round()` L794–796 失败只记日志、循环进入下一间——事实上放弃、不重进（`participate()` 内无 `reenter_once()` 调用） |
| 是否接入主流程 | **是，核心逻辑已接入**，但缺两项：① 无“失灵次数按轮次记台账”的写入；② 无显式的“放弃该轮”标记，只是循环自然推进。另注意 `scan_room()` L716–718 入口打不开时仍执行 `reenter_once()`（`REENTER_ONCE = True` L112）——那是入口失败路径，与评论失败路径不同，不得混淆 |
| 测试情况 | `test_runner.py` L130–144 只覆盖成功/失败不手动输入，无“3 次后放弃不重进”用例 |

### 3. 空档处理：空档只扫房，删除固定刷视频 60 秒——不符合（P0）

| 项 | 证据 |
|---|---|
| 最新规则 | 08:33 空档只扫房、不刷视频，一直扫到下一轮开奖前 2 分钟再进房；确认没有在播 iPhone 房时才刷视频。取代“空档刷短视频装真人” |
| 对应文档 | `docs/RULES.md` §8 L77 “轮次之间刷短视频、看真实用户评论，模仿真实用户”；`config/GOAL.md` L7 “browsing short videos during long gaps”；`docs/OPERATIONS.md` §6 L83–86 只写 09:04 版空档规则，缺 08:33 补充 |
| 对应代码 | `main()` L903 每轮结束后**无条件** `runner.idle_browse(60.0)`；`idle_browse()` L816–824 固定秒数刷短视频，与下一轮开奖时间无联动。扫房部分存在：`run_round()` L784–789，gap ≥ `GAP_SCAN_MIN_SECONDS = 120.0`（L111）时调 `scan_follow_list()` 再扫一遍。`gap_action()` L847（gap≥120 返回 "scan"）是纯函数，**只被测试调用**（`test_runner.py` L108–114），未接入主流程；`GAP_SCAN_TARGET_SECONDS = 180.0`（L113）定义后未使用 |
| 是否接入主流程 | **是，固定 60 秒刷视频已接入主流程**，必须删除/改为条件扫房 |
| 测试情况 | `test_runner.py` GapTests（2 个）只测 `gap_action()` 纯函数（180/120s→scan；119/30s→go_direct），不测 `main()` 的 `idle_browse(60.0)` 行为 |

### 4. 开奖倒计时二次核实（两次截图约 25 秒，误差 ≤10 秒，否则标约数）——函数符合、未接入（P1）

| 项 | 证据 |
|---|---|
| 最新规则 | 截图时刻 + 面板倒计时；隔约 25 秒再截同一面板核实，倒计时减少量与实际经过时间一致（差 ≤10 秒），两次推算一致才写死 HH:MM:SS，否则标约数 |
| 对应文档 | `docs/OPERATIONS.md` §5 L59–64 与 §6 步骤 2 文字本身与规则一致，但描述为执行器每轮做的事，与代码事实不符；README L84–87 同样写执行器每轮“二次核实开奖时间” |
| 对应代码 | `verify_opening()` L609–631 实现与规则一致：`VERIFY_DELAY_SECONDS = 25.0`（L105）、`VERIFY_TOLERANCE_SECONDS = 10.0`（L106）、`elapsed = 25 + 5 = 30`（L627）、`abs(delta - elapsed) <= 10`（L629）；docstring L614–615 要求未核实写“约”不写死 HH:MM:SS |
| 是否接入主流程 | **否，零调用**——全仓 grep 除定义 L609 外零引用。`scan_room()` L720–731 直接用单次 `parse_countdown()` 经 `Observation.opening_at`（`statistics_core.py` L58–63，截图时刻＋倒计时）定开奖时间；runner 全文“约”只出现在 L615 docstring 一处，无“未核实标约数”的写盘逻辑；`append_participation()` 直接写固定开奖时间 |
| 测试情况 | 无测试覆盖 `verify_opening()` |

### 5. 开奖结果回查：用抖音首页左上角消息通知，不得用底部「超级福袋助手」——未接入，且实现仍混用助手会话（P1）

| 项 | 证据 |
|---|---|
| 最新规则 | 12-07 13:35 用户纠正：正确入口是抖音首页左上角消息通知，含全部抽奖参与信息；此前底部消息页查「超级福袋助手」会话查不到是走错入口 |
| 对应文档 | `docs/RULES.md` §6 L64 “备用渠道：消息页里的「超级福袋助手」中奖名单”；`docs/OPERATIONS.md` §7 L79 “事后回查：进消息页，找「超级福袋助手」会话”；`docs/TROUBLESHOOTING.md` L61 “再去消息页查「超级福袋助手」”；`docs/LEDGER.md` §3 L40 “消息页「超级福袋助手」明确显示未中”；`docs/DASHBOARD.md` §2 L43 同款。README L86 结果回查入口（首页左上角）写对了，是少数正确的点 |
| 对应代码 | `check_result()` L664–687 证据口径本身符合（有弹窗/通知证据才判 won/not_won，否则 `"unconfirmed"`，L676–686）。但 `open_messages_and_check_assistant()` L689–707：注释 L690–691 自称按 13:35 纠正走首页左上角消息通知，实现却是 `adb.back()` 后 `find_in_ui_dump("消息")`（L695，未限定左上角，可能是底部消息页），随后找 `ASSISTANT_NAME = "超级福袋助手"`（L131、L702、L705）并点进该会话——**仍以助手会话为回查对象**，而非通知列表本身；`check_result()` docstring L667–669 也仍写“消息页超级福袋助手” |
| 是否接入主流程 | **否，零调用**——主流程中仅 `run_round()` L796–797 一行注释提及“checked afterwards via check_result()”；参与后只 `append_participation(..., "未确认")`（L792），无待查轮次登记、无回查调度 |
| 测试情况 | 无测试覆盖 `check_result()` |
| 附加：30 秒截断 | **是**。`check_result()` L672–673 `time.sleep(min(wait, 30.0))`，再加 `RESULT_POPUP_EARLIEST_SECONDS = 5.0` 后截图；wait > 35 秒时截图早于开奖，弹窗证据拿不到。`RESULT_POPUP_LATEST_SECONDS = 20.0`（L110）定义后未使用。另三处 `timeout=30.0`（L235、L259、L260）是 ADB 超时，与结果等待无关 |

### 6. 参与成功证据：必须有面板状态证据，不能仅凭点击成功——符合

| 项 | 证据 |
|---|---|
| 最新规则 | 面板须显示「任务已完成」「等待开奖」「已参与」等状态才算参与成功 |
| 对应代码 | `participate()` L633–658：每次点前查面板状态文本（“任务已完成/等待开奖/已参与”，L637–639、L645–647），点后终检（L655–658）；只有检到才返回 `"participated"`；`run_round()` L789–791 仅 `outcome == "participated"` 才写“参加成功” |
| 是否接入主流程 | **是** |
| 测试情况 | `test_runner.py` L130–137 覆盖成功路径（模拟 OCR 返回面板文本、按钮坐标 (360,1200)，断言 tap 被记录、返回 `"participated"`） |
| 限制 | 证据是 UI dump/OCR 文本子串匹配，非结构化任务状态 |

### 7. 主播身份验证：按主播名称进入直播间，并验证主播身份——不符合（P1）

| 项 | 证据 |
|---|---|
| 最新规则 | 按主播名称进入直播间并验证身份，避免进错直播间（复盘指出 12-08 早郭小胖第二轮、关注页横条导航误入旭旭宝宝房等实例；台账规则“每轮以关注页实际列表为准”） |
| 对应代码 | 无进房函数：`open_bag_panel(room)` L572–598 的 `room` 参数在函数体内**一次未被使用**，只点固定坐标的福袋图标（`BAG_ICON_CANDIDATES` L577–585）或购物车兜底（L590–597），即默认“已在该主播房间”。`scan_follow_list()` L732–751 只是按名单循环调 `scan_room()`，从不切到关注页、不点主播名；全仓无关注页导航/主播名校验（grep“关注”仅 `statistics_core.py` L112 的条件检测正则）；`main()` L900 启动抖音后直接 `run_round()`，未定位首间房。`participate(item.room)` 同样只传名不进房 |
| 是否接入主流程 | **否，无此功能** |
| 测试情况 | 无测试；函数不存在 |

### 8. 参与记录去重：同一轮不能重复记录；结果回查后更新原记录，不得重复追加——不符合（P1）

| 项 | 证据 |
|---|---|
| 最新规则 | 同一轮不重复记录；结果回查后更新原记录 |
| 对应文档 | `docs/LEDGER.md` §4 L47 “写入看板前校验防重：（主播，参与时间）重复的拒绝写入”——看板已删，防重现应表述为写入台账/Excel 前的校验 |
| 对应代码 | `append_participation()` L799–814 纯 `open(ledger_path, "a")` 追加，无读文件、无去重键比对；`participation_row()` L476–490 固定写“是”；runner 内无 update/replace/去重逻辑（grep 仅命中 `decode(errors="replace")` 与 `until.replace`）；`stat_section()` L492–503 定义后未被调用。去重只存在于 Excel 侧、非写入时：`build_excel.py` L147–148 `load_rows()` 对（时间，主播）重复 `assert` 报错；`build_fudai_xlsx.py` 约 L110 按（主播，开奖时间）去重保留详情最长——两者都是事后处理，且第 5 项的 `check_result()` 未调用，故无任何更新原记录的入口 |
| 是否接入主流程 | **否** |
| 测试情况 | 无测试覆盖去重；仅 `test_runner.py` LedgerTests 1 个测参与行格式 |

### 9. 提前量校准：接入实际校准函数，不得继续固定使用 7.5 秒——未接入（P1）

| 项 | 证据 |
|---|---|
| 最新规则 | 提前量按实测重校；5–10 秒已证明不够 |
| 对应文档 | `docs/DEVICE.md` §5 L64 “提前量：5–10 秒已证明不够，按实测重校（见 `statistics_core.calibrated_lead_seconds`）”——有误导性：函数存在但执行器从未调用 |
| 对应代码 | `run_round()` L777 `lead = 7.5  # calibrated_lead_seconds(self.latencies) once measured`——写死，注释自认未接入。`Runner.latencies` 字段 L528 定义后全仓**无任何 append/填充**；`calibrated_lead_seconds()`（`statistics_core.py` L275–297，p90＋2 秒、夹 5–20 秒、默认 7.5）未被 runner import（import 列表 L86–92 只有 `Assessment/Decision/Observation/build_schedule/detect_flags`），零调用；仅测试调用 |
| 是否接入主流程 | **否** |
| 测试情况 | `test_statistics_core.py` L123–125 只测函数本身数学（默认 7.5s；样本 [3,4,5,6,12]→14s），不测接入 |

### 10. 看板处理：看板已于 2026-12-08 08:41 删除，不再同步——定时任务已实际停用，文档与配置残留未清理

| 项 | 证据 |
|---|---|
| 最新规则 | 08:41 看板不要了，不再同步；要看数据时用 `build_fudai_xlsx.py` 更新 Excel |
| 定时任务实际状态（cron 实时查询，2026-12-08 09:57 前后） | `douyin-fudai-dashboard-sync`：调度器内**不存在**（`cron.view` 返回 `schedule does not exist`；`cron.list` 全量无此任务）；最近运行 2026-12-08 08:37:10 成功，之后按 15 分钟应有的 08:52 / 09:07 / 09:22 / 09:37 / 09:52 均未出现（查 30 条运行记录，最新即 08:37）——**已实际停用**，与 08:41 决定一致。`douyin-fudai-morning-start`：调度器内**不存在**；runonce 2026-12-08 08:00 触发，09:00:51 被用户叫停（cancelled，`stopped by user request`），已消耗，无后续触发；与 09:00 停抽一致 |
| 残留（磁盘定义文件，未生效） | `~/workspace/goals/douyin-lucky-bag-drawing/crons/` 仅存 `runonce/douyin-fudai-morning-start__runonce@2026-12-08T08:00:00.md`（内写 `enabled: true`，只是磁盘定义副本，调度器内已无此任务；runonce 触发后即消耗，不能据此认为它还在跑）；`minutely/` 为空目录，无 dashboard-sync 定义文件。归档副本 `~/workspace/cron.d/_archive/` 下有 dashboard-sync 5m/15m 版与 morning-start 2026-12-07 版（15m 版头仍写 `enabled: true`，归档≠生效）。`~/workspace/cron.d/` 非归档区无任何 douyin 任务文件 |
| 文档/配置残留 | `docs/DASHBOARD.md` 整篇把已删看板写成现行系统（见 §2）；`docs/RULES.md` §9 L84 “每轮参与和结果必须立刻同步”未说明同步对象、上下文指看板；`docs/OPERATIONS.md` §8 L86、§9 L93 “再同步到看板”“台账写完、看板同步完，再结束”；`config/cron-dashboard-sync.md` 头部仍 `enabled: true`、`every: 15m`，步骤 6 “每轮只写一行结构化记录”已被 08:59 纠正取代，全文描述已删看板的同步流程；`config/cron-morning-start.md` 末段“立刻用 recordRound / setParticipationResult 同步”已作废；README L10、L41、L51、L84–87 仍列 DASHBOARD.md 与看板同步为现行；`ledger.md` L3 页首仍写“看板同步已改为 15 分钟一次，不要再按 5 分钟同步”——已过时 |
| 结论 | **不得擅自恢复看板或同步任务**。如用户之后恢复抽奖，需重建任务而非“恢复”；现存定义文件与归档副本均滞后（含旧机 IP、旧规则、看板同步指令），重建前应先更新 |

---

## 2. 问题清单（按优先级）

### P0：规则错误 / 会抽错范围（第二阶段先修）

| # | 问题 | 证据 | 影响 |
|---|---|---|---|
| P0-1 | 奖品正则与两层判定仍含小米/红米，iPhone-only 未落地 | runner L127、L426–466；statistics_core L100、L192、L220 | 下次开抽会抽小米/红米，违反 20:03 决定 |
| P0-2 | 测试锁定错误口径，断言红米/小米 eligible | test_runner L78–80、L88–93；test_statistics_core L46 | 改代码不改测试会“测试失败”；改测试迁就旧代码是禁止的——必须同步改测试预期以符合最新规则 |
| P0-3 | 无小米/红米 2 小时自动恢复机制 | 全仓 grep `7200`/`2h`/expiry 零命中 | 09:13 的 2 小时窗口无法执行 |
| P0-4 | 每轮结束后固定 `idle_browse(60.0)` 刷视频 | runner L903、L816–824 | 违反 08:33 空档只扫房；每轮固定浪费 60 秒且与下一轮开奖时间无联动 |
| P0-5 | 一键评论失灵无台账记次、无显式放弃标记 | participate L633–658、run_round L794–796 | 08:33 “失灵次数按轮次记进台账”未落地；放弃只是循环自然推进，无法审计 |
| P0-6 | `docs/RULES.md` 严重过时（版本号 12-07 11:05；小米/红米、失灵重进、助手入口、刷视频均与最新规则冲突） | RULES §1 L9–10、§2 L20–22、§6 L64、§7 L73、§8 L77、§9 L84、§10 L91–94 | 换一个 bot 只读仓库会按旧规则执行 |
| P0-7 | README 快照落后：累计 65 轮（实际 70 轮，12-08 早又参加成功 5 轮）；设备仍写 Mate 20 Pro；缺 2 小时规则；仍列看板同步为现行 | README L3、L5–6、L64、L84–87、L126–129 | 对外说明与实际不符 |

### P1：流程可靠性（第三阶段）

| # | 问题 | 证据 | 影响 |
|---|---|---|---|
| P1-1 | `verify_opening()` 零调用，单次读数直接定开奖时间，无“未核实标约数”逻辑 | runner L609（定义）、L720–731；全文“约”仅 L615 docstring | 开奖时间未经二次核实，违反精确到秒的要求 |
| P1-2 | `check_result()` 零调用，无待查轮次登记、无回查调度；实现仍点进「超级福袋助手」会话 | runner L664–707、L792、L796–797 | 34 轮结果未决（复盘：结果确认率仅 51.4%）；回查入口与 13:35 纠正不符 |
| P1-3 | 结果等待被 30 秒截断：`time.sleep(min(wait, 30.0))` | runner L672–673；`RESULT_POPUP_LATEST_SECONDS` L110 定义未用 | wait > 35 秒时截图早于开奖，拿不到弹窗证据 |
| P1-4 | 无按主播名进房/验证身份功能；`open_bag_panel(room)` 的 `room` 参数一次未被使用 | runner L572–598、L732–751、L900 | 进错房风险（复盘：关注页横条导航误入、郭小胖第二轮未记录） |
| P1-5 | `append_participation()` 纯追加，无去重；无更新原记录入口 | runner L799–814、L476–490；`stat_section()` L492–503 未调用 | 同一轮可重复记录；结果回查后无法更新原记录 |
| P1-6 | 提前量写死 `lead = 7.5`，`latencies` 从未填充，`calibrated_lead_seconds()` 未被 import/调用 | runner L777、L528、L86–92；statistics_core L275–297 | 7.5 秒仍落在已证明不够的 5–10 秒区间 |
| P1-7 | `assess()`、`estimate_cadence()`、`gap_action()`、`stat_section()` 均为死代码（只被测试调用或零调用） | 见主循环调用链 | 文档声称的功能与实际可执行功能不符 |
| P1-8 | Excel 双脚本冲突：`build_fudai_xlsx.py` 读 `/tmp/jarvis-tool-output-qprStx.json`（已删看板的导出），`build_excel.py` 读台账；台账页首指定用前者；输出路径也不同 | build_fudai_xlsx L8、L9、L11；build_excel L1–4、L23–24、L114、L147–148 | 用现行脚本更新 Excel 可能产旧数据；复盘已指出，须改回读台账并明确哪份现行 |

### P2：完善与优化（第四阶段）

| # | 问题 | 证据 |
|---|---|---|
| P2-1 | 新设备参数全是 Mate 20 Pro：`SCREEN_W/H = 720×1560`、福袋图标坐标 (55,255)/(140,255)、启动 14s、进房 23s、截图往返 5s、区域 REGIONS、1440p 语境 | runner L99–125、L56、L47/L243/L535；`docs/DEVICE.md` L3–4、L46–64；`docs/ARCHITECTURE.md` L55–56；`docs/TROUBLESHOOTING.md` L23；`test_runner.py` L159 合成图 (3120,1440)；`ledger.md` L186、L200 |
| P2-2 | 新机（一加 Ace 6 16+256G）参数在代码/文档中为零；仅选型讨论，未落盘为配置；型号本身未核实（下午到货以实机为准） | analysis-2026-12-08.md L16、L274；ledger L382、L389（Ace 3 旧选型，已作废） |
| P2-3 | 提前量校准数据采集缺失：`latencies` 全程空列表，无采集点 | runner L528 |
| P2-4 | 重复扫描、执行效率、失败原因统计缺失：人数三连降→5 小时跳过逻辑无单元测试且追踪期内从未触发；`track_room` 相关统计未核实 | 复盘 §d.3、§e.2.3 |
| P2-5 | 静态检查缺失：仓库无 ruff/mypy/flake8/pylint/pyright 配置或记录；`requirements.txt` 与 `ARCHITECTURE.md:45` 只写“没有 pytest 依赖；不要用 pytest” | 见 §5 |
| P2-6 | 文档计数滞后：`ARCHITECTURE.md` 写 29 个测试，实际 32 个；OCR 默认写 tesseract，实际默认 RapidOCR、Tesseract 只是回退；晨间启动写“每天 08:00”，实际是 runonce（仅 2026-12-08 08:00 一次，已执行） | ARCHITECTURE L11、L44、L67–68、L72 |

---

## 3. 文档过时清单（逐文件）

| 文档 | 总体 | 过时点（文件+位置+原文摘要+冲突） |
|---|---|---|
| README.md | 部分过时 | L3、L64 Mate 20 Pro 为现行机（已停抽）；L5–6 缺 2 小时规则；L10、L41、L51 列 DASHBOARD.md / cron-dashboard-sync.md 为现行；L84–87 声称执行器每轮“二次核实开奖时间”“事后回查结果”“并同步看板”——前两项代码未接入，第三项已作废（结果回查入口首页左上角本身写对了）；L126–129 快照截至 01:00、65 轮，实际已 70 轮且 09:00 已停抽；L128 把已删看板列为现存物。肯定点：L93 只抽 iPhone、L66 测试数 32 个与实测一致 |
| docs/RULES.md | **严重过时** | 见 P0-6；另 §9 L84 同步对象未说明（上下文指看板）；§10 只记到 12-07 11:05 新增关注，缺宋玉希、ally/黄子韬、森觅美学排除 |
| docs/OPERATIONS.md | 部分过时 | §0 L9 Mate 20 Pro；§5 L59–64、§6 步骤 2 二次核实写成每轮做的事（代码未调用）；§7 L79 助手会话入口错；§8 L86、§9 L93 看板同步；§6 L83–86 缺 08:33 空档补充 |
| docs/DEVICE.md | **严重过时** | 整篇以 Mate 20 Pro 为现行机；§4–§5 截图/启动/进房耗时均为旧机实测；§5 L64 提前量“按实测重校（见 calibrated_lead_seconds）”有误导性（函数未被调用，执行器写死 7.5） |
| docs/TROUBLESHOOTING.md | 部分过时（失灵一段严重） | 失灵 L9–14 重进+购物车再试已被 08:33 取代，“用户尚未授权”说法错误；入口坐标 L23 为旧机 720×1560 坐标；结果弹窗 L61 助手入口错；“看板数据不对”L64–71 整节以看板为现行物，L70–71 “每 5 分钟自动对账”双重过时（已改 15 分钟，且已停） |
| docs/OPERATIONS.md / ARCHITECTURE.md | 部分过时 | ARCHITECTURE：测试数 29≠32；OCR 默认 tesseract≠RapidOCR；“每天 08:00”≠runonce；“每 5 分钟对账”≠15 分钟且已停；小米/红米扩大范围；旧机坐标 |
| docs/LEDGER.md | 部分过时 | 引言 L4 “看板再从台账同步”；§3 L40 助手入口错；§4 L47 “写入看板前校验防重”。其余（立刻写、不编数、约/实口径、结果三态）基本一致 |
| docs/DASHBOARD.md | **严重过时（整篇）** | 全篇现在时把已删看板写成现行系统；L8、L85 小米/红米范围；§3 L70 每 5 分钟对账；§2 L43 助手入口。应标注作废/归档，而非作为现行设计文档 |
| config/GOAL.md | 部分过时 | L7 关注名单 31 人（实际 39 人，12-08 早新增刘南希）；L7 “browsing short videos during long gaps”与 08:33 冲突 |
| config/cron-morning-start.md | 部分过时 | 一次性 runonce 快照（2026-12-08 08:00，已执行），未标注已执行/失效；步骤 1 Mate 20 Pro；步骤 2 前置核查（13:41 约 9 条）台账已记“已于今晚开抽前逐轮核实完毕”，再执行会重复；缺 2 小时上限与 3 次放弃；末段看板同步指令已作废 |
| config/cron-dashboard-sync.md | **严重过时** | 头部仍 `enabled: true`、`every: 15m`（任务已停）；步骤 6 “每轮只写一行结构化记录”已被 08:59 纠正取代；全文描述已删看板的同步流程 |

---

## 4. 安全检查结论

**结论：未发现真实凭证泄露，无需撤销/轮换/清理历史。仓库保持 Public，不改可见性。**

本地 staging（`~/workspace/douyin-fudai-github/` 全树 grep）：
- 设备序列号 `S2D7N19531002281`：0 命中
- 内网 IP `100.109.174.37`、`100.98.178.103`：0 命中
- 邮箱 `h1850186700` / `h64974547` / `@gmail.com`：0 命中
- `password` / `token` / `secret` / `key` / `cookie` / `api_key` 硬编码凭证模式（`xxx = '...'`、Bearer、`ghp_`/`sk-` 等）：0 命中真实凭证。仅 3 处良性提及：`douyin_fudai_runner.py:37` “Token saving”指省模型额度 token；`test_runner.py:149` 同名测试类；`github-research.md:22` “需 cookie 和签名维护”是第三方项目调研描述；`adb_tailscale_forward.py:43` `creds = f"{parsed.username}:{parsed.password or ''}"` 运行时从 `HTTPS_PROXY` 环境变量解析代理 userinfo，脚本内无硬编码值，docstring L145–147 明确写凭证只从环境变量读取、从不打印或存储
- `adbkey` / `*.pem` / `*.key` 文件：0 个
- `.gitignore` 已覆盖 `.venv*/`、`__pycache__/`、`shots/`、`*.apk`、`forward*.log`、`*.xlsx`、快照同步 JSON

远程 Git 历史（GitHub MCP `list_commits`，main，共 6 个提交；最早 `bb24d02` Initial commit 2026-12-07 03:38:45Z，最新 `defdc78` 2026-12-08 01:42:58Z）：
- `search_code` 在当前 main 查序列号 / 100.109.174.37 / h1850186700：均为 0 命中（注：返回 `incomplete_results: true`，GitHub 代码搜索本身可能不完整）
- `bb24d02`：经 `get_file_contents` 确认只有 1 个空 README.md（0 字节），敏感内容不可能出自该提交
- `12b08a9`（首个内容快照）：已读 diff 前 545 行——README 写“设备序列号、内网地址等敏感信息已隐去”，`android-setup.md` 写 `[设备序列号已隐去]`，转发脚本用 `<phone-tailnet-ip>` 占位；已读部分 0 命中。**diff 后半部分（ledger.md 全文、SKILL.md、27 页 HTML 文档等）未被 fetch 返回，未核实**
- `b980e86`：已读前 478 行——两份 cron 配置均写 `[内网地址已隐去]`；已读部分 0 命中。**后半部分（docs/*、执行器、ledger.md、测试）未被 fetch 返回，未核实**
- `67652b6`（台账更新：新增关注宋玉希）：完整 diff（121 行）已读，仅 ledger.md 改动，无敏感字符串
- `d43566b`（规则定夺）：完整 diff（26 行）已读，仅 RULES.md 改动，无敏感字符串
- `defdc78`（最新快照）：未逐页读 diff；但本地 staging 即该快照的推送源，全树 grep 0 命中

残留风险：仅上述两个大快照 diff 的未读尾部标注“未核实”。可部分兜底的证据：台账历史内容基本保留在当前 `ledger.md` + `ledger-archive-2026-12-05-to-2026-12-07-morning.md` 中，两文件均已 grep 且 0 命中。如需彻底闭环，可另行安排一次针对这两处历史版本的逐文件核查。

附带观察（不算泄露）：`android-setup.md:7` 写有 Tailscale 设备名 `lya-al00`；`docs/DEVICE.md` 等仍以 Mate 20 Pro 为现行执行机。另注意：**生效的定时任务定义文件** `~/workspace/goals/douyin-lucky-bag-drawing/crons/runonce/douyin-fudai-morning-start__runonce@2026-12-08T08:00:00.md` 内仍写真实旧机 IP `100.109.174.37`——该文件不在仓库目录内，不在本次推送范围，但重建任务前应先更新/脱敏。

---

## 5. 测试分层现状

### 5.1 32 个单元测试到底覆盖了什么

`test_statistics_core.py`（15 个）：
- CountdownParsingTests（4）：`test_clock_countdown`、“福袋 02:35 后开奖”→155s；`test_chinese_countdown`（还剩2分35秒→155、45秒→45、1小时2分3秒→3723）；`test_bare_number_is_not_countdown`；`test_watch_duration_is_not_countdown`
- AssessmentTests（7）：`test_iphone_without_exclusions_is_eligible`；`test_redmi_and_xiaomi_are_eligible`（**与现行规则冲突**）；`test_redmi_with_watch_time_is_skipped`；`test_non_iphone_is_skipped`（耳机）；`test_watch_time_is_skipped`（iPhone+观看5分钟→SKIP）；`test_paid_and_fan_group_need_confirmation`；`test_missing_countdown_is_incomplete`
- SchedulingTests（4）：`test_rank_by_opening_then_participants`；`test_cadence_uses_median_interval`；`test_lead_time_defaults_then_calibrates`（默认 7.5s；样本 [3,4,5,6,12]→14s）；`test_schedule_returns_before_opening`

`test_runner.py`（17 个，FakeAdb + 脚本化 OCR 模拟）：
- EligibilityTests（6）：`test_iphone_eligible`；`test_redmi_and_xiaomi_eligible`、`test_redmi_observation_is_eligible`（**与现行规则冲突**）；`test_other_prizes_not_eligible`（拍立得/CCD/Pocket4）；`test_redmi_with_watch_time_is_skipped`；`test_paid_condition_needs_confirmation`
- GapTests（2）：`test_gap_over_two_minutes_scans`；`test_short_gap_goes_direct`（只测 `gap_action()` 纯函数）
- ParsingTests（3）：参与人数解析（万/plain/缺失）
- ParticipationTests（2）：`test_one_tap_comment_success`（模拟）；`test_button_failure_never_types_manually`（10 次同一面板、无按钮→`"action_failed"`，断言零次 `input text`）
- TokenSavingTests（3）：降采样（程序生成的 3120×1440 全白图）、RapidOCR 置信度过滤、UI dump 解析（手写 2 行 XML）
- LedgerTests（1）：`test_participation_row_shape`（参与行格式）

有测试覆盖：倒计时 4 种解析；iPhone/红米/小米判 ELIGIBLE；非 iPhone 跳过；观看时长跳过；付费/粉丝团→需确认；无倒计时→不完整；按开奖时间+人数排序；间隔中位数估计；提前量默认 7.5s 与纯函数校准数学；排队返回时间；空档 ≥120s 扫房 / <120s 直去；参与人数解析；一键评论成功路径（模拟）；按钮失灵不手动输入（模拟）；截图降采样+裁切；RapidOCR 置信度过滤；UI dump 文本/坐标解析；台账参与行格式。

无测试覆盖：小米/红米现判 SKIP（且现有测试断言相反）；人数三连降→5 小时跳过（复盘 §d.3：该逻辑无单元测试，且追踪期内从未触发）；`verify_opening()`、`check_result()`（无测试，且是死代码）；08:33 “连续失灵 3 次放弃、不重进”（`COMMENT_TAP_RETRIES = 3` 常量存在，但失灵 3 次后直接返回且不触发 `reenter_once()` 尚未实现，复盘 §g.3.7 列为待修）；`append_participation()` 去重（无测试、无实现）；按房间名从关注页进房 / 退回关注页（函数不存在）；真实面板/真实 UI dump（测试只用全白合成图、2 行手写 XML、脚本化 OCR 文本；RapidOCR 与 Tesseract 坐标缩放不一致风险无测试，复盘 §b.3 标注“推算，未实测验证”）；`check_result()` 的 `min(wait, 30.0)` 截断、`RESULT_POPUP_*`、`GAP_SCAN_TARGET_SECONDS` 等常量（部分定义后未使用）。

### 5.2 分层执行现状（严格区分）

| 层 | 状态 | 证据 |
|---|---|---|
| 静态检查（lint / 类型检查 / CI） | **未执行** | 仓库无 ruff/mypy/flake8/pylint/pyright 配置或记录；`requirements.txt` 与 `ARCHITECTURE.md:45` 只写“没有 pytest 依赖；不要用 pytest” |
| 单元测试（32 个） | **据记录执行过并通过** | MEMORY.md（2026-12-07 20:04）：“32 个单元测试全过（系统 Python 和 venv 各跑一遍）”；README L66 同款表述。**本次只读审查，未重跑** |
| 模拟测试（FakeAdb + 脚本化 OCR） | **据记录执行过** | 即 `test_runner.py` 的 17 个测试的一部分，与单元测试同一套运行；同上证据 |
| ADB 真机测试（自动化） | **未执行** | 无自动化真机测试记录；`ledger.md` 与 `docs/OPERATIONS.md` 中无执行器实跑记录（仅 OPERATIONS L5 提及 `--help`、L49 有 import 示例）；复盘 §g.4 把“单房 `--once --dry-run` 再实跑”列为新机切换待办 |
| 多房真机测试 | **未执行** | 无多房自动测试；多房覆盖来自人工直播抽奖，不是测试 |
| 连续自动真机测试 | **未执行** | 无连续自动运行记录；12-06 晚 / 12-07 白天 / 12-07 晚 / 12-08 早均为人工值守、逐轮人工 ADB 操作（Muse 指挥、看截图、手动点按），非无人连续自动运行 |
| 手动真机实测（非测试套件） | **执行过** | RapidOCR 在 3 张真实福袋面板实测（执行器 docstring L29–31；王一楠裁切 ~2.0s、全图 ~4.8s，彩虹夫妇 ~4.1s，置信度 0.95–1.00）；Tesseract 在王一楠面板实测（MEMORY.md 2026-12-07 19:38；裁切 ~3.3s、全图 ~6.5s）；70 轮真机直播参与（人工，复盘 §a.1） |

**单房 / 多房 / 连续自动三层验收现状**：三层均无自动化真机测试。单房测试的 7 个环节（识别直播间、判断奖品、判断参与条件、执行参与、确认参与成功、写入台账、开奖结果回查）中，前 5 项有模拟/单元覆盖或人工实测，第 6 项写入台账只有行格式测试、无去重测试，第 7 项结果回查无测试且函数未接入主流程。多房测试（按主播名导航、验证身份、正确切换、避免重复参与和串房）无测试、无实现。连续自动测试（连续执行、异常恢复、超时处理、失败退出、停止条件）无测试、无记录。**没有实际执行的测试不得写成通过；没有真机验证的功能不得宣称已经可用。**

---

## 6. 分阶段修改计划（待用户确认后执行）

### 第二阶段：P0 修复
改动文件：
- `douyin_fudai_runner.py`：`ELIGIBLE_PRIZE_RE` 去掉小米/红米（只留 iPhone/苹果）；`check_eligible()` 理由文案同步；模块 docstring/注释的 10:36 扩大版改为 20:03 只抽 iPhone；新增小米/红米 2 小时窗口机制（用户说要抽时起计时，2 小时后自动恢复只抽 iPhone，状态须可持久化/可审计，不得只放内存）；删除 `main()` L903 的无条件 `idle_browse(60.0)`，改为 08:33 空档规则（只扫房，扫到下一轮开奖前 2 分钟再进房；确认无在播 iPhone 房才刷视频）；`participate()` 失灵 3 次后写台账记次并显式标记放弃该轮
- `statistics_core.py`：`_XIAOMI_RE` / `assess()` 去掉小米/红米 ELIGIBLE 判定；与 runner 口径一致
- `test_runner.py`、`test_statistics_core.py`：把断言红米/小米 eligible 的 3 个测试改为断言 SKIP，并新增测试：2 小时窗口到期自动恢复、连续失灵 3 次放弃不重进、空档不调用 `idle_browse`
- `docs/RULES.md`：全文按台账顶部 12-08 规则重写，版本号更新，删除小米/红米可抽、失灵重进、助手入口、轮次之间刷视频、看板同步等过时说法，补 2 小时窗口、3 次放弃、空档只扫房、森觅美学排除、全部记录、华为停抽
- `README.md`：设备改为待新机（Mate 20 Pro 已停抽）、累计改为 70 轮、补 2 小时规则、删看板同步说法
- `docs/DEVICE.md`：标注 Mate 20 Pro 已停抽、全部参数为旧机值，待新机重测（不编新机参数）

预期测试证据：32 个单元测试（改后数量如有增减如实报）在系统 Python 与 `.venv-rapidocr` 各跑一遍，附实际输出；`git` diff 摘要；推送后提供真实 Commit ID。未解决问题如实列出。

### 第三阶段：P1 修复
改动文件（按优先级）：
- `douyin_fudai_runner.py`：`scan_room()` 接入 `verify_opening()`（两次截图约 25 秒、误差 ≤10 秒，否则开奖时间标“约”）；`run_round()` 接入结果回查调度（待查轮次登记，在空档里走首页左上角消息通知回查，`open_messages_and_check_assistant()` 改为读通知列表本身、不点进「超级福袋助手」会话；`check_result()` docstring 同步改）；修复 30 秒截断（等待时间按实际开奖等待，不用 `min(wait, 30.0)` 截断，弹窗窗口按 5–20 秒）；新增按主播名从关注页进房并验证主播身份的函数并接入 `scan_follow_list()` / `run_round()`；`append_participation()` 加去重（主播＋参与时间/开奖时间），结果回查更新原记录不重复追加；`run_round()` 的 `lead` 改为调用 `calibrated_lead_seconds()`（先接通 `latencies` 采集点，再调函数，不得只改注释）
- `statistics_core.py`：`assess()` / `estimate_cadence()` 如仍不用，明确删除或接入，不得留死代码声称已实现
- `build_fudai_xlsx.py` / `build_excel.py`：二选一明确现行脚本，数据源改回读台账 `ledger.md`（不再读 `/tmp` 看板导出 JSON），输出路径统一
- 文档：`docs/OPERATIONS.md`、`docs/LEDGER.md`、`docs/TROUBLESHOOTING.md` 同步修正入口、二次核实、回查、去重说法；删除“已接通”的虚假描述，改为如实标注接入状态

预期测试证据：同第二阶段的单元+模拟测试输出；单房测试 7 环节逐项证据（模拟+人工实测分开写）；多房测试在有真机前不得写成通过；推送后提供真实 Commit ID。

### 第四阶段：P2 及文档收尾
改动文件：
- 新机参数：新机到货实测后（启动、进房分段、截图往返、UI dump 耗时、面板自动关闭窗口、结果弹窗窗口、提前量 p90+2s，≥5 个样本前沿用 7.5 秒）再写参数；未实测前不得把 Mate 20 Pro 参数搬到新机，不得编 Ace 6 参数。`SCREEN_W/H`、图标坐标、耗时常量改为按设备配置注入或明确标注旧机值
- `docs/ARCHITECTURE.md`、`docs/DASHBOARD.md`、`config/GOAL.md`、`config/cron-*.md`：修正测试数 29→32、OCR 默认 RapidOCR、runonce 非每天、同步机制；`DASHBOARD.md` 与 `cron-dashboard-sync.md` 标注作废/归档（不删除历史记录）；`cron-morning-start.md` 标注已执行、失效
- 完善：`latencies` 校准数据采集、人数三连降→5 小时跳过测试、重复扫描/效率/失败原因统计、静态检查配置（如用户同意新增）
- 最终验收报告：单房/多房/连续自动三层逐项写明静态检查、模拟、单元、ADB 真机、多房真机、连续自动真机的实际执行情况；未执行的写未执行

每阶段完成后均推送到 GitHub main 分支并提供真实 Commit ID；不得为让测试通过而改测试预期迁就旧代码；只改真正进入主流程的代码；不擅自恢复看板或同步任务；不擅自充值、付费、送礼或领奖填地址。

---

## 7. 未核实项（诚实标注）

- Git 历史两个大快照 diff 的未读尾部（`12b08a9`、`b980e86` 的 ledger/SKILL/HTML 部分）未直接读到，安全结论以当前版全量 grep 干净为兜底
- GitHub 代码搜索返回 `incomplete_results: true`，搜索 0 命中不等于绝对无遗漏
- 32 个单元测试本次未重跑，“通过”引自 2026-12-07 20:04 的既有记录
- 新手机型号、订单、付款未核实；Ace 6 只是复盘与 MEMORY 中的首选，未确认到货型号
- `estimate_cadence()`、`gap_action()`、`stat_section()` 的死代码状态已按 grep 核实；`track_room` 人数三连降逻辑的触发情况引自复盘，未逐行重核
