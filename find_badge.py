#!/usr/bin/env python3
"""Fast badge locator for Douyin lucky-bag rounds.

Reads one screenshot, runs RapidOCR a single time, and prints a verdict
line the agent can act on without a slow visual read:

  BADGE <tap_x> <tap_y> <countdown>   e.g. BADGE 57 273 00:38
  BADGE <tap_x> <tap_y> 待参与        badge visible, no countdown digits
  NO_BADGE                            no badge countdown found in top band

The badge icon sits just above its countdown text ("MM:SS" or "Ns后开奖"),
so the tap point is the icon centre, ~20px above the countdown row's
centre. Tapping the countdown text itself is unreliable: the badge and
coupon icons swap sides within seconds, and a stale countdown anchor can
land on the coupon icon. Always screenshot again within ~10s after the tap
to verify the bag panel (not a coupon popup) actually opened.

Usage: .venv-rapidocr/bin/python find_badge.py shots/.../NN.png
"""
import re
import sys

COUNTDOWN_RE = re.compile(r"(\d{1,2}):(\d{2})")
SECONDS_RE = re.compile(r"(\d+)\s*s\s*后开奖")


def main(path: str) -> int:
    from rapidocr_onnxruntime import RapidOCR

    eng = RapidOCR()
    result, _ = eng(path)
    if not result:
        print("NO_BADGE")
        return 0
    rows = []
    for box, text, conf in result:
        if conf < 0.5:
            continue
        xs = [p[0] for p in box]
        ys = [p[1] for p in box]
        cx = int(sum(xs) / len(xs))
        cy = int(sum(ys) / len(ys))
        rows.append((cx, cy, text))
    # Top band only: badge + coupon icons live at y ~230-300.
    top = [(cx, cy, t) for cx, cy, t in rows if 200 <= cy <= 350]
    # Prefer the MM:SS row: it sits directly under the badge icon.
    # The "Ns后开奖" label sits to the icon's right (near the coupon
    # icon), so it is only a fallback anchor.
    # Tap point = icon centre, ~20px above the countdown row.
    for cx, cy, t in top:
        m = COUNTDOWN_RE.search(t)
        if m:
            print(f"BADGE {cx} {cy - 20} {m.group(0)}")
            return 0
    for cx, cy, t in top:
        m = SECONDS_RE.search(t)
        if m:
            print(f"BADGE {cx} {cy - 20} 00:{int(m.group(1)):02d}")
            return 0
    for cx, cy, t in top:
        if "待参与" in t:
            print(f"BADGE {cx} {cy - 20} 待参与")
            return 0
    print("NO_BADGE")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
