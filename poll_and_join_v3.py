#!/usr/bin/env python3
"""Poll v3 (2026-12-09 user correction):
- Intervals are NOT fixed (2.5-14 min observed). No cycle prediction.
- Continuous short-interval polling: badge ~15-20s/cycle; cart at most 60s.
- Badge 2 min unseen -> cart check (cart is the primary discovery signal;
  badge lags cart by ~1 min and sometimes never appears).
- Per-round table recorded to round_table.md + ledger.md; run until 5 rounds
  or 40 min, then stop for comparison.
- Look before tap: coupon/wheel popups -> X/BACK only, never claim buttons.
"""
import re, subprocess, sys, time
from datetime import datetime, timedelta, timezone
CST = timezone(timedelta(hours=8))

ADB = "/home/hatch/workspace/android-emulator/sdk/platform-tools/adb"
DEV = "127.0.0.1:15559"
LOG = "/tmp/poll_join3.log"
JOINED_FILE = "/tmp/joined_bag.txt"
TABLE = "/home/hatch/workspace/douyin-fudai/round_table.md"
LEDGER = "/home/hatch/workspace/douyin-fudai/ledger.md"
RAPIDOCR_PY = "/home/hatch/workspace/douyin-fudai/.venv-rapidocr/bin/python"

WHEEL_KEYS = ("抽奖福利", "新用户专享")
COUPON_KEYS = ("优惠券", "开心收下", "恭喜抽到", "立即领取", "实名")

def now_s():
    return datetime.now(CST).strftime("%H:%M:%S")

def log(*a):
    line = f"{now_s()} " + " ".join(str(x) for x in a)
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

_OCR_BOXES = r"""
import sys
from PIL import Image
from rapidocr_onnxruntime import RapidOCR
img = Image.open(sys.argv[1]).crop(tuple(int(x) for x in sys.argv[2:6]))
img.save('/tmp/crop.png')
eng = RapidOCR()
res, _ = eng('/tmp/crop.png')
for box, t, _ in (res or []):
    xs = [p[0] for p in box]; ys = [p[1] for p in box]
    print(f"{t}\t{int(sum(xs)/len(xs))}\t{int(sum(ys)/len(ys))}")
"""

def ocr_crop(img_path, box):
    r = subprocess.run([RAPIDOCR_PY, "-c", _OCR_CODE, img_path,
                        *[str(v) for v in box]], capture_output=True,
                       text=True, timeout=90)
    return (r.stdout or "").strip()

def ocr_boxes(img_path, box):
    r = subprocess.run([RAPIDOCR_PY, "-c", _OCR_BOXES, img_path,
                        *[str(v) for v in box]], capture_output=True,
                       text=True, timeout=90)
    out = []
    for line in (r.stdout or "").strip().splitlines():
        parts = line.split("\t")
        if len(parts) == 3:
            out.append((parts[0], int(parts[1]), int(parts[2])))
    return out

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

def in_live_room():
    """True if the comment box is visible (we are in a live room)."""
    txt = screen_text()
    ok = "说点什么" in txt
    log(f"in_live_room={ok} (looked for 说点什么)")
    return ok

def panel_open(txt):
    return "超级福袋" in txt and "一键发表评论" in txt

def fmt_hms(ts):
    return datetime.fromtimestamp(ts, CST).strftime("%H:%M:%S")

def record_row(row):
    """row: dict with keys. Append markdown row + ledger line."""
    line = (f"| {row['n']} | {row['draw']} | {row['appear']} | "
            f"{row['found']} | {row['via']} | {row['taps']} | "
            f"{row['result']} | {row['dur']} |")
    with open(TABLE, "a") as f:
        f.write(line + "\n")
    with open(LEDGER, "a") as f:
        f.write(f"\n- {row['n']} / 贾乃亮房（华为） / 轮询实测小表 / 袋子出现约 {row['appear']}，"
                f"发现 {row['found']}（{row['via']}），点按 {row['taps']}，"
                f"{row['result']}，发现到参加完 {row['dur']}，开奖约 {row['draw']} /\n")
    log("ROW:", line)

def gate():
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

def one_click_sequence(t0):
    """Panel assumed open. Tap one-click (blind), verify, retry if needed.
    Returns (taps_desc, ok)."""
    taps = []
    tap(361, 1345)
    taps.append("一键(361,1345)普通点按")
    time.sleep(3)
    done = screen_text()
    log(f"after one-click OCR: {done!r}")
    if "已成功参与" in done:
        return (" + ".join(taps), True, time.time() - t0)
    log("one-click verify failed, retry at (361,1280)")
    tap(361, 1280)
    taps.append("一键(361,1280)普通点按")
    time.sleep(3)
    done = screen_text()
    log(f"after retry OCR: {done!r}")
    if "已成功参与" in done:
        return (" + ".join(taps), True, time.time() - t0)
    return (" + ".join(taps), False, time.time() - t0)

def verify_panel():
    """Re-tap badge, expect 任务已完成 等待开奖 + 请勿离开直播间."""
    tap(130, 255)
    time.sleep(3)
    txt = screen_text()
    log(f"verify panel OCR: {txt!r}")
    ok = "任务已完成" in txt and "请勿离开直播间" in txt
    back()  # close panel
    return ok

def join_via_badge(t_detect):
    for attempt in range(2):
        time.sleep(3)
        txt = screen_text()
        log(f"after badge tap OCR: {txt!r}")
        if panel_open(txt):
            if "任务已完成" in txt:
                log("panel already 任务已完成 -> bag already joined, no tap")
                return ("ALREADY", True, time.time() - t_detect)
            log(f"PANEL OPEN detect->panel={time.time() - t_detect:.1f}s")
            taps, ok, dur = one_click_sequence(t_detect)
            return taps, ok, dur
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
    return ("徽章点按x3未开面板", False, time.time() - t_detect)

def cart_check():
    """Open cart, OCR, find 超级福袋 + countdown + 参与抽奖 button.
    Returns dict, None, or "NOT_IN_ROOM". Leaves cart open if bag found,
    else BACK to room (only if cart verified open)."""
    if not in_live_room():
        log("ALERT: not in live room, refuse cart tap (would hit + / camera)")
        return "NOT_IN_ROOM"
    tap(360, 1425)
    time.sleep(3)
    shot("/tmp/poll_cart.png")
    boxes = ocr_boxes("/tmp/poll_cart.png", (0, 0, 720, 1560))
    txt = " | ".join(t for t, _, _ in boxes)
    log(f"cart OCR: {txt!r}")
    if "搜商品" not in txt and "购物车" not in txt:
        log("ALERT: cart did not open, no BACK (unknown screen)")
        return "NOT_IN_ROOM"
    if "超级福袋" not in txt:
        log("cart: no bag")
        back()
        return None
    cd = countdown_secs(txt)
    btn = None
    for t, x, y in boxes:
        if "参与抽奖" in t:
            btn = (x, y)
    if btn is None:
        log("cart: bag present but no 参与抽奖 button (maybe 等待开奖=already joined)")
        back()
        return {"joined_already": True, "cd": cd}
    log(f"cart: bag cd={cd} button={btn}")
    return {"cd": cd, "btn": btn, "txt": txt}

def join_via_cart(info, t_detect):
    """Bag in cart. If button is 2nd position (y>950), scroll list up first
    so the bag moves to 1st, then tap (603,800)."""
    taps = []
    btn = info["btn"]
    if btn[1] > 950:
        log("cart button 2nd position -> scroll list up to move bag to 1st")
        adb("shell", "input", "swipe", "360", "900", "360", "500", "300")
        time.sleep(2)
        shot("/tmp/poll_cart2.png")
        boxes = ocr_boxes("/tmp/poll_cart2.png", (0, 0, 720, 1560))
        for t, x, y in boxes:
            if "参与抽奖" in t:
                btn = (x, y)
                break
        log(f"cart after scroll button={btn}")
    tap(*btn)
    taps.append(f"参与抽奖{btn}普通点按")
    time.sleep(2)
    txt = screen_text()
    log(f"after cart tap OCR: {txt!r}")
    if panel_open(txt):
        if "任务已完成" in txt:
            log("cart panel already 任务已完成 -> already joined")
            return ("ALREADY", True, time.time() - t_detect)
        t2, ok, dur = one_click_sequence(t_detect)
        return (" + ".join(taps) + " + " + t2, ok, dur)
    log("cart tap did not open panel, retry with DOUBLE-TAP (learned 13:23: "
        "double-tap opened #2 button when single tap + long-press failed)")
    tap(*btn)
    tap(*btn)
    taps.append(f"参与抽奖{btn}双击")
    time.sleep(2)
    txt = screen_text()
    log(f"after cart retry OCR: {txt!r}")
    if panel_open(txt):
        if "任务已完成" in txt:
            log("cart panel already 任务已完成 -> already joined")
            return ("ALREADY", True, time.time() - t_detect)
        t2, ok, dur = one_click_sequence(t_detect)
        return (" + ".join(taps) + " + " + t2, ok, dur)
    return (" + ".join(taps), False, time.time() - t_detect)

def main():
    log("START poll v3: continuous polling, cart fallback <=60s, 5 rounds max")
    import os
    if not os.path.exists(TABLE):
        with open(TABLE, "a") as f:
            f.write("\n## 轮询实测小表（2026-12-09 13:03 起，v3）\n\n"
                    "| 轮次 | 开奖时间 | 袋子出现(反推) | 发现时间 | 发现方式 | "
                    "点按次数/手法 | 结果 | 发现→参加完 |\n"
                    "|---|---|---|---|---|---|---|---|\n")
    t_start = time.time()
    joined_bag0 = None
    try:
        with open(JOINED_FILE) as f:
            v = float(f.read().strip())
        if v > time.time():
            joined_bag0 = v
            log(f"startup: resumed joined bag draw~{fmt_hms(v)}")
    except Exception:
        pass
    rounds = 2  # 第1轮脚本（13:04:41徽章，67秒）+ 第2轮手动（13:23:42，双击开第2位按钮）
    armed = False
    joined_bag = joined_bag0
    last_cd = None
    last_badge_seen = time.time()
    last_cart_check = 0.0
    cur = None  # current bag tracking: {draw_est, first_seen, first_cd, via}
    none_streak = 0
    while time.time() - t_start < 40 * 60 and rounds < 5:
        try:
            shot("/tmp/poll.png")
            pink = ocr_crop("/tmp/poll.png", (100, 200, 260, 300))
            cd = countdown_secs(pink)
        except Exception as e:
            log("poll error:", e)
            time.sleep(3)
            continue
        now = time.time()
        log(f"badge OCR: {pink!r} cd={cd} armed={armed}")
        if cd is not None:
            last_badge_seen = now
            none_streak = 0
            draw_est = now + cd
            if cur is None or abs(draw_est - cur["draw_est"]) > 90:
                cur = {"draw_est": draw_est, "first_seen": now,
                       "first_cd": cd, "via": "徽章"}
                log(f"NEW BAG tracked draw~{fmt_hms(draw_est)} first_cd={cd}")
            if joined_bag is not None and abs(draw_est - joined_bag) < 90:
                pass  # already joined this bag, keep waiting for draw
            elif cd >= 45:
                t_detect = now
                log(f"JOIN via badge cd={cd}")
                g = gate()
                if g == "bigfudai":
                    log("waiting for big popup to shrink")
                    last_cd = cd
                    time.sleep(5)
                    continue
                if g == "blocked":
                    log("popup still blocking, skip cycle")
                    last_cd = cd
                    time.sleep(2)
                    continue
                tap(130, 255)
                taps, ok, dur = join_via_badge(t_detect)
                if taps == "ALREADY":
                    log("already joined this bag, mark joined, no row")
                    joined_bag = cur["draw_est"]
                    with open(JOINED_FILE, "w") as f:
                        f.write(str(joined_bag))
                    cur = None
                    last_cd = cd
                    time.sleep(2)
                    continue
                rounds += 1
                draw_s = fmt_hms(cur["draw_est"])
                appear_s = fmt_hms(cur["first_seen"]) + f"(首见{cur['first_cd']}s)"
                vok = verify_panel() if ok else False
                record_row({"n": rounds, "draw": draw_s, "appear": appear_s,
                            "found": fmt_hms(t_detect), "via": "徽章",
                            "taps": taps,
                            "result": "成功" + ("(面板复核通过)" if vok else "(面板复核未通过)" if ok else "失败"),
                            "dur": f"{dur:.0f}秒"})
                joined_bag = cur["draw_est"]
                cur = None
            elif cd <= 120:
                armed = True
        else:
            none_streak += 1
            if last_cd is not None and last_cd <= 120:
                armed = True
                log("countdown gone after draw -> ARMED")
            if none_streak >= 3:
                # possible result popup blocking the screen
                txt = screen_text()
                log(f"badge none x3, full OCR: {txt!r}")
                if "未中奖" in txt:
                    log("result popup 未中奖 -> 我知道了")
                    tap(360, 890)
                    time.sleep(2)
                    if not in_live_room():
                        log("ALERT: after dismissing result popup, not in live "
                            "room -> STOP, needs human")
                        return 5
                none_streak = 0
        last_cd = cd
        # cart fallback: at most every 60s, or badge unseen 2 min
        awaiting = joined_bag is not None and now < joined_bag
        if (now - last_cart_check >= 60 or now - last_badge_seen >= 120) and not awaiting:
            last_cart_check = time.time()
            log("CART CHECK (fallback)")
            info = cart_check()
            if info == "NOT_IN_ROOM":
                log("ALERT: cart check aborted, not in live room -> STOP")
                return 5
            if info and info.get("joined_already"):
                log("cart: bag already joined, back to room")
            elif info and info.get("cd"):
                t_detect = time.time()
                draw_est = t_detect + info["cd"]
                if joined_bag is not None and abs(draw_est - joined_bag) < 90:
                    log("cart bag is the one already joined")
                    back()
                else:
                    if cur is None:
                        cur = {"draw_est": draw_est, "first_seen": t_detect,
                               "first_cd": info["cd"], "via": "购物车"}
                    log(f"JOIN via cart cd={info['cd']}")
                    taps, ok, dur = join_via_cart(info, t_detect)
                    if taps == "ALREADY":
                        log("cart panel already joined, mark joined, no row")
                        joined_bag = draw_est
                        with open(JOINED_FILE, "w") as f:
                            f.write(str(joined_bag))
                        cur = None
                        continue
                    rounds += 1
                    draw_s = fmt_hms(draw_est)
                    appear_s = fmt_hms(t_detect) + f"(首见{info['cd']}s)"
                    vok = verify_panel() if ok else False
                    record_row({"n": rounds, "draw": draw_s,
                                "appear": appear_s,
                                "found": fmt_hms(t_detect), "via": "购物车",
                                "taps": taps,
                                "result": "成功" + ("(面板复核通过)" if vok else "(面板复核未通过)" if ok else "失败"),
                                "dur": f"{dur:.0f}秒"})
                    joined_bag = draw_est
                    with open(JOINED_FILE, "w") as f:
                        f.write(str(joined_bag))
                    cur = None
        time.sleep(2)
    log(f"END poll v3 rounds={rounds} elapsed={(time.time()-t_start)/60:.1f}min")
    return 0

if __name__ == "__main__":
    sys.exit(main())
