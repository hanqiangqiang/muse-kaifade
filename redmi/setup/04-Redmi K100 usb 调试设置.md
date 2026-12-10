# Redmi K100 usb 调试设置

- chat_id：e429af9d-f3fc-4914-a675-7b7d18d3ac5e
- 是否主窗口：否
- 是否归档：否
- 导出时间：2026-12-09
- 消息条数统计：用户 12 条 / Muse 14 条，共 26 条
- 时间说明：以下时间均为北京时间（UTC+8），由 read_messages 返回的 occurred_at_ms 换算

## 用户 · 2026-12-09 15:54:19
红米 k100 到了 usb 调试安全设置要开么

## Muse · 2026-12-09 15:54:45
要开，必须开。

小米 / 红米这个开关就是管模拟点击的，不开的话 ADB 能连上、能截图，但 `input tap` 点按会被系统拦住，福袋点不动。

开法：设置 > 更多设置 > 开发者选项，先开 **USB 调试**，再开 **USB 调试（安全设置）**，弹确认就点允许，可能要登一下小米账号验证。

顺带把 **无线调试** 也开了，K100 有这个开关，之后就不用每次插线，Tailscale 走无线就行。USB 安装不用开。

注意一下：开了之后别插陌生电脑，只连你自己的 Mac 就行。

开完插上 Mac 跟我说一声，我帮你跑 `adb devices` 授权，测一下点按灵不灵。

## 用户 · 2026-12-09 15:58:38
还是要插线的是吧

## Muse · 2026-12-09 15:58:49
对，第一次还是要插一下。

插一次是为授权 + 开通：连上 Mac，手机上点允许调试，Mac 上跑一遍 `adb tcpip 5555`，之后拔掉就能走 Tailscale 无线连了，不用一直插着。

重启后会失效，到时再插一次就行，华为那台也是一样的规矩。

你插好线跟我说一声，我帮你走一遍。

## 用户 · 2026-12-09 15:59:19
插上了

## Muse · 2026-12-09 15:59:26
好，先在 Mac 终端里跑一下这个，确认 platform-tools 还在：

`ls ~/Downloads/platform-tools/adb`

跑完把结果贴给我，我再给你下一步。

另外看一眼手机，插上后有没有弹出“允许 USB 调试吗？”，有的话点允许。

## 用户 · 2026-12-09 15:59:44
Last login: Wed Dec  9 00:26:56 on ttys000
hanqiang@hanqiangdeMacBook-Air ~ % ls ~/Downloads/platform-tools/adb
/Users/hanqiang/Downloads/platform-tools/adb
hanqiang@hanqiangdeMacBook-Air ~ %

## Muse · 2026-12-09 15:59:48
在，路径没问题。下一步看手机认出来没有：

```
cd ~/Downloads
./platform-tools/adb devices
```

跑完把结果贴给我。

如果列表里是 `unauthorized`，就是手机上还没点允许，手机上点一下“允许 USB 调试”再跑一次。

## 用户 · 2026-12-09 15:59:56
Last login: Wed Dec  9 00:26:56 on ttys000
hanqiang@hanqiangdeMacBook-Air ~ % ls ~/Downloads/platform-tools/adb
/Users/hanqiang/Downloads/platform-tools/adb
hanqiang@hanqiangdeMacBook-Air ~ % cd ~/Downloads
./platform-tools/adb devices
List of devices attached
e6883e00	device

hanqiang@hanqiangdeMacBook-Air Downloads %

## Muse · 2026-12-09 15:59:59
认到了，`e6883e00 device`，这就是红米这台，已授权。

下一步开无线 ADB 端口，还是在这个目录跑：

```
./platform-tools/adb tcpip 5555
```

跑完把结果贴给我，然后就可以拔线了。

## 用户 · 2026-12-09 16:00:13
Last login: Wed Dec  9 00:26:56 on ttys000
hanqiang@hanqiangdeMacBook-Air ~ % ls ~/Downloads/platform-tools/adb
/Users/hanqiang/Downloads/platform-tools/adb
hanqiang@hanqiangdeMacBook-Air ~ % cd ~/Downloads
./platform-tools/adb devices
List of devices attached
e6883e00	device

hanqiang@hanqiangdeMacBook-Air Downloads % ./platform-tools/adb tcpip 5555
restarting in TCP mode port: 5555
hanqiang@hanqiangdeMacBook-Air Downloads %

## Muse · 2026-12-09 16:00:21
好了，5555 端口已开。

现在拔掉线，手机上打开 Tailscale，确认是 Connected，然后把它的 IP 发我，就是那个 `100.xxx` 开头的地址。

我拿到 IP 就从这边接过去。

## 用户 · 2026-12-09 16:01:12
[image:image/jpeg workspace/user/files/3797EA44-A093-419C-A396-16EB378BBDAB-photo-8E588257-FB6F-4612-9BDE-B3EE0F3A7DED.jpg]
[image:image/jpeg workspace/user/files/C93B62AA-A5C6-4E5F-9ADB-DF6E8016CD0F-photo-C06938A7-F0DB-4B47-86D8-93E113BD46E3.jpg]

## 用户 · 2026-12-09 16:02:04
你连上了吗

## Muse · 2026-12-09 16:02:12
连上了。

红米 K100，Tailscale `100.79.66.116`，ADB 已经通了，型号 M786BC，安卓 17，屏幕 1280×2772。

刚截了一张图验证过，就是你手机上现在那个 ace-6 详情页，生成 0.7 秒、传回来 2.3 秒，比一加快多了。抖音也已经装好了。

下一步你要我先测一下点按灵不灵，还是直接打开抖音开始抽？

## Muse · 2026-12-09 16:02:26
补充一下：主聊那边也已经接通了，就是同一个 100.79.66.116，转发器和 ADB 都通了。

点按测试和福袋坐标重测在主聊 / 测试窗口继续，这里我就不重复点了，免得两边抢同一台手机。你在那边看进展就行。

## 用户 · 2026-12-09 16:02:27
你先测测吧

## Muse · 2026-12-09 16:02:45
好，我先测点按。正在拿界面看返回键的位置，测完截张图给你看有没有反应。

## Muse · 2026-12-09 16:04:22
测完了，点按是通的。

点了左上角返回箭头（78, 255）一次就回来了，从 ace-6 详情页回到了 Tailscale 列表，16:03 的截图就是证据，USB 调试安全设置没白开。

## Muse · 2026-12-09 16:04:23
另外两个实测：
- 截图很快，生成 0.7 秒、传回来 2-5 秒，比一加那台快得多
- `uiautomator dump` 在这台上会失败，69 秒才报错，以后认按钮走截图加坐标，别靠 dump

要我现在打开抖音，测一下福袋面板的点按吗？

## 用户 · 2026-12-09 16:04:53
termux 我也装了

## Muse · 2026-12-09 16:05:18
收到了，核实过了，Termux 0.118.3 已经在红米上了。

这台就先不用走 Termux 本地 OCR 那套了：华为那台装完实测本地读要 17 秒还读不出倒计时，红米现在截图传回来才 2-5 秒，直接走 ADB + 云端 RapidOCR 更快。Termux 先留着当备用，万一以后传图变慢再装 tesseract。

那我就直接用红米开始抽了，先打开抖音扫关注页，看现在谁在播、有手机袋子。

## 用户 · 2026-12-09 20:50:46
redmi现在在抽吗

## Muse · 2026-12-09 20:51:09
在抽，红米现在就是执行机。

刚查的：ADB `127.0.0.1:15560 device` 在线，台账最新一轮就是红米的：

- 20:44 刘媛媛红米 14C 参加成功，约 20:44:22 开奖，白天第 49 轮，累计 122
- 20:49 罗拉密码 MacBook Neo 也参加成功了，约 21:00:55 开奖，这是你定的非手机例外，不计入 122 里

现在这个点它不在房里，是两轮中间：刚从罗拉房出来，下一轮刘媛媛约 20:59，罗拉那轮约 21:00:55 开，两轮只差约 1 分半。

华为在线当备用，没在抽。

## 用户 · 2026-12-09 20:52:59
你刚才有巡房吗

## Muse · 2026-12-09 20:53:13
有，刚巡过，20:47 那一圈，台账里记着：

关注页看了两屏，共 10 个在播：陈三废姐弟、韦雪、刘媛媛、张白鸽、罗拉密码、琦儿他们。

然后就去了罗拉房，20:49 参加成功一轮 MacBook Neo，约 21:00:55 开奖，结果待查。

现在没在巡，是在等下一轮，刘媛媛约 20:59。

## 缺失说明

- 正文只含 user（用户）与 assistant（Muse）角色的消息；另有 4 条 developer 角色条目未写入正文、不计入统计，包括 1 条技能更新提示、2 条后台任务交接、1 条浏览器工具指引。
- 图片消息在原文中以 `[image:...]` 占位形式保留，未嵌入图片本体（2026-12-09 16:01:12 用户发了 2 张截图）。
- read_messages 返回 has_more=false，已翻到底；本窗口共 15 个 turn。
- 终端粘贴内容的行末空格与制表符按显示效果还原，可能与原文有细微出入。
