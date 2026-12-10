# 代码组织（ARCHITECTURE）

> 每个脚本 / 模块干什么、怎么跑、怎么测。
> 依赖只有 Python 3 标准库 + `adb` + 可选的 `tesseract`（OCR 用）。

## 模块一览

| 文件 | 干什么 | 依赖 |
| --- | --- | --- |
| `douyin_fudai_runner.py` | 执行器：完整执行循环（接通 → 扫描 → 评估 → 参加 → 回查 → 落账）。唯一会碰手机和抖音的模块 | `statistics_core`、`adb`、OCR（默认 RapidOCR，Tesseract 回退） |
| `statistics_core.py` | 决策核心（纯函数，无 I/O）：倒计时解析、条件识别、评估、按开奖时间排序、轮次间隔估计、提前量校准、排队 | 仅标准库 |
| `test_statistics_core.py` | 决策核心的 15 个单元测试 | `unittest` |
| `test_runner.py` | 执行器的 14 个单元测试（用假 ADB + 脚本化 OCR，不碰真机） | `unittest`、`unittest.mock` |
| `adb_tailscale_forward.py` | ADB-over-Tailscale 转发器：把本地 ADB 连到手机的 5555 端口。代理凭证只从环境变量读，不打印、不落盘 | 仅标准库 |
| `statistics-core.md` | 决策核心的说明（13 个测试通过时的版本记录；现为 15 个） | — |
| `android-setup.md` | 安卓机接通步骤清单 | — |
| `skills/android_adb_tailscale_control/SKILL.md` | ADB 操控的操作手册（给操作者 / bot 读的步骤版） | — |
| `github-research.md` | 第三方福袋自动化项目调研（仅调研，未采用；用前须先审计代码安全） | — |
| `ledger.md` | 台账（唯一真相源） | — |
| `forward.log` | 转发器运行日志（现场记录） | — |

## 怎么跑

```bash
# 1) 接通手机（见 docs/DEVICE.md）
adb devices
python3 adb_tailscale_forward.py <手机 Tailnet IP> 5555

# 2) 跑一轮（只打印计划，不点按）
python3 douyin_fudai_runner.py --rooms 王一楠,彩虹夫妇,琦儿 --dry-run

# 3) 正式跑（到 12:00 停）
python3 douyin_fudai_runner.py --rooms 王一楠,彩虹夫妇,琦儿 --until 12:00

# 4) 只跑一轮就停 / 只跑单个房间（调试）
python3 douyin_fudai_runner.py --rooms 王一楠,彩虹夫妇 --once
python3 douyin_fudai_runner.py --room 琦儿 --once --dry-run
```

## 怎么测

```bash
python3 -m unittest test_statistics_core test_runner -v
# 89 个测试（决策核心 15 个 + 执行器 74 个），应全部通过。
# 没有 pytest 依赖；不要用 pytest。
# 另用 RapidOCR venv 各跑一遍：
# .venv-rapidocr/bin/python -m unittest test_statistics_core test_runner
```

## 关键设计

- **决策与执行分离**：`statistics_core` 是纯函数，不管手机；
  `douyin_fudai_runner.py` 管手机和抖音，决策调 `statistics_core`。
- **OCR 是接缝**：执行器通过 `OcrBackend` 读屏，默认用 tesseract（`chi_sim+eng`）。
  没装 tesseract 时执行器拒绝猜测，直接报错退出；换 OCR 后端只需实现
  `text(png) -> str` 和 `find(png, needle) -> (x, y) | None`。
- **坐标是实测值**：福袋图标 (55,255)/(140,255) 等坐标对应 720×1560 逻辑屏，
  来自真机实测；换手机要重测。
- **安全默认**：手动输入指定评论、付费、领奖、点赞 / 评论 / 关注，
  默认全部不做；只有规则明确授权的才做（见 `docs/RULES.md`）。
- **规则分层**：`statistics_core.assess()` 是保守原语（付费 / 粉丝团 / 评论条件
  一律先标 NEEDS_CONFIRMATION）；执行器的 `check_eligible()` 在此之上应用
  现行授权（免费加粉丝团已授权、一键评论是批准方法），
  并应用 2026-12-08 17:18 的奖品范围：**只要是手机就抽**（iPhone、小米 /
  红米、其他品牌手机都抽；平板、相机等非手机仍跳过）。小米 / 红米 2 小时
  临时授权机制已随该决定作废，代码与测试里不再有授权入口。
- **台账追加写**：执行器只向 `ledger.md` 追加参与记录行，不改写历史。

## 同步机制（代码层面）

- 看板同步没有独立脚本：靠定时任务每 5 分钟对账（配置见 `config/cron-dashboard-sync.md`），
  调看板发布的 `recordRound` / `setParticipationResult` 动作补记与更新。
  对账逻辑写在任务说明里，不在代码文件里。
- 看板本身是 Muse 内置应用，不在本仓库；本仓库只放它的设计与字段说明
  （`docs/DASHBOARD.md`、`docs/dashboard-spec.html`）。
- 晨间启动靠定时任务（配置见 `config/cron-morning-start.md`），每天 08:00 启动执行。

## 不在本仓库的东西（及原因）

- **手机截图**（`shots/`，数百张、约几百 MB）：二进制文件，GitHub 文本推送通道传不了；
  且截图是执行过程证据，不是执行所需材料。需要时从执行机本地取。
- **Tailscale APK**（103MB）：官方公开下载，
  https://pkgs.tailscale.com/stable/tailscale-android-universal-1.106.4.apk
- **27 页完整项目文档的 PDF 版**：内容与 `docs/抖音福袋整理-完整项目文档.html`
  完全一致，PDF 是二进制，传的是同一内容的 HTML 版。
- **用户提供的两份看板设计 PDF**（ChatGPT / Grok）：二进制；版式已借鉴进看板，
  里面的数字是编的示例，不可作数据源。
- **看板应用代码**：在 Muse 内置应用里，不在文件系统上，无法导出为源码。
