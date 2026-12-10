# GitHub 项目对照（2026-12-05 检索）

## 最接近需求
- 123123jb/douyin-fudai-automation：横向遍历关注主播头像收集直播间、核对主播名、不在未关注房间参与；进房等福袋，剩余 15–180 秒且条件可执行时参与并蹲守到归零；默认跳过评论（可授权一键评论），跳过付费、粉丝团、钻石、送礼；uiautomator2 + Tesseract/PaddleOCR；快速截图均值 1.208 秒 vs ADB PNG 2.469 秒。差异：不走购物车入口、只验证超级福袋版式、长倒计时直接跳过而非统计排序后返回、不查中奖/不领奖、默认本机 USB 连接。
- pokemonzlj/douyin_guaji：原项目，抖音直播间福袋挂机，内容筛选和倒计时筛选。
- zhouajiew/dy_lottery_helper：网页 Playwright + API 发现直播间、历史记录、风控状态机；有 VIP 服务器依赖，资料较旧。
- DouyinEX（Greasy Fork 油猴）：网页版自动抢免费福袋，跳过付费粉丝团；受网页版登录/面板限制。
- jijiang2333/DY778：iOS 抖音插件注入，当前前台房间福袋助手；需注入环境，只处理当前房间。

## 安卓远程控制
- romit07/android-home-server：闲置安卓 + Tailscale + 无线调试 ADB，adb tcpip 5555 固定端口；重启后失效需重开。
- CyberSealNull/claude-hand-android：Tailscale + 无线调试跨地域控制，含小米 HyperOS 保活坑。
- bloooi/remote-adb-tailscale-skill：无线调试配对后切 5555 的完整流程。
- pueblokc/android-remote-adb-tailscale（文章提及）：Tasker 开机开无线调试 + Termux:Boot 自连切 5555，解决重启失效。

## 识别与速度
- openatx/uiautomator2 + RapidOCR/PaddleOCR/Tesseract：截图 OCR 读奖品、倒计时、条件。
- pilotdroid：自研持久协议，宣称比 uiautomator2 快数倍，未验证。
- Open-AutoGLM：多模态模型操作安卓，通用但慢，不适合秒级调度。

## 直播数据并行统计
- leriocn/DouyinLiveWebFetcher、cv-cat/DouYin_Spider：WebSocket + protobuf 抓弹幕/礼物/人数，可多房间并行；福袋消息类型未确认，需 cookie 和签名维护。

## 没有现成方案的部分
- 从购物车读福袋倒计时的入口自动化。
- 只抽 iPhone + 全量统计排序 + 历史开奖节奏预判 + 空档刷短视频 + 临近返回的组合调度。
- 中奖检查与自动领奖。
- 与 Muse 后台的直接集成（需自建 Tailscale ADB 桥接和调度层）。

## 注意
- 第三方代码运行前需审计，不直接在主力账号上盲跑；抖音风控和账号风险始终存在。
