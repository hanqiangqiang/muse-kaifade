# 设备接通（DEVICE）

> 执行机：闲置华为 Mate 20 Pro（LYA-AL00），HarmonyOS 3.0.0，麒麟 980，
> 6GB 内存，128GB 存储，屏幕 3120×1440（逻辑分辨率用 HD+ 覆盖 720×1560）。
> 抖音包名 `com.ss.android.ugc.aweme`，账号已登录。
> 网页版、Mac 版抖音看不到福袋倒计时，官方 CLI 没有直播间 / 福袋命令，
> 安卓模拟器有设备指纹风控风险，所以必须用这台真机。
>
> **隐私**：不要在任何文件、截图说明或聊天记录里写手机的 IMEI / MEID、
> 手机号、短信验证码。内网地址只在操作时使用，不公开。

## 1. 准备工作（一次性）

- 手机装 Tailscale（APK 官方下载：https://pkgs.tailscale.com/stable/tailscale-android-universal-1.106.4.apk），
  登录并保持 Connected。建议在应用启动管理里设为手动管理、允许自启动、始终开启 VPN。
- Mac 上装 platform-tools（`~/Downloads/platform-tools`），确认 `adb` 可执行。
- 手机开 USB 调试，USB 连 Mac，手机上点允许调试。

## 2. 首次接通：USB → tcpip → Tailscale

HarmonyOS 3 **没有“无线调试”开关**，只能走这条路：

```bash
cd ~/Downloads
./platform-tools/adb devices          # 看到设备，状态 device
./platform-tools/adb tcpip 5555       # 切到网络 ADB 模式
# 拔掉 USB 线
```

然后手机上确认 Tailscale 已启动并 Connected，再从电脑经 Tailscale 连 5555 端口：

```bash
python3 adb_tailscale_forward.py <手机 Tailnet IP> 5555
adb devices                            # 应看到设备，状态 device
```

- VM 的 adb 密钥与 Mac 不同，首次连上后手机会再弹一次 USB 调试授权，在手机上点允许。
- 关键顺序：**手机上 Tailscale 必须先启动并 Connected**，否则转发器连不上 5555，
  会报 proxy CONNECT 失败。

## 3. 重启后恢复（每次重启都要做）

| 情况 | 恢复办法 |
| --- | --- |
| 服务 / 机器重启，转发器进程没了 | 重跑 `adb_tailscale_forward.py`（手机本身没重启时不用动 USB） |
| 手机重启 | tcpip 模式被清除：重新插 USB 跑 `adb tcpip 5555`，再拔线；手机上再确认一次 Tailscale Connected 和调试授权 |
| 手机自己灭屏 / 锁屏 | `adb shell input keyevent 26` 唤醒 + 上滑；再跑 `adb shell svc power stayon true` |
| 手机反复重启 / 进 eRecovery | 先停下来查稳定性（是否过热、是否充电异常），不要反复重连；曾有一次进 eRecovery 后自行恢复并重新 USB 连接 |

## 4. 日常检查清单

- `adb devices`：设备在、状态 `device`。
- 截图能正常回传（每次往返约 3.5–8.6 秒）。
- `adb shell svc power stayon true`（充电时保持亮屏）。
- 手机充电中、电量充足。
- 抖音已登录，进关注页能看到在播房间。

## 5. 实测延迟（不要凭感觉改）

- 抖音启动黑屏约 14 秒。
- 进房到看到福袋面板约 23 秒（房间加载约 8 秒 + 图标约 10 秒 + 面板约 5 秒）。
- 每次截图往返约 3.5–8.6 秒。
- 福袋图标出现可慢到 40 秒以上；面板约 1 分钟无操作自动关闭。
- 提前量：5–10 秒已证明不够，按实测重校（见 `statistics_core.calibrated_lead_seconds`）。

## 6. 备选方案（都已评估，不采用）

- iPhone 6 Plus：最高 iOS 12.5.7，新版抖音要求 iOS 13+，只能装旧版，1GB 内存，
  半越狱需电脑重启激活，不适合做执行机。
- 备用 iPhone 远程点击（Pal Again / iCTRL）：无法点按其他 App 或维护成本高。
- VM 安卓模拟器：无 KVM，设备指纹风控风险。
- Mac 抖音 App / 网页版：看不到福袋倒计时。
- 抖音官方 CLI：无直播间、福袋、购物车或倒计时命令。
