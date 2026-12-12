#!/usr/bin/env python3
"""Shadow-mode local judgment for the Douyin lucky-bag loop.

Reuses OCR lines already produced by the bridge (no extra screenshot,
no phone access, NEVER taps). Produces a local decision that is compared
against the main agent's actual decision; agreement must reach >=95%
over 50-100 rooms before any local auto-tap is considered.

Decision fields:
  has_bag        bool   bag entry text seen (待参与 / 福袋 / countdown)
  countdown_s    int|None  seconds to draw from MM:SS text near bag entry
  prize          str|None  'iPhone' | 'MacBook' | 'other' | None
  prize_text     str|None  raw line the prize was read from
  tap_xy         [x,y]|None suggested icon-center tap (countdown text
                            center shifted up ~25px, per 2026-12-12 A/B test;
                            sticker text like 福袋免费抢 is NOT tapped)
  page_open      bool   bag page keywords seen (一等奖/任务已完成/等待开奖)
  joined         bool   任务已完成 + 等待开奖 seen
  skip_candidate bool   prize confirmed non-target (needs 2nd confirmation
                        by caller before entering the segment skip list)

Comparison record (one JSON object per room visit):
  {"ts","room","shadow":{...decision...},"main":{...decision...},
   "agree":{"has_bag":bool,"prize":bool,"countdown":bool,"tap":bool}}
Countdown agrees when both None or |diff| <= 5s. Tap agrees when both
None or distance <= 40px.
"""
import json
import math
import re
from datetime import datetime, timezone

BAG_WORDS = ("待参与", "超级福袋", "福袋")
STICKER_WORDS = ("福袋免费抢", "福袋免费购", "免费抢", "免费购")
PAGE_WORDS = ("一等奖", "任务已完成", "等待开奖", "一键发表评论")
COUNTDOWN_RE = re.compile(r"(?:^|\D)(\d{1,2})[:：](\d{2})(?:\D|$)")


def _find(lines, words):
    return [ln for ln in lines if any(w in ln.get("text", "") for w in words)]


def judge(lines):
    """lines: bridge /ocr lines [{text,score,x,y}]. Returns decision dict."""
    lines = lines or []
    texts = [ln.get("text", "") for ln in lines]

    page_open = any(any(w in t for w in PAGE_WORDS) for t in texts)
    joined = any("任务已完成" in t for t in texts) and \
        any("等待开奖" in t for t in texts)

    # countdown: MM:SS in upper-left area (bag icon zone), ignore clock-like
    # readings at very top (y<40) unless next to bag text
    countdown_s, cd_line = None, None
    for ln in lines:
        m = COUNTDOWN_RE.search(ln.get("text", ""))
        if not m:
            continue
        mm, ss = int(m.group(1)), int(m.group(2))
        if ss >= 60 or mm > 30:
            continue
        if ln.get("y", 999) < 40:  # status-bar clock, not a countdown
            continue
        if ln.get("x", 999) > 360 and not page_open:
            continue  # bag entry lives top-left; page countdown can be anywhere
        countdown_s, cd_line = mm * 60 + ss, ln
        break

    bag_lines = _find(lines, BAG_WORDS)
    waiting = _find(lines, ("待参与",))
    has_bag = bool(waiting or countdown_s is not None or page_open or
                   (bag_lines and not _find(lines, STICKER_WORDS) == bag_lines))

    # suggested tap: icon center above countdown / 待参与 text; never sticker
    tap_xy = None
    anchor = cd_line or (waiting[0] if waiting else None)
    if anchor is not None and not page_open:
        tap_xy = [int(anchor["x"]), max(0, int(anchor["y"]) - 25)]

    prize, prize_text = None, None
    for ln in lines:
        t = ln.get("text", "")
        low = t.lower()
        if "iphone" in low or "苹果" in t and "pro" in low:
            prize, prize_text = "iPhone", t
            break
        if "macbook" in low:
            prize, prize_text = "MacBook", t
            break
    if prize is None and page_open:
        # page open but no target keyword: candidate non-target prize.
        # Caller must confirm twice before skip-listing the room.
        for ln in lines:
            t = ln.get("text", "")
            if any(w in t for w in ("红米", "小米", "平板", "相机", "耳机",
                                    "iPad", "钻石")):
                prize, prize_text = "other", t
                break

    return {
        "has_bag": has_bag,
        "countdown_s": countdown_s,
        "prize": prize,
        "prize_text": prize_text,
        "tap_xy": tap_xy,
        "page_open": page_open,
        "joined": joined,
        "skip_candidate": prize == "other",
    }


def compare(room, shadow, main, ts=None):
    def cd_agree(a, b):
        if a is None or b is None:
            return a is None and b is None
        return abs(a - b) <= 5

    def tap_agree(a, b):
        if a is None or b is None:
            return a is None and b is None
        return math.dist(a, b) <= 40

    return {
        "ts": ts or datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "room": room,
        "shadow": shadow,
        "main": main,
        "agree": {
            "has_bag": shadow.get("has_bag") == main.get("has_bag"),
            "prize": shadow.get("prize") == main.get("prize"),
            "countdown": cd_agree(shadow.get("countdown_s"),
                                  main.get("countdown_s")),
            "tap": tap_agree(shadow.get("tap_xy"), main.get("tap_xy")),
        },
    }


def agreement_stats(records):
    """records: compare() dicts. Returns per-field and overall rates."""
    fields = ("has_bag", "prize", "countdown", "tap")
    n = len(records)
    if n == 0:
        return {"n": 0, "overall": None, "fields": {}}
    rates = {f: sum(1 for r in records if r["agree"][f]) / n for f in fields}
    overall = sum(1 for r in records if all(r["agree"].values())) / n
    return {
        "n": n,
        "overall": round(overall, 4),
        "fields": {f: round(v, 4) for f, v in rates.items()},
        "pass_95": n >= 50 and overall >= 0.95,
    }


def append_record(path, record):
    with open(path, "a", encoding="utf-8") as f:
        f.write(json.dumps(record, ensure_ascii=False) + "\n")


def load_records(path):
    out = []
    with open(path, encoding="utf-8") as f:
        for line in f:
            if line.strip():
                out.append(json.loads(line))
    return out


if __name__ == "__main__":
    # Offline smoke demo with recorded OCR instances (2026-12-12).
    samples = {
        "刘媛媛进房": [{"text": "福袋免费抢", "score": 0.98, "x": 64, "y": 370},
                      {"text": "待参与", "score": 0.99, "x": 140, "y": 273}],
        "富牛牛倒计时": [{"text": "03:02", "score": 0.99, "x": 139, "y": 273}],
        "小小101福袋页": [{"text": "一等奖 iPhone 18 Pro", "score": 0.99,
                           "x": 360, "y": 600},
                          {"text": "03:46后开奖", "score": 0.98, "x": 360,
                           "y": 500}],
        "贾乃亮只有领券": [{"text": "领券", "score": 0.97, "x": 100, "y": 300}],
        "参加成功页": [{"text": "任务已完成 等待开奖", "score": 0.99,
                        "x": 360, "y": 700},
                       {"text": "请勿离开直播间", "score": 0.98, "x": 360,
                        "y": 760}],
    }
    for room, lines in samples.items():
        print(room, json.dumps(judge(lines), ensure_ascii=False))
