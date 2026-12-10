#!/usr/bin/env python3
"""Poll Jia Nailiang room top-left badge every ~10-15s; when a NEW lucky-bag
round appears (fresh pink-badge countdown after the previous draw):
  1. LOOK FIRST: full-screen OCR. Coupon/wheel popups -> close (wheel X,
     otherwise BACK). Big lucky-bag popup -> wait for it to shrink to badge.
     NEVER tap claim buttons (开心收下/领取/支付).
  2. Tap the shrunken pink badge (130,255) - the reliable signal.
  3. Panel open -> tap one-click comment directly, verify "已成功参与".
Logs timestamps to /tmp/poll_join.log. Exits 0 on success.
"""
import re, subprocess, sys, time
from datetime import datetime

ADB = "/home/hatch/workspace/android-emulator/sdk/platform-tools/adb"
DEV = "127.0.0.1:15559"
LOG = "/tmp/poll_join.log"
RAPIDOCR_PY = "/home/hatch/workspace/douyin-fudai/.venv-rapidocr/bin/python"

# popup keywords: never tap their buttons, only X / BACK
WHEEL_KEYS = ("抽奖福利", "新用户专享")
COUPON_KEYS = ("优惠券", "开心收下", "恭喜抽到", "立即领取", "实名")

def log(*a):
    line = f"{datetime.now().strftime('%H:%M:%S')} " + " ".join(str(x) for x in a)
    print(line, flush=True)
    with open(LOG, "a") as f:
        f.write(line + "\n")

def adb(*args, timeout=30):
    return subprocess.run([ADB, "-s", DEV, *args], capture_output=True,
                          timeout=timeout)

def shot(path):
    adb("shell", "screencap", "-p", "/sdcard/poll.png", timeout=15)
    subprocess.run([ADB, "-s", DEV, "pull", "/sdcard/poll.png", path],
                   capture_output=True, timeout=30)
    return path

_OCR_CODE = r"""
import sys
from PIL import Image
from rapidocr_onnxruntime import RapidOCR
img = Image.open(sys.argv[1]).crop(tuple(int(x) for x in sys.argv[2:6]))
img.save('/tmp/crop.png')
eng = RapidOCR()
res, _ = eng('/tmp/crop.png')
print(' | '.join(t for _, t, _ in (res or [])))
"""

def ocr_crop(img_path, box):
    r = subprocess.run([RAPIDOCR_PY, "-c", _OCR_CODE, img_path,
                        *[str(v) for v in box]], capture_output=True,
                       text=True, timeout=90)
    return (r.stdout or "").strip()

def countdown_secs(text):
    m = re.findall(r"(\d{1,2})\s*:\s*(\d{2})", text)
    if not m:
        return None
    mm, ss = m[0]
    return int(mm) * 60 + int(ss)

def tap(x, y):
    adb("shell", "input", "tap", str(x), str(y))
    log(f"TAP {x},{y}")

def back():
    adb("shell", "input", "keyevent", "4")
    log("BACK key")

def screen_text():
    shot("/tmp/poll_full.png")
    return ocr_crop("/tmp/poll_full.png", (0, 0, 720, 1560))

def panel_open(txt):
    return "超级福袋" in txt and "一键发表评论" in txt

def gate():
    """Look before tapping. Returns 'clean' | 'bigfudai' | 'blocked'."""
    for _ in range(2):
        txt = screen_text()
        log(f"gate screen OCR: {txt!r}")
        if panel_open(txt):
            return "clean"
        if "超级福袋" in txt:
            log("big fudai popup present, wait for it to shrink")
            return "bigfudai"
        if any(k in txt for k in WHEEL_KEYS):
            log("wheel popup -> X (48,627)")
            tap(48, 627)
            time.sleep(2)
            continue
        if any(k in txt for k in COUPON_KEYS):
            log("coupon popup -> BACK (never tap claim buttons)")
            back()
            time.sleep(2)
            continue
        return "clean"
    txt = screen_text()
    log(f"gate after 2 tries: {txt!r}")
    if "超级福袋" in txt and not panel_open(txt):
        return "bigfudai"
    if any(k in txt for k in WHEEL_KEYS + COUPON_KEYS):
        return "blocked"
    return "clean"

def join_round(t_detect):
    """Badge tapped already; handle what the screen shows, then one-click."""
    for attempt in range(2):
        time.sleep(3)
        txt = screen_text()
        log(f"after badge tap OCR: {txt!r}")
        if panel_open(txt):
            t_panel = time.time()
            log(f"PANEL OPEN detect->panel={t_panel - t_detect:.1f}s")
            tap(361, 1345)
            time.sleep(3)
            done = screen_text()
            log(f"after one-click OCR: {done!r}")
            if "已成功参与" in done:
                log(f"SUCCESS detect->participated="
                    f"{time.time() - t_detect:.1f}s")
                return 0
            log("one-click verify failed, retry at (361,1280)")
            tap(361, 1280)
            time.sleep(3)
            done = screen_text()
            log(f"after retry OCR: {done!r}")
            if "已成功参与" in done:
                log(f"SUCCESS(retry) detect->participated="
                    f"{time.time() - t_detect:.1f}s")
                return 0
            log("FAILED after retry")
            return 2
        if any(k in txt for k in WHEEL_KEYS):
            log("wheel popup after badge tap -> X, retry badge")
            tap(48, 627)
            time.sleep(2)
            tap(130, 255)
            continue
        if any(k in txt for k in COUPON_KEYS):
            log("coupon popup after badge tap -> BACK, retry badge")
            back()
            time.sleep(2)
            tap(130, 255)
            continue
        if "超级福袋" in txt:
            log("big fudai popup, wait 5s for shrink, retry badge")
            time.sleep(5)
            tap(130, 255)
            continue
        log("panel did not open, retry badge once")
        tap(130, 255)
    log("PANEL did not open after retries")
    return 3

def main():
    log("START poll v2 (look-before-tap): wait draw, then new bag")
    armed = False
    last_cd = None
    t0 = time.time()
    while time.time() - t0 < 600:
        try:
            shot("/tmp/poll.png")
            pink = ocr_crop("/tmp/poll.png", (100, 200, 260, 300))
            cd = countdown_secs(pink)
        except Exception as e:
            log("poll error:", e)
            time.sleep(3)
            continue
        log(f"pink badge OCR: {pink!r} cd={cd} armed={armed}")
        if cd is None:
            if last_cd is not None and last_cd <= 120:
                armed = True
                log("countdown gone after draw -> ARMED for new bag")
        else:
            if cd >= 90 and (armed or last_cd is None or last_cd <= 120):
                t_detect = time.time()
                log(f"NEW BAG detected cd={cd} -> gate check first")
                g = gate()
                if g == "bigfudai":
                    log("waiting for big popup to shrink, keep polling")
                    last_cd = cd
                    time.sleep(5)
                    continue
                if g == "blocked":
                    log("popup still blocking, skip this cycle")
                    last_cd = cd
                    time.sleep(2)
                    continue
                tap(130, 255)
                return join_round(t_detect)
            if cd <= 120:
                armed = True
                log("countdown <=120 -> ARMED")
        last_cd = cd
        time.sleep(2)
    log("TIMEOUT 10min")
    return 4

if __name__ == "__main__":
    sys.exit(main())
