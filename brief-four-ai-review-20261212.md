# 抖音福袋抽奖系统审查请求（2026-12-12 晚）

请你审查并质疑下面这套正在真实运行的系统，提出意见。核心目标只有两个：高效（提高符合条件福袋的参加成功率、缩短发现到参加成功的时间、持续高效率查看直播间）+ 准确性高（不误判奖品、不误点、不错记开奖时间）。不要泛泛而谈，请针对实测数据和代码指出问题、风险和可落地的优化，并按收益排序。明确区分哪些是你的推测、哪些有数据支持。

## 系统现状

- 执行手机：华为 Mate 20 Pro（HarmonyOS 3，720×1560 坐标体系），抖音 App，关注了一批带货直播间。
- 只参加一等奖为 iPhone 或 MacBook 的福袋（两者同级）；其他手机/平板/相机/耳机/家电跳过；有观看时长要求的跳过；某间房本段（08:00-15:00、20:00-01:30）确认奖品非 iPhone/MacBook 就记入本段跳过清单，本段不再去。
- 累计参加成功 254 轮，中奖 0，待查约 60 轮（凌晨 3 点查通知确认结果）。
- 架构：云端 AI（我）做调度决策；家里 Windows 电脑与手机同局域网，Windows 通过 adb（手机 192.168.31.219:5555）操作手机；Windows 本地跑 RapidOCR 识图服务（代码见后），截图留在 Windows，只把文字+坐标返回给我；我经 Tailscale+SSH 隧道调用。Windows 已可被我 SSH 直连操作。
- 福袋入口：进直播间后左上角粉色礼物图标，多数进房后 32-43 秒才出现，有时全程不出现；图标可能只写“待参与”无倒计时，也可能带倒计时数字；旁边常有优惠券/转盘图标，位置会互换，误点会打开优惠券弹窗（只关闭、不领取）。购物车 3C 数码分类里有时也有福袋入口。
- 参加方式：点开福袋页面后一键发评论；有时还要加入粉丝团/付 1 钻石（已授权直接付，超 1 钻石停下汇报）。参加后再次打开福袋页面，读到“任务已完成 等待开奖”+“请勿离开直播间”才算成功，截整图留证，立刻退房不等开奖。

## 当前操作逻辑（今晚起执行）

1. Windows 识图读“正在直播”列表，点头像圈进房（卡片其他位置点不动）。
2. 进房后每约 5 秒识图一次找福袋文字/倒计时，等满约 45 秒没有记无入口退房；购物车只在图标等满约 40-45 秒仍无、本房确认有 3C、距开奖大于 60 秒时才打开，最多滑 1-2 次或 20 秒。
3. 发现真实倒计时立刻记进队列（房间、奖品、由倒计时换算的真实开奖时间）；禁止按“约 5 分钟一轮”推算下一轮（今天刚取消推算，之前推算误差常达数分钟到十几分钟）。
4. 调度按真实开奖时间从近到远：巡房途中发现某间只剩约 2 分钟开奖，立刻停下巡房先参加；参加完回队列按剩余时间重排；无临近开奖再继续巡房。参加过的房间优先级降低，但下一轮发现真实倒计时照样入队。两间撞时间选更近的，另一间记错过。
5. 点福袋点图标中心（倒计时文字上方约 25px），不点文字；点开后识图确认页面真的打开。
6. 图标只写“待参与”立刻点开看真实倒计时，不等数字出现（曾等 65 秒只剩 20 秒错过）。
7. 通道不通先自重起，识图不可用回退截图传回办法，不卡死。
8. 自动抽奖每 30 分钟一轮触发，黄金段 08:00-15:00、20:00-01:30。

## 实测数据（全部为今天 2026-12-12 实测）

### 下午旧办法巡房基线（截图传回）
17 分 27 秒查 10 间，48 张截图，平均约 105 秒/间，参加 0。截图命令合计约 513 秒占 49%，等图标约 295 秒占 28%，合计约 74%；模型看图推算约 6%。

### 傍晚新旧办法对照（同一 Windows 通道）
新办法（少截重复图、不默认走购物车、退房不单独截图）：17 分 30 秒查 8 间参加成功 1 轮，39 张图，约 131 秒/间，截图约 8.6 秒/张。
旧办法：24 分 45 秒查 9 间参加 0，58 张图，约 165 秒/间，截图约 10.2 秒/张。
拉平后新办法每间快约 34 秒（约 20%）；剔除参加开销纯查房快约三分之一。旧办法 5 间无图标全走购物车兜底合计净亏约 6 分钟。

### Windows 本地识图（19:07 打通）
列表页整趟约 3.7-4.2 秒（Windows 截图约 2.1 秒 + RapidOCR 约 0.9 秒 + 通道往返约 1 秒）；直播间内单次平均 5.7 秒（截图 4.5-5.9 秒、识图 1-2.4 秒）；首跑加载模型约 22 秒。截图传回整图 1.3MB 约 8-10 秒/张。
缩小识图（scale=0.5）实测：房间名全读对，但整趟约 4.7 秒不比整图 4.0-4.2 秒快（截图占大头）。

### 今晚识图 vs 截图对照测试（19:36-19:47，控制变量）
同一手机、同一通道、同一组 4 间房（小小101/富牛牛/孙坚/陈赫）同一顺序、45 秒上限、点按同走 Windows、不参加、不走购物车，只变读屏幕办法。
识图：总 191.0 秒，平均 47.8 秒/间，14 次读取，单次 5.7 秒，发现时刻平均进房后 22.6 秒，4/4 发现。
截图：总 349.1 秒，平均 87.3 秒/间，13 张图，单次传回+看图 13.1 秒，发现时刻平均 45.6 秒，4/4 发现。
注意变量未完全消除：截图轮含 AI 看图判断间隔、识图轮脚本自动判断；两轮先后图标时机/轮次不同。
暴露问题：识图点文字坐标打开福袋页面仅 1/4 成功，截图轮点图标中心 4/4；已修正为点倒计时文字上方约 25px。
等图标出现本身没变：识图轮仍等 11.9-32.7 秒才出现福袋文字。

### 识图返回实例（真实）
列表页：正在直播 (359,97) / 小小101 (146,579) / 富牛牛12月 (496,579) / 孙坚 (137,1006) / 陈赫 (510,1003)
刘媛媛房间进房约 14 秒：福袋免费抢 (64,370)
富牛牛房间进房约 20 秒：福袋免费购 (104,498)，另一轮读到倒计时 03:02
小小101 福袋页面：一等奖 iPhone 18 Pro，倒计时 03:46
贾乃亮房间：只有领券相关文字，无福袋文字（与之前无入口一致）

### 已知问题
- Windows 截图本身约 2.1 秒（列表页）到 5.9 秒（直播间），是识图单次耗时大头；adb exec-out screencap 在旧远程路约 30-35 秒，局域网路如上。
- 直接连 Windows tailnet 地址的识图端口会被关（原因未明），走 SSH 隧道通；识图服务由 Windows 计划任务托管，SSH 会话里启动的进程会随会话被杀。
- 华为连接偶发时断时续（手机侧 Tailscale/无线调试掉），服务端重起无效；无线调试重启后掉，需 USB 重跑 adb tcpip 5555。
- 图标与优惠券图标位置互换，截图到点按间隔内图标会换位置（旧办法主要卡点）。
- 现有 Python 执行器进房只等约 9 秒会漏绝大多数 32-43 秒才出现的图标，不能原样整体接管；此前审查结论是先接管确定性低层+影子模式验证。

## 请重点审查的问题
1. 当前逻辑哪里还会漏轮次、误判、误点？按概率×损失排序。
2. 识图单次 5.7 秒、截图占大头，怎么压？（截图方式、区域截取、本地循环、帧差/模板匹配找图标等，哪些在 Windows+adb 条件下真能落地，预期收益多少，正确率风险多大）
3. 把“截图-识图-判断-点按”循环搬到 Windows 本地跑（我只下指令收结果），设计上要注意什么？哪些判断必须留给我、哪些可本地自动？如何验证正确率不降（影子模式怎么设计）？
4. 队列调度：真实倒计时队列+巡房打断的逻辑有没有漏洞？多间临近开奖、参加耗时不确定时怎么排最优？
5. 等图标 45 秒上限、5 秒轮询节奏是否合理？有没有更省的发现方式（购物车、贴纸预筛的正确用法）？
6. 代码审查：下面 bridge 代码的并发、超时、异常、资源泄漏问题。
7. 还有什么我们没想到的高效+准确的做法？

请给出：问题清单（按重要性排序）、每条的依据、具体改法、预期收益、验证方法。不要建议推倒重写，不要建议复杂安全门禁。

## 附：Windows 识图服务代码 bridge.py（当前运行版 v2）
```python
#!/usr/bin/env python3
"""Windows local bridge: adb screenshot + RapidOCR on the Windows PC.

Runs on the user's Windows machine (same LAN as the phone).
Muse reaches it over Tailscale; only text results travel back,
screenshots stay on Windows unless explicitly requested.

Endpoints (header X-Token required):
  GET  /health          -> {"ok": true, "device": "..."}
  GET  /ocr             -> screenshot + OCR: {"ms":..., "lines":[{text,score,box}]}
  GET  /shot            -> PNG screenshot (for key confirmations)
  POST /tap   {"x":..,"y":..}
  POST /swipe {"x1":..,"y1":..,"x2":..,"y2":..,"ms":300}
  POST /key   {"code":4}
  POST /shell {"cmd":"..."}   (adb shell, for probe/recovery)

Config via environment: BRIDGE_TOKEN (required), BRIDGE_PORT (8765),
ADB_SERIAL (192.168.31.219:5555), BRIDGE_BIND (Tailscale IP).
"""
import json
import os
import subprocess
import threading
import time
from urllib.parse import urlparse, parse_qs
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

TOKEN = os.environ.get("BRIDGE_TOKEN", "")
PORT = int(os.environ.get("BRIDGE_PORT", "8765"))
BIND = os.environ.get("BRIDGE_BIND", "100.72.116.52")
SERIAL = os.environ.get("ADB_SERIAL", "192.168.31.219:5555")

_ocr = None
_ocr_lock = threading.Lock()


def get_ocr():
    global _ocr
    if _ocr is None:
        from rapidocr_onnxruntime import RapidOCR

        _ocr = RapidOCR()
    return _ocr


def adb(*args, timeout=30):
    return subprocess.run(
        ["adb", "-s", SERIAL, *args],
        capture_output=True,
        timeout=timeout,
    )


def screenshot_png():
    r = adb("exec-out", "screencap", "-p", timeout=30)
    if r.returncode != 0 or not r.stdout.startswith(b"\x89PNG"):
        raise RuntimeError(f"screencap failed rc={r.returncode} {r.stderr[:200]!r}")
    return r.stdout


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):  # quiet
        pass

    def _auth(self):
        return TOKEN and self.headers.get("X-Token") == TOKEN

    def _json(self, obj, code=200):
        body = json.dumps(obj, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if not self._auth():
            return self._json({"error": "unauthorized"}, 401)
        try:
            if self.path == "/health":
                r = adb("shell", "echo", "ok", timeout=10)
                return self._json(
                    {"ok": r.stdout.strip() == b"ok", "device": SERIAL}
                )
            if self.path == "/shot":
                png = screenshot_png()
                self.send_response(200)
                self.send_header("Content-Type", "image/png")
                self.send_header("Content-Length", str(len(png)))
                self.end_headers()
                self.wfile.write(png)
                return
            if self.path.startswith("/ocr"):
                q = parse_qs(urlparse(self.path).query)
                region = q.get("region", [None])[0]
                scale = float(q.get("scale", ["1"])[0])
                t0 = time.time()
                png = screenshot_png()
                t1 = time.time()
                ox = oy = 0
                img = png
                if region or scale != 1:
                    import io
                    from PIL import Image
                    im = Image.open(io.BytesIO(png))
                    if region:
                        ox, oy, w, h = [int(v) for v in region.split(",")]
                        im = im.crop((ox, oy, ox + w, oy + h))
                    if scale != 1:
                        im = im.resize((max(1,int(im.width*scale)), max(1,int(im.height*scale))))
                    buf = io.BytesIO(); im.save(buf, format="PNG"); img = buf.getvalue()
                with _ocr_lock:
                    result, _ = get_ocr()(img)
                lines = []
                for box, text, score in result or []:
                    xs = [p[0] for p in box]
                    ys = [p[1] for p in box]
                    lines.append(
                        {
                            "text": text,
                            "score": round(float(score), 3),
                            "x": int(sum(xs) / 4 / scale) + ox,
                            "y": int(sum(ys) / 4 / scale) + oy,
                        }
                    )
                return self._json(
                    {
                        "shot_ms": int((t1 - t0) * 1000),
                        "ocr_ms": int((time.time() - t1) * 1000),
                        "lines": lines,
                    }
                )
            return self._json({"error": "not found"}, 404)
        except Exception as e:  # noqa: BLE001
            return self._json({"error": str(e)}, 500)

    def do_POST(self):
        if not self._auth():
            return self._json({"error": "unauthorized"}, 401)
        try:
            n = int(self.headers.get("Content-Length", "0"))
            data = json.loads(self.rfile.read(n) or b"{}")
            if self.path == "/tap":
                adb("shell", "input", "tap", str(data["x"]), str(data["y"]))
            elif self.path == "/swipe":
                adb(
                    "shell", "input", "swipe",
                    str(data["x1"]), str(data["y1"]),
                    str(data["x2"]), str(data["y2"]),
                    str(data.get("ms", 300)),
                )
            elif self.path == "/key":
                adb("shell", "input", "keyevent", str(data["code"]))
            elif self.path == "/shell":
                r = adb("shell", data["cmd"], timeout=30)
                return self._json(
                    {"out": r.stdout.decode(errors="replace")[:2000]}
                )
            else:
                return self._json({"error": "not found"}, 404)
            return self._json({"ok": True})
        except Exception as e:  # noqa: BLE001
            return self._json({"error": str(e)}, 500)


if __name__ == "__main__":
    if not TOKEN:
        raise SystemExit("set BRIDGE_TOKEN first")
    print(f"bridge on {BIND}:{PORT}, device {SERIAL}")
    ThreadingHTTPServer((BIND, PORT), Handler).serve_forever()
```
