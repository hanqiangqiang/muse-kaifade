# 安卓机接通清单（抖音福袋）

> 更新 2026-12-06：Mate 20 Pro 是 HarmonyOS 3，开发者选项里**没有「无线调试」开关**，配对码路线不适用。已实测走通的是 USB 切 TCP 路线（见下）。旧版清单里写无线调试的部分已废弃，不要再按它操作。

## 设备现状（2026-12-06 11:40–11:55 实测）
- 型号：华为 Mate 20 Pro（LYA-AL00），HarmonyOS 3，已恢复出厂设置过一次。
- Tailscale 已用微软账号登录，设备名 `lya-al00`，曾显示 Connected。
- Mac 上 platform-tools 已下载到 `~/Downloads/platform-tools`，USB 调试已授权，`adb tcpip 5555` 在 11:40 成功执行过一次（`restarting in TCP mode port: 5555`），拔线后经 Tailscale 连显示 `offline`，随后手机又自行重启。
- **不稳定是当前最大问题**：今天已多次自行重启，还进过一次 eRecovery。重启后 Tailscale 连接和 ADB 的 5555 端口都会掉。

## 用户在安卓机旁操作（首次接通 / 每次重启后恢复）
1. 手机插着充电器，确认已开机并解锁一次（重启后应用自启动要先解锁）。
2. 打开 Tailscale，确认显示 Connected；没连上就等一两分钟再看。
3. 手机用 USB 连 Mac，调试方式选**仅充电**（已开「仅充电模式下允许 ADB 调试」）。
4. Mac 终端里跑（已在 `~/Downloads` 下解压好 platform-tools）：
   ```
   cd ~/Downloads
   ./platform-tools/adb devices
   ```
   看到 `S2D7N19531002281 device`（不是 `unauthorized`）再跑：
   ```
   ./platform-tools/adb tcpip 5555
   ```
   看到 `restarting in TCP mode port: 5555` 后拔掉线，告诉 Muse。
5. 手机弹「允许 USB 调试」时勾上「始终允许」再点允许；`adb devices` 显示 `unauthorized` 就是还没点允许，拔插一次再试。

## 重启后自动重连 Tailscale（只能解决一半问题）
设置分三处：
1. **应用启动管理**：设置 → 应用和服务 → 应用启动管理 → Tailscale → 改成手动管理，把自启动、关联启动、后台活动都打开。
2. **电池优化**：设置 → 应用 → Tailscale → 电池，改成允许后台活动，别让系统杀它。
3. **始终开启 VPN**：设置 → 更多连接 → VPN → Tailscale 旁边的齿轮 → 打开「始终开启 VPN」。
- 限制：这样只能让 Tailscale 重启后自动连上；**ADB 的 5555 端口重启后照样会掉**，每次重启后都必须再插一次 USB 跑 `adb tcpip 5555`，Muse 才能重新连上。

## 稳定性测试（再跑 tcpip 之前先做，别白折腾）
- 手机插着充电器放 10 分钟不动，观察还 restart 不 restart。
- 插着电还一直重启 → 大概率是电池或系统本身撑不住了，**不适合长期挂着抽福袋**，到时再换别的办法，不要再反复跑 tcpip。
- 插着电能稳住 → 再按上面步骤跑 `adb tcpip 5555`，然后 Muse 接管做延迟实测。

## Muse 这边已准备
- 转发脚本 `adb_tailscale_forward.py` 已写好；用法：`python3 adb_tailscale_forward.py <手机 Tailscale IP> 5555`，再 `adb connect 127.0.0.1:15555`。
- 注意：手机一重启，转发进程就会断、日志报连不上 5555 端口；每次手机恢复后都要等用户重新跑完 `adb tcpip 5555` 再重连。
- 统计与调度核心已完成并通过 13 个单元测试（`statistics_core.py`）：可解析倒计时、只保留 iPhone、跳过观看时长要求、按开奖时间排序、预判历史节奏、校准提前量。接通后先做延迟实测：进直播间 → 加载 → 打开购物车 → 福袋可见 → 点击生效，记录到台账延迟统计表，再校准 5–10 秒提前量。

## 规则提醒
- 只抽奖品为 iPhone（任何型号）的福袋；有观看时长要求的不抽。
- 付费、加粉丝团规则未确认前，不付费、不加付费粉丝团。
