"""Douyin lucky-bag execution runner (code form of the manual loop).

This is the executable version of the procedure that was previously run
step by step by an operator following ``skills/android_adb_tailscale_control/SKILL.md``
and the rules in ``docs/RULES.md``. It drives one Android phone over ADB,
reads the screen through screenshots + OCR, and applies the rules in
``statistics_core`` plus the current eligibility rule (any phone prize,
user 2026-12-08 17:18, replacing the iPhone-only rule of 2026-12-07
20:03 and the Xiaomi/Redmi 2-hour temporary authorization of
2026-12-08, which is abolished). A prize counts as a phone by brand /
category (see ``statistics_core.is_phone_prize``); tablets, cameras
and other non-phones are skipped.

Device stop protection: main() refuses to run by default and exits
before any ADB operation. Run only with an explicit confirmation:
``--allow-run`` or ``DOUYIN_FUDAI_ALLOW_RUN=1``. The Huawei Mate 20 Pro
resumed drawing on user instruction 2026-12-08 17:18; the new phone
model is unconfirmed; no device parameters are invented anywhere in
this file.

What this script does NOT do (by design, see docs/RULES.md):
- never types a comment by hand: only the panel's own one-tap
  "一键发表评论" button is used. If that button does not respond, the
  round is recorded as action_failed and the runner moves on.
- never pays, tops up Douyin coins, sends gifts, or joins a paid fan
  group. If a condition costs money, it records the amount and stops.
- never claims a prize or enters an address. A win is reported first.
- never likes, comments, or follows while idling between rounds.
- never writes a result as "not_won" without evidence. A result that
  cannot be evidenced stays "unconfirmed".

OCR seam
--------
The runner needs text off screenshots. Default backend is RapidOCR
(``rapidocr-onnxruntime``, PaddleOCR models, local, no quota):
installed 2026-12-07 in ``.venv-rapidocr`` and tested on three real
福袋 panels -- it read prize, countdown, participants, task comment
and the one-tap button cleanly at 0.95-1.00 confidence, faster than
Tesseract (cropped panel ~2.0 s vs ~3.3 s, full frame ~4-5 s vs
~6.5 s). Run the runner with that venv's python to use it.
Tesseract (``tesseract`` on PATH, chi_sim+eng) is the fallback when
RapidOCR is unavailable: it still reads the key fields, with more
noise in surrounding live-stream text. If neither is available, the
runner refuses to guess and exits with installation instructions.
A different OCR backend can be supplied by implementing ``OcrBackend``
and passing it to ``Runner``. The runner never invents panel text.

Token saving (2026-12-07, user-approved quota work)
----------------------------------------------------
Screenshots are the most expensive step when a model has to look at
them, so the runner now avoids full-screen images wherever possible:
1. UI dump first: ``uiautomator dump`` returns the screen as text
   (tens-hundreds of tokens) instead of an image (thousands). Button
   positions come from the dump's ``bounds`` when present.
2. Downscale: any screenshot that must be OCR'd is shrunk to at most
   720 px wide with PIL before OCR / saving. The phone is already
   720x1560 logical, so this is a no-op there and a big saving on
   1440p captures.
3. Crop: countdown / panel / button reads OCR only the region that
   holds the text, not the whole frame. See ``REGIONS``.
4. No full screenshots are saved to disk by default; only a cropped,
   downscaled copy is kept when a step fails, for debugging.
The accuracy rules are unchanged: opening times still need the
two-reading verification in ``verify_opening``.

Coordinates are fractions of the phone's logical screen (720x1560, the
HD+ override used on the Mate 20 Pro). Measured anchors from live runs:
- lucky-bag icon: top-left, around (55, 255) or (140, 255); the position
  shifts right while a coupon icon is shown. Both candidates are tried.
- entry to panel takes about 23 s from entering the room; the icon
  itself can take 10-40 s to appear. Do not leave just because it is
  not visible yet (see docs/TROUBLESHOOTING.md).
- result popup appears 5-10 s after the opening; the screenshot window
  for confirming a result is 10-20 s after the opening.

Timing constants below are the measured values from ledger.md, not
guesses. Change them only after new measurements.
"""

from __future__ import annotations

import argparse
import math
import os
import random
import re
import subprocess
import sys
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Callable, Iterable, Optional, Protocol, Sequence

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from statistics_core import (  # noqa: E402
    Assessment,
    Decision,
    Observation,
    ScheduleItem,
    build_schedule,
    detect_flags,
    is_target_prize,
    parse_prize_name,
    select_room_name_row,
)
# ---------------------------------------------------------------------------
# Measured constants (ledger.md). Do not tune these without new measurements.
# ---------------------------------------------------------------------------

SCREEN_W, SCREEN_H = 720, 1560
DOUYIN_PACKAGE = "com.ss.android.ugc.aweme"
BAG_ICON_CANDIDATES = [(55, 255), (140, 255)]  # shifts with coupon icon
LAUNCH_WAIT_SECONDS = 14.0        # Douyin black screen on launch
ENTRY_TO_PANEL_SECONDS = 23.0     # entering a room -> bag panel visible
SCREENSHOT_ROUND_TRIP_SECONDS = 5.0  # 3.5-8.6 s measured; use the middle
VERIFY_DELAY_SECONDS = 25.0       # gap between the two countdown screenshots
VERIFY_TOLERANCE_SECONDS = 10.0   # countdown delta must match elapsed +/- this
RESULT_POPUP_EARLIEST_SECONDS = 5.0
RESULT_POPUP_LATEST_SECONDS = 20.0
COMMENT_TAP_RETRIES = 3
# Room-page features (dump text or OCR text). The comment box
# (“说点什么”) renders late during room loading, so it must not be
# the only room signal: likes (“本场点赞”) and the bag panel text
# also mark a room. Used by _classify_page() and _entry_state().
_ROOM_MARKERS = (
    "说点什么",
    "发送",
    "本场点赞",
    "超级福袋",
    "任务已完成",
    "请勿离开直播间",
    "一键发表评论",
    "去发表评论",
    "完成任务",
)
ENTRY_RETRIES = 2                 # shorter initial scan
# GPT-6 裁决 2026-12-11（福袋徽章漏判与退出状态恢复）：徽章检查
# 有界次数（每次都是重新截图 + OCR，不复用旧结果）；徽章出现
# 时间不固定（几秒到 40 秒以上），但不只加一个固定长等待。
BADGE_CHECK_MAX = 3
# 退出时页面无法读取的有限复查次数（每次重新截图 + OCR）。
EXIT_RECOVERY_MAX = 3
REENTER_ONCE = True               # exit and re-enter once if entry fails
GAP_SCAN_MIN_SECONDS = 300.0      # current rule: 5 min threshold
GAP_SCAN_TARGET_SECONDS = 300.0   # current rule: 5 min threshold
ROOM_RESCAN_COOLDOWN_SECONDS = 600.0  # no new target -> wait at least 10 min
MAX_GAP_SCAN_PASSES = 60          # backstop: handle_gap() never loops forever
IDLE_SWIPE_MIN_REMAINING_SECONDS = 2.0  # idle_browse: stop when less
#   than this is left before the deadline -- not enough time for one
#   more swipe plus a dwell, so do not start one.
IDLE_SWIPE_TIMEOUT_SECONDS = 10.0  # hard cap on one swipe's ADB call
MAX_PARTICIPANTS_DROP_STREAK = 3  # non-target rooms: 3 drops -> skip 5 h
DECLINED_ROOM_SKIP_HOURS = 5.0

OCR_MAX_WIDTH = 720  # downscale screenshots to this width before OCR
# Fractional screen regions (left, top, right, bottom) for cropped OCR.
# Top-left: bag-icon countdown; centre: bag panel; bottom: one-tap button.
REGIONS = {
    "countdown": (0.0, 0.0, 0.55, 0.22),
    "panel": (0.0, 0.18, 1.0, 0.78),
    "button": (0.0, 0.72, 1.0, 1.0),
    "full": (0.0, 0.0, 1.0, 1.0),
    # Live-room top bar (host name, viewers, close X): y < 420 on the
    # 720x1560 screen. Used by the room-identity gate.
    "top": (0.0, 0.0, 1.0, 0.27),
}

# ---------------------------------------------------------------------------
# Device profiles (Ace 6 adaptation, 2026-12-08). All tap coordinates and
# timing constants used to be Mate 20 Pro values written inline; they
# are now collected here so a new device cannot silently inherit them.
# A profile whose coordinates are None is UNCALIBRATED: main() refuses
# to run with it (see resolve_device_profile). Ratio conversion alone
# never counts as calibration -- coordinates must come from a live-room
# UI dump (bounds) plus a screenshot of the same screen; see
# docs/reviews/2026-12-08-ace6-screenshot-uiautomator-adaptation/
# CALIBRATION_PLAN.md. Measured Ace 6 values so far:
#   screen 1272x2800 native, density 560 (wm size / wm density);
#   screenshot round trip ~27.6 s mean of 4 successful exec-out runs
#   (37.4 / 19.3 / 33.5 / 20.2 s, one run past 60 s) -- the phone
#   generates the PNG in ~1 s, transfer through the Tailscale-proxy
#   relay (~20-45 KB/s) dominates; UIAutomator dump fails in a live
#   room 6/6 with "ERROR: could not get idle state" (~12 s each)
#   while the same command succeeds 6/6 on a static screen.
# ---------------------------------------------------------------------------

DEVICE_PROFILES = {
    "mate20pro": {
        "screen": (720, 1560),
        "density": 320,
        "bag_icon_candidates": [(55, 255), (140, 255)],
        "cart_tap": (650, 1450),
        "wake_swipe": (360, 1200, 360, 400),
        "idle_swipe": (360, 1100, 360, 400),
        "launch_wait_seconds": 14.0,
        "entry_to_panel_seconds": 23.0,
        "screenshot_round_trip_seconds": 5.0,
        "calibrated": True,
    },
    "redmi-k100": {
        "screen": (720, 1560),
        "density": 292,  #实测：红米 K100 wm density 292（2026-12-10）
        # 2026-12-10 GPT-6 裁决修正（Grok 提议 + 台账核对）：
        # 徽章 y 由 335 改为 350、购物车由 (360,1425) 改为 (410,1405)，
        # 依据 ledger.md 2026-12-09 20:43-20:54 实测；右徽章 x 取台账
        # 的 130，不取 Grok 的 140（140 只见下档 archive，未验证）。
        "bag_icon_candidates": [(50, 350), (130, 350)],
        "cart_tap": (410, 1405),
        # 档案段（未验证、未启用）：生产路径绝不能读这里。
        # comment_tap (360,1345) 是台账实测的一键坐标，但 participate()
        # 只认 UI dump 可点击节点（P0 round-3 防错）；exit_x (690,200)
        # 台账只写“约、待测”，leave_room() 只用 adb.back()。
        # 启用须同时满足：精确实测 + 截图/UI dump 双重证明 + 仅作
        # 兜底且点后复核成功状态，否则不启用。
        "archive_unverified": {
            "comment_tap": (360, 1345),
            "exit_x": (690, 200),
            "bag_icon_right_alt": (140, 350),
        },
        "wake_swipe": (360, 1200, 360, 400),
        "idle_swipe": (360, 1100, 360, 400),
        # “正在直播”列表页头像圈：左列 x=60、右列 x=430，台账实测
        # （2026-12-10：刘媛媛 (60,620)、彩虹夫妇 (430,625)、秦磊 (60,1005)、
        # 广东夫妇 (430,1005)、巴图&博谷 (60,1395) 均一次或两次点按进房）。
        # 头像圈 y 取 OCR 找到的房间名同一行的 y；列按名字中心 x<360 划分。
        "live_list_avatar_x": (60, 430),
        "live_list_avatar_column_split_x": 360,
        # 列表上滑：台账实测 (360,1200)->(360,700)（2026-12-10 12:06）。
        "live_list_scroll": (360, 1200, 360, 700),
        "launch_wait_seconds": 14.0,
        "entry_to_panel_seconds": 23.0,
        # 2026-12-10 Stage A 复测：旧 exec-out 路径单张实测
        # 25.5–30.2 秒（均值 27.3 秒，10 次）；直接 shell
        # screencap 路径 6.9–9.2 秒（均值 8.1 秒，10 次，同屏、
        # OCR 一致），已接入为首选、旧路径作回退。8.0 秒是快
        # 路径的典型值，不是保证值；回退时仍可能到约 30 秒。
        "screenshot_round_trip_seconds": 8.0,
        "calibrated": True,
    },
    "ace6": {
        "screen": (1272, 2800),
        "density": 560,
        "bag_icon_candidates": None,  # UNCALIBRATED, do not tap
        "cart_tap": None,  # UNCALIBRATED, do not tap
        "wake_swipe": None,  # UNCALIBRATED
        "idle_swipe": None,  # UNCALIBRATED
        "launch_wait_seconds": None,  # UNMEASURED
        "entry_to_panel_seconds": None,  # UNMEASURED
        "screenshot_round_trip_seconds": 30.0,  # measured, see above
        "calibrated": False,
    },
}


def normalize_device_profile_name(name: str) -> str:
    """Canonical profile key (redmi_k100 -> redmi-k100).

    The only alias: DEVICE_PROFILES holds a single redmi-k100 key.
    """
    return {"redmi_k100": "redmi-k100"}.get(name, name)


def resolve_device_profile(name: str) -> dict:
    """Return the device profile, refusing uncalibrated tap coordinates.

    Raises ValueError for an unknown profile, or for a profile whose
    tap coordinates are still None: running the runner with guessed
    or ratio-converted coordinates would tap the wrong place.
    """
    # 2026-12-10 新对话 GPT 验收补充：归一化后必须用归一化后的
    # 名称查字典，启动日志也必须打印归一化后的名称。
    name = normalize_device_profile_name(name)
    profile = DEVICE_PROFILES.get(name)
    if profile is None:
        raise ValueError(
            f"未知设备配置 {name!r}，可用：{', '.join(DEVICE_PROFILES)}。"
        )
    if not profile["calibrated"]:
        raise ValueError(
            f"设备配置 {name!r} 的点击坐标尚未校准（见 "
            "docs/reviews/2026-12-08-ace6-screenshot-uiautomator-adaptation/"
            "CALIBRATION_PLAN.md），不得自动点击。"
        )
    return profile


def validate_device_profile(profile: dict, name: str) -> list[str]:
    """启动前配置完整性检查，返回错误清单（空 = 结构/格式合格）。

    GPT-6 裁决 2026-12-12（批准修复配置缺键和启动前校验）：根据
    执行器实际读取路径建立必需字段清单，在启动抖音、执行任何 ADB
    手机操作之前完成检查。缺字段、类型错误、坐标格式错误、无效值
    都明确指出配置名、字段名和原因。不回退到其他设备配置、不静默
    默认值、不吞异常。预检通过只代表结构/格式合格，不代表坐标
    已经实机验证。

    2026-12-12 19:00 华为复测就是缺键中途崩溃的例子：mate20pro
    缺 live_list_avatar_x 等三个进房键，enter_room() 进房阶段才
    发现、抛 KeyError。预检要在碰手机之前就拦住。
    """
    errors: list[str] = []

    def err(field: str, reason: str) -> None:
        errors.append(f"设备配置 {name!r} 字段 {field!r}：{reason}")

    def is_int(value: object) -> bool:
        # bool 是 int 的子类，坐标/密度不接受 True/False。
        return isinstance(value, int) and not isinstance(value, bool)

    def coord_pair(field: str, value: object) -> Optional[tuple[int, int]]:
        if (
            not isinstance(value, (tuple, list))
            or len(value) != 2
            or not all(is_int(v) for v in value)
        ):
            err(field, f"坐标格式错误，应为 (x, y) 整数对，实际 {value!r}")
            return None
        return int(value[0]), int(value[1])

    # screen 先验，后面的坐标范围检查依赖它。
    screen = coord_pair("screen", profile.get("screen")) \
        if "screen" in profile else None
    if "screen" not in profile:
        err("screen", "必需字段缺失")
    elif screen is not None and (screen[0] <= 0 or screen[1] <= 0):
        err("screen", f"屏幕尺寸必须为正，实际 {screen!r}")
        screen = None

    def in_screen(field: str, xy: tuple[int, int]) -> None:
        if screen is None:
            return
        x, y = xy
        if not (0 <= x < screen[0] and 0 <= y < screen[1]):
            err(field, f"坐标 {xy!r} 超出屏幕范围 {screen!r}")

    if "density" not in profile:
        err("density", "必需字段缺失")
    elif not is_int(profile["density"]) or profile["density"] <= 0:
        err("density", f"应为正整数，实际 {profile['density']!r}")

    if "calibrated" not in profile:
        err("calibrated", "必需字段缺失")
    elif profile["calibrated"] is not True:
        err("calibrated", f"坐标未校准，不得自动点击，实际 {profile['calibrated']!r}")

    if "bag_icon_candidates" not in profile:
        err("bag_icon_candidates", "必需字段缺失")
    else:
        candidates = profile["bag_icon_candidates"]
        if not isinstance(candidates, (tuple, list)) or not candidates:
            err(
                "bag_icon_candidates",
                f"应为非空坐标列表，实际 {candidates!r}",
            )
        else:
            for item in candidates:
                xy = coord_pair("bag_icon_candidates", item)
                if xy is not None:
                    in_screen("bag_icon_candidates", xy)

    if "cart_tap" not in profile:
        err("cart_tap", "必需字段缺失")
    else:
        xy = coord_pair("cart_tap", profile["cart_tap"])
        if xy is not None:
            in_screen("cart_tap", xy)

    if "live_list_avatar_x" not in profile:
        err("live_list_avatar_x", "必需字段缺失（enter_room 进房必需）")
    else:
        pair = coord_pair("live_list_avatar_x", profile["live_list_avatar_x"])
        if pair is not None:
            left, right = pair
            if screen is not None and not (0 <= left < right < screen[0]):
                err(
                    "live_list_avatar_x",
                    f"应满足 0 <= 左列 < 右列 < 屏幕宽，实际 {pair!r}",
                )

    if "live_list_avatar_column_split_x" not in profile:
        err(
            "live_list_avatar_column_split_x",
            "必需字段缺失（enter_room 进房必需）",
        )
    else:
        split = profile["live_list_avatar_column_split_x"]
        if not is_int(split):
            err(
                "live_list_avatar_column_split_x",
                f"应为整数，实际 {split!r}",
            )
        elif screen is not None and not (0 <= split < screen[0]):
            err(
                "live_list_avatar_column_split_x",
                f"列分界 {split!r} 超出屏幕宽 {screen[0]!r}",
            )

    if "live_list_scroll" not in profile:
        err("live_list_scroll", "必需字段缺失（enter_room 进房必需）")
    else:
        scroll = profile["live_list_scroll"]
        if (
            not isinstance(scroll, (tuple, list))
            or len(scroll) != 4
            or not all(is_int(v) for v in scroll)
        ):
            err(
                "live_list_scroll",
                f"滑动格式错误，应为 (x1, y1, x2, y2) 整数，实际 {scroll!r}",
            )
        else:
            in_screen("live_list_scroll", (int(scroll[0]), int(scroll[1])))
            in_screen("live_list_scroll", (int(scroll[2]), int(scroll[3])))

    return errors

PARTICIPANTS_RE = re.compile(r"(\d+(?:\.\d+)?)\s*万?\s*人参与")
WON_TEXT_RE = re.compile(r"恭喜|中奖|获得|抽中")
NOT_WON_TEXT_RE = re.compile(r"未中奖|没中|好运在路上")
ASSISTANT_NAME = "超级福袋助手"

# ---------------------------------------------------------------------------
# Monitoring exclusion (user 2026-12-07 20:06): 森觅美学 is not monitored.
# Enforced in code at the scan entry (scan_follow_list), not just in docs.
# Match on the "森觅" substring only, so no other streamer can be caught
# by this rule; variants such as "森觅美学" all contain it. Skipped rooms
# are logged and written to the ledger once per run (append_skip).
# ---------------------------------------------------------------------------

EXCLUDED_ROOM_SUBSTRINGS = ("森觅",)
EXCLUDED_ROOM_REASON = "森觅美学不纳入监测（2026-12-07 20:06 用户定），扫房抽奖时跳过"


def is_excluded_room(room: str) -> bool:
    """True only for names containing an excluded substring ("森觅")."""
    return any(sub in (room or "") for sub in EXCLUDED_ROOM_SUBSTRINGS)


def downscale_png(png: bytes, max_width: int = OCR_MAX_WIDTH) -> bytes:
    """Shrink a PNG to ``max_width`` (keeping aspect); no-op if smaller.

    Uses PIL when available, otherwise returns the input unchanged.
    """
    try:
        import io

        from PIL import Image
    except ImportError:
        return png
    try:
        img = Image.open(io.BytesIO(png))
        if img.width <= max_width:
            return png
        ratio = max_width / img.width
        img = img.resize((max_width, int(img.height * ratio)), Image.LANCZOS)
        out = io.BytesIO()
        img.save(out, format="PNG", optimize=True)
        return out.getvalue()
    except Exception:
        return png


def count_icon_colors(
    png: bytes, box: tuple[int, int, int, int]
) -> tuple[int, int]:
    """(pink/magenta px, orange/yellow px) inside ``box`` of a frame.

    Used to tell the pink gift lucky-bag badge from the orange coupon
    ticket that sits in the same upper-left slot when there is no bag:
    OCR text cannot tell them apart (both read “券/倒计时”). Returns
    (0, 0) when the image cannot be decoded -- callers must then treat
    the badge as undetected, never as present.
    """
    try:
        import io

        from PIL import Image
    except ImportError:
        return 0, 0
    try:
        img = Image.open(io.BytesIO(png)).convert("RGB")
    except Exception:
        return 0, 0
    pink = orange = 0
    for r, g, b in img.crop(box).getdata():
        mx, mn = max(r, g, b), min(r, g, b)
        if mx - mn < 40 or mx < 120:
            continue
        if r > 180 and g < 120 and b > 120:
            pink += 1
        elif r > 180 and 100 < g < 180 and b < 120:
            orange += 1
    return pink, orange


def find_badge_side(png: bytes) -> str:
    """Which side shows the pink gift lucky-bag badge: "left"/"right"/"".

    Evidence (2026-12-10, 4 real in-room frames, icon slot
    x 15-105 / 95-185, y 285-385): with a badge, pink pixels are
    ~321 and orange <= 85; with only the coupon ticket, orange is
    ~2000 and pink <= 85. The threshold (pink >= 150 and pink >
    orange) sits between those samples. "" means no badge was
    found -- coupon only, or unreadable -- and the caller must NOT
    tap a bag coordinate. This is deliberately conservative: a
    missed real badge costs one round; a blind tap opens the
    coupon popup instead.
    """
    for side, box in (
        ("left", (15, 285, 105, 385)),
        ("right", (95, 285, 185, 385)),
    ):
        pink, orange = count_icon_colors(png, box)
        if pink >= 150 and pink > orange:
            return side
    return ""


def device_state(devices_output: str, serial: str) -> Optional[str]:
    """Return the state of one serial in ``adb devices`` output, or None.

    GPT-6 裁决 2026-12-11（批准切换华为执行设备，修复 ADB 门禁）：
    逐行解析输出，精确匹配目标 serial（第一列），只返回该行第二列
    的状态（"device" / "offline" / "unauthorized" 等）。目标不存在、
    输出为空或无法解析时返回 None。绝不用其他设备行的状态作为
    目标设备在线的证据——2026-12-11 19:20 复测就是子串判断的受害者：
    华为 15559 那行的 "device" 让 offline 的红米 15560 被误放行，
    脚本随后在离线设备上执行 launch_douyin 而崩溃。
    """
    for line in devices_output.splitlines():
        parts = line.split()
        if len(parts) >= 2 and parts[0] == serial:
            return parts[1]
    return None


def is_device_online(devices_output: str, serial: str) -> bool:
    """True only when the target serial's line state is exactly "device".

    Fail closed: absent, offline, unauthorized, empty output, or a
    transient ADB server failure all return False. Callers must check
    this BEFORE launch_douyin / shell / screenshot / tap, and must not
    proceed with any phone operation when it returns False.
    """
    return device_state(devices_output, serial) == "device"


def device_serials(devices_output: str) -> list[str]:
    """All serials listed in ``adb devices`` output (header excluded)."""
    serials = []
    for line in devices_output.splitlines():
        parts = line.split()
        if len(parts) >= 2 and parts[0] != "List":
            serials.append(parts[0])
    return serials


def crop_png(png: bytes, region: tuple[float, float, float, float]) -> bytes:
    """Crop a PNG to a fractional region (l, t, r, b); full frame if PIL
    is unavailable or the region covers the whole frame."""
    if region == (0.0, 0.0, 1.0, 1.0):
        return downscale_png(png)
    try:
        import io

        from PIL import Image
    except ImportError:
        return downscale_png(png)
    try:
        img = Image.open(io.BytesIO(png))
        w, h = img.size
        box = (
            int(region[0] * w),
            int(region[1] * h),
            int(region[2] * w),
            int(region[3] * h),
        )
        out = io.BytesIO()
        img.crop(box).save(out, format="PNG", optimize=True)
        return out.getvalue()
    except Exception:
        return downscale_png(png)


# ---------------------------------------------------------------------------
# ADB layer
# ---------------------------------------------------------------------------


class AdbError(RuntimeError):
    pass


@dataclass
class Adb:
    """Thin wrapper around the adb binary. All phone I/O goes through here."""

    adb_path: str = "adb"
    serial: Optional[str] = None

    def _base(self) -> list[str]:
        cmd = [self.adb_path]
        if self.serial:
            cmd += ["-s", self.serial]
        return cmd

    def run(self, *args: str, timeout: float = 60.0) -> subprocess.CompletedProcess:
        try:
            return subprocess.run(
                self._base() + list(args),
                capture_output=True,
                timeout=timeout,
                check=False,
            )
        except FileNotFoundError as exc:
            raise AdbError(
                f"adb not found at {self.adb_path!r}. Install platform-tools "
                "and pass --adb-path. See docs/DEVICE.md."
            ) from exc
        except subprocess.TimeoutExpired as exc:
            raise AdbError(f"adb timed out: {' '.join(args)}") from exc

    def devices(self) -> str:
        proc = self.run("devices")
        return proc.stdout.decode(errors="replace")

    def shell(self, *args: str, timeout: float = 60.0) -> str:
        proc = self.run("shell", *args, timeout=timeout)
        if proc.returncode != 0:
            raise AdbError(f"adb shell failed: {' '.join(args)}: {proc.stderr!r}")
        return proc.stdout.decode(errors="replace")

    def screencap_png_fast(self) -> bytes:
        """Direct ``adb shell screencap -p`` (stdout, no exec-out).

        2026-12-10 Stage A retest verification, Redmi K100, same
        screen, 10 runs: 6.9-9.2 s, mean 8.1 s, 10/10 valid
        720x1560 RGBA PNGs, OCR text identical to the exec-out
        shots of the same screen. No CRLF corruption observed on
        this path (``adb shell`` here allocates no PTY, and
        ``Adb.run`` captures raw bytes). Raises AdbError when the
        output is not a PNG; callers must fall back, never reuse
        an older screenshot as if it were new.
        """
        proc = self.run("shell", "screencap", "-p", timeout=90.0)
        if proc.returncode != 0 or not proc.stdout.startswith(b"\x89PNG"):
            raise AdbError("shell screencap did not return a PNG")
        return proc.stdout

    def screencap_png(self) -> bytes:
        """One screenshot round trip: fast shell path, exec-out fallback.

        Ace 6 over the Tailscale-proxy relay, measured 2026-12-08
        (720x1560 override, live room, exec-out): 37.4 / 19.3 /
        33.5 / 20.2 s, one run past 60 s. The phone generates the
        PNG in ~1 s; the rest is transfer through the relay
        (~20-45 KB/s). The old 30 s timeout failed 2 of 5 runs, so
        the bound is 90 s. See docs/reviews/
        2026-12-08-ace6-screenshot-uiautomator-adaptation/.

        Redmi K100 2026-12-10: exec-out measured 25.5-30.2 s
        (mean 27.3 s, 10 runs); direct shell screencap 6.9-9.2 s
        (mean 8.1 s, 10 runs, same screen, OCR-identical). The
        fast path is tried first; any failure falls back to
        exec-out, and a failure of both raises AdbError.
        """
        try:
            return self.screencap_png_fast()
        except AdbError:
            pass
        proc = self.run("exec-out", "screencap", "-p", timeout=90.0)
        if proc.returncode != 0 or not proc.stdout.startswith(b"\x89PNG"):
            raise AdbError("screencap did not return a PNG")
        return proc.stdout

    def screencap_small(self) -> bytes:
        """Screenshot downscaled to <= OCR_MAX_WIDTH before OCR/saving.

        Full 1440p frames cost far more to OCR and to show a model than
        a 720p frame, and the panel text is still legible at 720p.
        Falls back to the raw PNG if PIL is unavailable.
        """
        png = self.screencap_png()
        return downscale_png(png, OCR_MAX_WIDTH)

    def ui_dump_text(self) -> str:
        """Screen as text via ``uiautomator dump`` (no screenshot).

        Returns the concatenated ``text``/``content-desc`` attributes,
        plus ``bounds`` for nodes that carry text. Empty string when
        the dump fails or the screen has no text nodes -- callers must
        then fall back to a (cropped) screenshot, never guess.
        """
        try:
            self.shell("uiautomator", "dump", "/sdcard/window_dump.xml", timeout=30.0)
            xml = self.shell("cat", "/sdcard/window_dump.xml", timeout=30.0)
        except AdbError:
            return ""
        texts: list[str] = []
        for m in re.finditer(
            r'text="([^"]*)"(?:[^>]*?content-desc="([^"]*)")?[^>]*?bounds="\[(\d+),(\d+)\]\[(\d+),(\d+)\]"',
            xml,
        ):
            label = m.group(1) or m.group(2) or ""
            if label.strip():
                x1, y1, x2, y2 = (int(m.group(i)) for i in (3, 4, 5, 6))
                texts.append(f"{label}@{(x1 + x2) // 2},{(y1 + y2) // 2}")
        if not texts:  # dump succeeded but regex found nothing: raw fallback
            texts = [t for t in re.findall(r'text="([^"]+)"', xml) if t.strip()]
        return "\n".join(texts)

    def find_in_ui_dump(self, needle: str) -> Optional[tuple[int, int]]:
        """Centre of the first UI node whose text contains ``needle``."""
        for line in self.ui_dump_text().splitlines():
            if needle in line and "@" in line:
                label, coords = line.rsplit("@", 1)
                if needle in label:
                    x, y = coords.split(",")
                    return int(x), int(y)
        return None

    def ui_dump_button_nodes(self) -> list[tuple[str, int, int]]:
        """(label, centre-x, centre-y) of UI nodes that are buttons.

        P0 round-2 fix 2026-12-08: a node counts as a button ONLY if
        it is clickable (``clickable="true"``) or its class is a
        Button. A plain text node is NEVER a button, even when its
        text contains a button-like word ("发送评论" in a task
        description is not a button). Each ``<node>`` is parsed
        attribute by attribute, so attribute order in the dump does
        not matter; nodes without class/clickable attributes count
        as non-buttons. Empty list when the dump fails or has no
        button nodes -- callers must treat that as unreadable.
        """
        try:
            self.shell("uiautomator", "dump", "/sdcard/window_dump.xml", timeout=30.0)
            xml = self.shell("cat", "/sdcard/window_dump.xml", timeout=30.0)
        except AdbError:
            return []
        nodes: list[tuple[str, int, int]] = []
        for chunk in re.finditer(r"<node\b[^>]*/>", xml):
            node = chunk.group(0)
            text_m = re.search(r'text="([^"]*)"', node)
            desc_m = re.search(r'content-desc="([^"]*)"', node)
            label = (text_m.group(1) if text_m else "") or (
                desc_m.group(1) if desc_m else ""
            )
            if not label.strip():
                continue
            click_m = re.search(r'clickable="(true|false)"', node)
            class_m = re.search(r'class="([^"]*)"', node)
            clickable = bool(click_m and click_m.group(1) == "true")
            cls = class_m.group(1) if class_m else ""
            if not (clickable or cls.endswith("Button")):
                continue
            bounds_m = re.search(
                r'bounds="\[(\d+),(\d+)\]\[(\d+),(\d+)\]"', node
            )
            if not bounds_m:
                continue
            x1, y1, x2, y2 = (int(v) for v in bounds_m.groups())
            nodes.append((label, (x1 + x2) // 2, (y1 + y2) // 2))
        return nodes

    def find_button_in_ui_dump(self, needle: str) -> Optional[tuple[int, int]]:
        """Centre of the first BUTTON node whose label contains ``needle``.

        Unlike :meth:`find_in_ui_dump`, plain text nodes (task
        descriptions) never match, even if they contain the needle.
        """
        for label, x, y in self.ui_dump_button_nodes():
            if needle in label:
                return x, y
        return None

    def tap(self, x: int, y: int) -> None:
        self.shell("input", "tap", str(x), str(y))

    def swipe(self, x1: int, y1: int, x2: int, y2: int, ms: int = 300,
              timeout: float = IDLE_SWIPE_TIMEOUT_SECONDS) -> None:
        self.shell(
            "input", "swipe", str(x1), str(y1), str(x2), str(y2), str(ms),
            timeout=timeout,
        )

    def keyevent(self, code: int) -> None:
        self.shell("input", "keyevent", str(code))

    def back(self) -> None:
        self.keyevent(4)

    def stay_awake(self) -> None:
        self.shell("svc", "power", "stayon", "true")

    def wake(self) -> None:
        self.keyevent(26)
        time.sleep(1.0)
        self.swipe(360, 1200, 360, 400)

    def launch_douyin(self) -> None:
        self.shell(
            "monkey", "-p", DOUYIN_PACKAGE,
            "-c", "android.intent.category.LAUNCHER", "1",
        )
        time.sleep(LAUNCH_WAIT_SECONDS)


# ---------------------------------------------------------------------------
# OCR seam
# ---------------------------------------------------------------------------


class OcrBackend(Protocol):
    def text(self, png: bytes) -> str: ...
    def find(self, png: bytes, needle: str) -> Optional[tuple[int, int]]: ...

    def find_all(
        self, png: bytes, needle: str
    ) -> list[tuple[str, int, int, float]]: ...
    """All boxes containing ``needle``: (text, centre x, centre y,
    confidence), reading order, confidence >= 0.5. Added 2026-12-10:
    find() returns only the first match, which is how a promo banner
    (“彩虹夫妇&学而思年终收官大促”) beat the real name row.
    Callers that must tell a name row from a banner use find_all()."""


def rapidocr_text_from_result(result) -> str:
    """Join RapidOCR (box, text, confidence) rows into plain text.

    Keeps rows with confidence >= 0.5, in reading order. Pure helper,
    unit-tested; the engine itself is only touched in RapidOcr.
    """
    if not result:
        return ""
    return "\n".join(text for _, text, conf in result if conf >= 0.5)


class RapidOcr:
    """OCR via rapidocr-onnxruntime (local PaddleOCR models).

    Lazily imports the package so the module still loads (and tests
    still run) on a machine without it -- callers fall back to
    Tesseract then. Run the runner with ``.venv-rapidocr/bin/python``
    to use this backend.
    """

    def __init__(self):
        try:
            from rapidocr_onnxruntime import RapidOCR
        except ImportError as exc:
            raise RuntimeError(
                "rapidocr-onnxruntime is not installed in this python. "
                "Use .venv-rapidocr/bin/python, or fall back to Tesseract."
            ) from exc
        self._eng = RapidOCR()

    def text(self, png: bytes) -> str:
        import tempfile

        with tempfile.NamedTemporaryFile(suffix=".png", delete=True) as fh:
            fh.write(png)
            fh.flush()
            result, _ = self._eng(fh.name)
        return rapidocr_text_from_result(result)

    def find(self, png: bytes, needle: str) -> Optional[tuple[int, int]]:
        """Locate needle text; centre scaled to the 720x1560 screen."""
        matches = self.find_all(png, needle)
        if not matches:
            return None
        _, cx, cy, _ = matches[0]
        return cx, cy

    def find_all(
        self, png: bytes, needle: str
    ) -> list[tuple[str, int, int, float]]:
        """All boxes containing needle, centre scaled to 720x1560."""
        import io
        import tempfile

        from PIL import Image

        with tempfile.NamedTemporaryFile(suffix=".png", delete=True) as fh:
            fh.write(png)
            fh.flush()
            result, _ = self._eng(fh.name)
        if not result:
            return []
        img_w, img_h = Image.open(io.BytesIO(png)).size
        out: list[tuple[str, int, int, float]] = []
        for box, text, conf in result:
            if needle in text and conf >= 0.5:
                xs = [p[0] for p in box]
                ys = [p[1] for p in box]
                cx = sum(xs) / len(xs) * SCREEN_W / img_w
                cy = sum(ys) / len(ys) * SCREEN_H / img_h
                out.append((text, int(cx), int(cy), float(conf)))
        return out


class TesseractOcr:
    """OCR via the tesseract CLI. Raises a clear error when it is missing."""

    def __init__(self, lang: str = "chi_sim+eng"):
        self.lang = lang

    def _run(self, png: bytes, extra: list[str]) -> subprocess.CompletedProcess:
        try:
            return subprocess.run(
                ["tesseract", "stdin", "stdout", "--psm", "6", "-l", self.lang] + extra,
                input=png,
                capture_output=True,
                timeout=60,
            )
        except FileNotFoundError as exc:
            raise RuntimeError(
                "tesseract is not installed. Install it "
                "(macOS: brew install tesseract tesseract-lang) "
                "or supply another OcrBackend. The runner will not "
                "guess panel text without OCR."
            ) from exc

    def text(self, png: bytes) -> str:
        return self._run(png, []).stdout.decode(errors="replace")

    def find(self, png: bytes, needle: str) -> Optional[tuple[int, int]]:
        """Locate needle text and return its centre in screen coordinates.

        TSV coordinates are pixels of the PNG as given (the runner
        downscales screenshots to <= 720 px wide before OCR), so they
        must be scaled to the logical screen like RapidOcr.find does.
        Before this fix they were returned raw: correct only when the
        PNG was already 720x1560, wrong on any other size (e.g. a
        native 1272x2800 Ace 6 frame downscaled to 720 wide would
        have tapped ~44% too far left/up). PIL is required for the
        scaling; without it the raw coordinates are returned as a
        documented best effort.
        """
        matches = self.find_all(png, needle)
        if not matches:
            return None
        _, cx, cy, _ = matches[0]
        return cx, cy

    def find_all(
        self, png: bytes, needle: str
    ) -> list[tuple[str, int, int, float]]:
        """All TSV rows containing needle: (text, centre x, centre y,
        confidence / 100). TSV has no per-word confidence separate
        from the row confidence, so the row confidence is used."""
        proc = self._run(png, ["tsv"])
        scale_x, scale_y = 1.0, 1.0
        try:
            import io

            from PIL import Image

            img_w, img_h = Image.open(io.BytesIO(png)).size
            scale_x, scale_y = SCREEN_W / img_w, SCREEN_H / img_h
        except Exception:
            pass
        out: list[tuple[str, int, int, float]] = []
        for line in proc.stdout.decode(errors="replace").splitlines()[1:]:
            parts = line.split("\t")
            if len(parts) < 12 or not parts[11].strip():
                continue
            if needle in parts[11]:
                x, y, w, h = (int(parts[i]) for i in (6, 7, 8, 9))
                try:
                    conf = float(parts[10]) / 100.0
                except (ValueError, IndexError):
                    conf = 0.0
                if conf < 0.5:
                    continue
                out.append(
                    (
                        parts[11],
                        int((x + w // 2) * scale_x),
                        int((y + h // 2) * scale_y),
                        conf,
                    )
                )
        return out


# ---------------------------------------------------------------------------
# Device stop protection: main() refuses to run by default and exits
# BEFORE any ADB operation (no devices query, no stay-awake, no Douyin
# launch). Running needs an explicit confirmation: --allow-run on the
# command line, or the DOUYIN_FUDAI_ALLOW_RUN=1 environment variable.
# The Huawei Mate 20 Pro resumed drawing on user instruction
# 2026-12-08 17:18; the new phone model is still unconfirmed -- no
# device parameters are invented anywhere.
# ---------------------------------------------------------------------------

DEVICE_RUN_ENV_VAR = "DOUYIN_FUDAI_ALLOW_RUN"
DEVICE_DISABLED_REASON = (
    "设备已停用：未获本轮明确授权，不得编造设备参数。"
    "如需运行，请显式确认：命令行加 --allow-run，"
    "或设置环境变量 DOUYIN_FUDAI_ALLOW_RUN=1。"
)


def device_run_allowed(args) -> tuple[bool, str]:
    """(allowed, reason). Default is refusal; explicit opt-in only."""
    if getattr(args, "allow_run", False):
        return True, ""
    if os.environ.get(DEVICE_RUN_ENV_VAR) == "1":
        return True, ""
    return False, DEVICE_DISABLED_REASON


# ---------------------------------------------------------------------------
# Eligibility (current rules, 2026-12-10): iPhone and Apple MacBook by default;
# other phone brands require explicit --include-other-phones opt-in.
# ---------------------------------------------------------------------------


def is_eligible_prize(text: str, *, include_other_phones: bool = False) -> bool:
    """Runner-facing name for the shared prize predicate
    (statistics_core.is_target_prize): iPhone or Apple MacBook by
    default; other phones require opt-in. Kept as a thin wrapper so
    the scope cannot drift from assess() again."""
    return is_target_prize(text, include_other_phones=include_other_phones)


DIAMOND_AMOUNT_RE = re.compile(r"(\d+(?:\.\d+)?)\s*钻石")


def paid_diamond_amount(text: str) -> Optional[float]:
    """Diamond amount of a paid panel task, if the panel states one.

    The largest amount named wins: the cost must never be understated.
    """
    amounts = [float(v) for v in DIAMOND_AMOUNT_RE.findall(text or "")]
    return max(amounts) if amounts else None


def check_eligible(
    observation: Observation, *, include_other_phones: bool = False
) -> Assessment:
    """Apply the current rules to one observation.

    Returns SKIP for a non-target prize or a watch-time requirement,
    NEEDS_CONFIRMATION for a paid condition. Fan-group join and the
    one-tap specified comment are executable under the current
    authorizations (free fan-group join authorized 2026-12-06; the
    panel's own one-tap comment button is the approved method), so
    unlike statistics_core.assess() -- the conservative primitive --
    they do not block eligibility here once paid conditions are out.
    iPhone and Apple MacBook are eligible by default. Other phone brands
    are skipped unless --include-other-phones is explicitly supplied.
    """
    flags = detect_flags(observation.combined_text)
    if not is_eligible_prize(
        observation.combined_text, include_other_phones=include_other_phones
    ):
        return Assessment(
            observation, Decision.SKIP,
            ("奖品不是 iPhone / MacBook（其他手机默认跳过）",), flags
        )
    if "watch_time" in flags:
        return Assessment(observation, Decision.SKIP, ("有观看时长要求",), flags)
    if "paid" in flags:
        # 1 钻石可直接付（用户 2026-12-08 21:33 授权），超过 1 钻石的
        # 确认框必须停下汇报。但面板任务项的支付按钮尚无任何实测
        # 依据（没有任何一轮实测面板出现过支付控件），不得猜测点
        # 击位置：1 钻石仍先返回确认，待实测到支付按钮后再接自动付。
        amount = paid_diamond_amount(observation.combined_text)
        if amount is not None and amount > 1:
            reason = f"含付费条件（{amount:g} 钻石），超过 1 钻石，须先问用户"
        elif amount == 1:
            reason = "含 1 钻石付费任务（可直接付，但支付按钮尚无实测依据，暂不自动付）"
        else:
            reason = "含付费 / 送礼 / 充抖币条件，须先问用户"
        return Assessment(
            observation,
            Decision.NEEDS_CONFIRMATION,
            (reason,),
            flags,
        )
    if observation.opening_at is None:
        return Assessment(observation, Decision.INCOMPLETE, ("倒计时未读到",), flags)
    return Assessment(
        observation,
        Decision.ELIGIBLE,
        ("手机（一等奖），且无已确认的排除条件",),
        flags,
    )


# ---------------------------------------------------------------------------
# Ledger writing (append-only; same shape as ledger.md)
# ---------------------------------------------------------------------------


def participation_row(
    *,
    entered_at: datetime,
    room: str,
    prize: str,
    conditions: str,
    result: str,
    note: str,
    participated: str = "是",
) -> str:
    stamp = entered_at.strftime("%Y-%m-%d %H:%M:%S")
    return (
        f"| {stamp} | {room} | {prize} | {conditions} | {participated} | "
        f"{result} | {note} |\n"
    )


def stat_section(
    *,
    started_at: datetime,
    ended_at: datetime,
    title: str,
    lines: Sequence[str],
) -> str:
    head = (
        f"## 统计记录 {started_at.strftime('%Y-%m-%d %H:%M')}–"
        f"{ended_at.strftime('%H:%M')}（{title}）\n"
    )
    return head + "".join(f"- {line}\n" for line in lines) + "\n"


# ---------------------------------------------------------------------------
# Runner
# ---------------------------------------------------------------------------


@dataclass
class RoomState:
    room: str
    last_openings: list[datetime] = field(default_factory=list)
    drop_streak: int = 0
    last_participants: Optional[int] = None
    skip_until: Optional[datetime] = None


@dataclass
class Runner:
    adb: Adb
    ocr: OcrBackend
    ledger_path: Path
    dry_run: bool = False
    until: Optional[datetime] = None
    rooms: dict[str, RoomState] = field(default_factory=dict)
    latencies: list[float] = field(default_factory=list)
    log: Callable[[str], None] = print
    excluded_skip_logged: set[str] = field(default_factory=set)
    session_skipped_rooms: set[str] = field(default_factory=set)
    skip_segment_key: str = ""
    recorded_openings: set[tuple[str, datetime]] = field(default_factory=set)
    ledger_errors: list[str] = field(default_factory=list)
    include_other_phones: bool = False
    last_empty_scan_at: Optional[datetime] = None
    last_scan_at: Optional[datetime] = None
    last_scan_results: list[Assessment] = field(default_factory=list)
    # Entry-state tracking (GPT-6 裁决 2026-12-10 修复进房状态漏判）：
    # 物理状态（是否进房）、页面状态、身份状态分开记录——19:00
    # 复测 retest-result.json 写 entered:false，但截图证明手机在
    # 目标房内；三者混在一起就看不出漏判。
    last_entry_state: Optional[str] = None
    last_page_state: Optional[str] = None
    last_identity_status: Optional[str] = None
    last_identity_actual: Optional[str] = None
    last_entry_checks: list = field(default_factory=list)
    # Exit state (GPT-6 裁决 2026-12-11 福袋徽章漏判与退出状态恢复）：
    # EXIT_VERIFIED（确认回到列表页）/ EXIT_PENDING（进行中）/
    # EXIT_UNKNOWN（多次复查仍无法判断）/ EXIT_FAILED（有限恢复
    # 后仍在房内或弹窗关不掉）。只有 EXIT_VERIFIED 才算退出成功。
    last_exit_state: Optional[str] = None
    # 2026-12-10 GPT-6 裁决：默认改红米（主力机），与 main() 同步；
    # 华为备用机须显式 --device-profile mate20pro。
    device_profile: dict = field(default_factory=lambda: DEVICE_PROFILES["redmi-k100"])

    # -- low-level helpers -------------------------------------------------

    def shot_text(self) -> tuple[bytes, str]:
        # Downscaled by default: a 720p frame OCRs the same panel text
        # for a fraction of the cost of a 1440p frame.
        png = self.adb.screencap_small()
        return png, self.ocr.text(png)

    def shot_region_text(self, region_name: str) -> tuple[bytes, str]:
        """OCR only one region (countdown / panel / button)."""
        png = self.adb.screencap_png()
        cropped = crop_png(png, REGIONS[region_name])
        return cropped, self.ocr.text(cropped)

    def ui_text_or_shot(self) -> str:
        """Cheapest read first: UI dump text, else a cropped screenshot."""
        text = self.adb.ui_dump_text()
        if text.strip():
            return text
        _, text = self.shot_region_text("panel")
        return text

    def shot_find(self, png: bytes, needle: str) -> Optional[tuple[int, int]]:
        return self.ocr.find(png, needle)

    def close_popups(self) -> None:
        """Close coupon / prize-wheel popups blocking the bag icon."""
        for _ in range(3):
            # 券弹窗返回键关不掉（2026-12-10 复测：6 次 back 无效）：
            # 先识别并走 dump 节点关闭，关不掉就停，不要死磕 back。
            if self._classify_page() == "coupon":
                if not self.close_coupon_popup():
                    return
                continue
            # UI dump first: no screenshot when the popup text is in the dump.
            hit = self.adb.find_in_ui_dump("立即用券") or self.adb.find_in_ui_dump("抽")
            if hit is None:
                png, _ = self.shot_text()
                hit = self.shot_find(png, "立即用券") or self.shot_find(png, "抽")
            if hit is None:
                return
            if not self.dry_run:
                self.adb.back()
            time.sleep(1.5)

    def _classify_page(self) -> str:
        """Classify the current screen: 'list' | 'room' | 'coupon' | 'unknown'.

        2026-12-10 复测教训：leave_room() 旧逻辑用“说点什么/发送
        不在 dump 里”判退出，UI dump 为空时也判 True，实机已证实
        仍在房内却判退出成功。此处空读数一律判 unknown，绝不判 list。
        列表页正向特征（3 轮实测 after-exit OCR 一致）：标题“正在直播”
        ＋ 底部“暂时没有更多了”或 ≥2 个“卖货”卡片标签；房内特征：
        “说点什么/发送/本场点赞”；券弹窗特征：“无门槛券/开心收下”
        （弹窗盖在房内时仍优先判 coupon，因其上方“本场点赞”仍可见）。
        2026-12-10 19:00 复测漏判的根因：dump 有节点但无特征时
        这里直接判 unknown、从不截图——房间加载期评论区节点还没
        渲染，dump 就是有节点无特征。现改为落到截图 OCR 再判，
        截图里有房内特征就判 room，没特征才判 unknown。
        """
        # Dump 先行：dump 能判定就不截图（省一次截图往返，也避免
        # 打乱调用方的 OCR 读数顺序）。只有 dump 为空/无法判定时
        # 才用截图 OCR 兜底。
        try:
            dump = self.adb.ui_dump_text()
        except Exception:
            dump = ""
        if dump.strip():
            if any(m in dump for m in ("无门槛券", "开心收下")):
                return "coupon"
            # 房内特征：评论区，以及只在房内出现的福袋面板文字
            # （面板打开时评论区被盖住，dump 里只有面板文字，仍算房内）。
            if any(m in dump for m in _ROOM_MARKERS):
                return "room"
            if "正在直播" in dump:
                # 列表页候选：dump 在列表页只有“返回/正在直播”
                # 两个节点，须截图确认标题也在画面上才算数（两个
                # 独立来源同时确认标题，本身就是组合特征）。
                try:
                    _, screen = self.shot_text()
                except Exception:
                    screen = ""
                if "正在直播" in screen:
                    return "list"
            # Dump 有节点但无特征（房间加载期常见）：不要直接判
            # unknown，落到下面的截图 OCR 再判。
        try:
            _, screen = self.shot_text()
        except Exception:
            screen = ""
        if not screen.strip():
            return "unknown"
        if any(m in screen for m in ("无门槛券", "开心收下")):
            return "coupon"
        if any(m in screen for m in _ROOM_MARKERS):
            return "room"
        if "正在直播" in screen and (
            "暂时没有更多了" in screen or screen.count("卖货") >= 2
        ):
            return "list"
        return "unknown"

    def close_coupon_popup(self) -> bool:
        """Close the 抖音支付 coupon popup (0.01元得10.08元无门槛券).

        返回键关不掉它（2026-12-10 复测：前后 6 次 back 无效）。
        优先点 UI dump 里可点击的“关闭”节点；没有可点击节点时
        再点任意“关闭”文字节点。绝不点“开心收下”（领取/付款），
        绝不写死 (48,625)：那只是单次人工点按的观察，未经多轮
        验证，不得进生产代码。点后重新分类页面确认弹窗消失；
        无法确认时返回 False。
        """
        for _ in range(2):
            if not self.dry_run:
                hit = self.adb.find_button_in_ui_dump("关闭")
                if hit is None:
                    hit = self.adb.find_in_ui_dump("关闭")
            else:
                hit = None
            if hit is None:
                self.log("券弹窗：UI dump 里没有“关闭”节点，停止（不写死坐标）")
                return False
            if not self.dry_run:
                self.adb.tap(*hit)
            time.sleep(1.5)
            page = self._classify_page()
            if page in ("room", "list"):
                return True
            if page == "coupon":
                continue
            return False
        return False

    # -- follow/live-room navigation ---------------------------------------

    def ensure_live_list(self) -> bool:
        """Make sure the phone shows the “正在直播” list page.

        The list page is recognised by its title text (UI dump first,
        cropped screenshot second). From any other Douyin page, the
        system Back key walks up to it. No navigation coordinates are
        guessed: the “我 / 关注 / 直播中” text-node route was removed
        because the live list page exposes no room-name text nodes
        (redmi UI dump 2026-12-10 12:17: only “返回” and “正在直播”),
        and substring matching on the one-character label “我” can tap
        the wrong node.
        """
        for _ in range(3):
            try:
                dump = self.adb.ui_dump_text()
            except Exception:
                dump = ""
            if "正在直播" in dump:
                return True
            try:
                _, screen = self.shot_text()
            except Exception:
                screen = ""
            if "正在直播" in screen:
                return True
            if not self.dry_run:
                try:
                    self.adb.back()
                except Exception:
                    pass
            time.sleep(1.5)
        try:
            dump = self.adb.ui_dump_text()
        except Exception:
            dump = ""
        if "正在直播" in dump:
            return True
        self.log("未回到“正在直播”列表页，无法进房")
        return False

    def _record_entry_state(self, state: str) -> str:
        """Record one entry-state check (time + state) and return it.

        每次调用都对应一次重新截图 + OCR（不复用旧状态），调用
        记录供复测核对三次等待是不是真的每次都重新读了页面。
        """
        self.last_entry_state = state
        self.last_entry_checks.append(
            {"at": datetime.now().strftime("%H:%M:%S"), "state": state}
        )
        return state

    def _name_state(self, room: str) -> str:
        """Confirm the room by its top-bar name: 'room_confirmed' |
        'wrong_room' | 'room_candidate' (name unreadable).

        只有名字匹配才算确认（room_confirmed）；名字对不上是别的房
        （wrong_room，调用方安全退出）；名字读不到是候选房
        （room_candidate，调用方继续等）。绝不把“不是列表页”
        当成“在目标房里”。
        """
        status, actual = self._verify_room_identity(room)
        self.last_identity_status = status
        self.last_identity_actual = actual
        if status == "match":
            return self._record_entry_state("room_confirmed")
        if status == "mismatch":
            return self._record_entry_state("wrong_room")
        return self._record_entry_state("room_candidate")

    def _entry_state(self, room: str) -> str:
        """Entry page state, layered (GPT-6 裁决 2026-12-10 修复进房
        状态漏判）: 'list' | 'loading' | 'room_candidate' |
        'room_confirmed' | 'wrong_room' | 'unknown'.

        2026-12-10 19:00 复测漏判：手机已进彩虹夫妇房，_classify_page
        连续判 unknown（dump 有节点无特征就直接判 unknown，从不截图；
        评论区“说点什么”还没渲染），_entry_state 只看屏幕有没有文字
        就判 loading，2.5 分钟没认出已进房。修法：
        * _classify_page() 在 dump 无特征时落到截图 OCR 再判。
        * 顶部栏主播名是最早出现的房内特征（比评论区先渲染）：页面
          不是列表页、又没有房内特征时，用顶部栏名字核实——名字对上
          即 room_confirmed；名字对不上是别的房（wrong_room）；顶部
          栏读不到才是 loading/unknown。顶部栏只在屏幕没有“正在直播”
          标题时才用来核实（列表页的顶部栏是标题区，不含卡片名，
          17:30 列表截图实测卡片名行在 y≥470，顶部栏 y<420 不含它）。
        * 只有 room_confirmed 才能开面板；不降低身份确认标准。
        每次调用都重新截图 + OCR。
        """
        page = self._classify_page()
        self.last_page_state = page
        if page == "list":
            return self._record_entry_state("list")
        if page in ("room", "coupon"):
            return self._name_state(room)
        # page == "unknown": dump 与截图都无特征。再读一次屏幕：
        # 空白是 unknown；有房内特征就核实名字；有列表标题是 list；
        # 都没有时顶部栏名字可能是唯一已渲染的房内特征。
        try:
            _, screen = self.shot_text()
        except Exception:
            screen = ""
        if not screen.strip():
            return self._record_entry_state("unknown")
        if any(m in screen for m in _ROOM_MARKERS):
            return self._name_state(room)
        if "正在直播" in screen:
            return self._record_entry_state("list")
        return self._name_state(room)

    def _tap_avatar_and_confirm(self, x: int, y: int, room: str) -> str:
        """Long-press a list card's avatar circle for 300 ms, then
        confirm entry. Returns 'entered' | 'on_list' | 'wrong_room' |
        'unresolved'.

        2026-12-10 Stage A 实测（广东夫妇房，3 轮）：普通点按
        3/3 失效、长按 300ms 3/3 成功；样本仍少，只把此处改
        为长按，不宣称已完全解决，也不改其他点按。
        GPT-6 裁决 2026-12-10（修复进房状态漏判）：进房后等加载，
        最多等 3 次；room_candidate/loading/unknown 时只等，绝不
        重 tap、绝不滑动；wrong_room 立即停（进错房）；始终无法
        确认就返回 unresolved，调用方停止进房。身份核实已在
        _entry_state 里做过（room_confirmed 即名字已匹配），这里
        不再重复核实——重复核实会在 OCR 抖动时把已确认的进房
        又判掉。
        """
        if not self.dry_run:
            self.adb.swipe(x, y, x, y, 300)
        for attempt in range(3):
            time.sleep(3.0)
            state = self._entry_state(room)
            if state == "room_confirmed":
                return "entered"
            if state == "list":
                self.log(f"{room}：长按 300ms 头像圈 ({x},{y}) 后仍在列表页，未进入")
                return "on_list"
            if state == "wrong_room":
                self.log(
                    f"{room}：进错房（实际房间："
                    f"{self.last_identity_actual or '未知'}），停止"
                )
                return "wrong_room"
            self.log(
                f"{room}：进房后页面 {state}，等待加载"
                f"（{attempt + 1}/3），不重 tap"
            )
        self.log(f"{room}：进房后页面状态始终无法确认，停止")
        return "unresolved"

    def _verify_room_identity(self, room: str) -> tuple[str, Optional[str]]:
        """Verify the current room IS ``room``. Returns (status, actual).

        硬门禁（GPT-6 裁决 2026-12-10）：进房后必须核实房间身份，
        否则绝不开福袋面板、绝不参加。主播名在直播间顶部栏
        （REGIONS["top"]，D 阶段房内截图实测主播名在顶部）：只
        OCR 顶部栏，栏里有房间名即 match；栏里有文字但没有房间名
        即 mismatch（actual 取栏里文字，供日志记录实际房间）；
        栏里读不到任何文字即 unknown。mismatch 与 unknown 都不许
        继续处理福袋。只读顶部栏，不读全屏——评论区里提到别的主播
        名不能算身份证据。
        """
        try:
            _, top_text = self.shot_region_text("top")
        except Exception:
            return "unknown", None
        if room in top_text:
            return "match", room
        if not top_text.strip():
            return "unknown", None
        actual = " / ".join(
            ln.strip() for ln in top_text.splitlines() if ln.strip()
        )[:60]
        return "mismatch", actual or None

    def enter_room(self, room: str) -> bool:
        """Enter a live room from the “正在直播” list via its avatar circle.

        The list page exposes no room-name text nodes (verified by UI
        dump 2026-12-10 12:17), so the room is located by OCR on a
        fresh screenshot and entered by tapping the avatar circle on
        the same row: left column x=60, right column x=430
        (ledger-verified 2026-12-10; see DEVICE_PROFILES). The avatar
        y is the OCR name row's y. When the room is not visible, the
        list is scrolled once and searched again (at most 3 views).

        2026-12-10 GPT-6 裁决（修复进房错位及房间身份门禁）：
        * 找名字行不用 find() 的第一个匹配（卡片横幅会抢先），用
          select_room_name_row() 在全部 OCR 框里区分名行与横幅；
          识别不到唯一可信名行就不点按。
        * 进房后先等加载（LOADING 时不重 tap、不滑动），再硬核实
          房间身份：身份不符或无法确认时安全退出、绝不开福袋、
          绝不参加、不记成功。进错房绝不算成功。
        * 列表滑动只在确认仍在列表页时才允许；页面状态无法判断
          就停。
        """
        if not self.ensure_live_list():
            return False
        avatar_left, avatar_right = self.device_profile["live_list_avatar_x"]
        split_x = self.device_profile["live_list_avatar_column_split_x"]
        scroll = self.device_profile["live_list_scroll"]
        for view in range(3):
            # 安全边界：只有确认仍在列表页，才允许找房或滑动。
            if not self.ensure_live_list():
                self.log(f"{room}：不在直播列表页，停止进房")
                return False
            png, _ = self.shot_text()
            row = select_room_name_row(self.ocr.find_all(png, room), room)
            if row is None:
                self.log(f"{room}：列表中未识别到唯一可信的名字行，不点按")
            else:
                name_x, name_y = row
                ax = avatar_left if name_x < split_x else avatar_right
                outcome = self._tap_avatar_and_confirm(ax, name_y, room)
                if outcome == "entered":
                    # 身份已在 _entry_state 里核实过（room_confirmed
                    # 即顶部栏名字已匹配），不再重复核实。
                    return True
                if outcome == "wrong_room":
                    self.log(
                        f"{room}：进错房（实际房间："
                        f"{self.last_identity_actual or '未知'}），"
                        "安全退出，不开福袋"
                    )
                    self.leave_room()
                    return False
                if outcome == "unresolved":
                    self.log(f"{room}：进房后状态无法确认，停止（不滑动、不重 tap）")
                    return False
                self.log(f"{room}：头像圈点按后未确认进入，换视图重试")
            if view < 2 and not self.dry_run:
                if not self.ensure_live_list():
                    self.log(f"{room}：滑动前不在直播列表页，停止进房")
                    return False
                self.adb.swipe(*scroll)
                time.sleep(1.5)
        self.log(f"{room}：列表中未找到该房间或进房失败")
        return False

    def leave_room(self) -> bool:
        """Back out of a live room; True ONLY on positive list
        confirmation (EXIT_VERIFIED).

        退出状态（GPT-6 裁决 2026-12-11 福袋徽章漏判与退出状态恢复，
        记在 self.last_exit_state）：EXIT_VERIFIED（确认回到列表页，
        唯一算成功的状态）/ EXIT_PENDING（进行中）/ EXIT_UNKNOWN
        （多次复查仍无法判断）/ EXIT_FAILED（有限恢复后仍在房内或
        弹窗关不掉）。退出动作与退出核实分开：按返回键只是动作，
        回到列表页才是核实。
        旧逻辑（dump 里无“说点什么/发送”即判 True）在 dump 为空时
        假确认，复测两轮因此误判。2026-12-10 19:25 复测的另一极端：
        dump 与截图均为空时立即停住、没能自动退房。现改为：页面
        无法判断时等一等再重新截图复查（过渡期的短暂空白会过去），
        有限次数（EXIT_RECOVERY_MAX）后仍无法判断记 EXIT_UNKNOWN、
        绝不记退出成功；返回键可能先关掉购物车而不是退房，所以
        每次按返回后都要重新判断页面状态——不盲目连按返回。
        """
        self.last_exit_state = "EXIT_PENDING"
        backs = 0
        unknowns = 0
        for _ in range(10):
            page = self._classify_page()
            if page == "list":
                self.last_exit_state = "EXIT_VERIFIED"
                return True
            if page == "coupon":
                if not self.close_coupon_popup():
                    self.log("退出直播间：券弹窗无法关闭，停止")
                    self.last_exit_state = "EXIT_FAILED"
                    return False
                continue
            if page == "room":
                if backs >= 2:
                    self.log("退出直播间：已按 2 次返回仍在房内，停止")
                    self.last_exit_state = "EXIT_FAILED"
                    return False
                if not self.dry_run:
                    try:
                        self.adb.back()
                    except Exception:
                        pass
                backs += 1
                time.sleep(1.0)
                continue
            # unknown: 读不到页面状态。绝不盲目按返回（可能退房，
            # 也可能关掉一个看不见的遮挡层），也不立即判失败：
            # 等一等再重新截图复查，有限次数后仍无法判断记 UNKNOWN。
            unknowns += 1
            if unknowns >= EXIT_RECOVERY_MAX:
                self.log("退出直播间：多次复查仍无法判断页面，记 EXIT_UNKNOWN，停止")
                self.last_exit_state = "EXIT_UNKNOWN"
                return False
            self.log(
                f"退出直播间：页面无法判断，等待复查"
                f"（{unknowns}/{EXIT_RECOVERY_MAX}）"
            )
            time.sleep(2.0)
        self.log("退出直播间未能确认，停止继续点按")
        self.last_exit_state = "EXIT_FAILED"
        return False

    # -- room entry --------------------------------------------------------

    def open_bag_panel(self, room: str) -> Optional[str]:
        """Enter a room and open its lucky-bag panel. Returns OCR text.

        2026-12-10 复测教训：无福袋时左上角只有橙色优惠券图标，
        点 (50,350)/(130,350) 会打开券弹窗。OCR 文本无法区分两者，
        所以点按前先用图标颜色确认粉色礼物徽章确实在左/右哪一侧
        （见 find_badge_side），只点该侧的候选坐标；没有徽章就不
        点，记“无袋子、未点按”，等下一轮重拍（徽章出现时间不固定）
        或走购物车兜底。
        GPT-6 裁决 2026-12-11（福袋徽章漏判与退出状态恢复）：有界
        状态检查流程——每次徽章检查都重新截图 + OCR（不复用旧结果）；
        识别出遮挡层（购物车/其他面板）类型后安全关掉，再重新截图
        复查；合理时间内有限次复查，每次记时间/结果；仍无法确认
        记 UNKNOWN、不参加、不猜坐标、不盲点、安全退出。徽章位置
        保持动态识别（不假设只在左上角、不退回固定坐标），不把券
        图标/计时当成袋子，购物车兜底关掉后再做下一次徽章检查。
        不只加一个固定长等待。
        """
        self.close_popups()
        cart_tried = False
        for attempt in range(BADGE_CHECK_MAX):
            png, _ = self.shot_text()
            side = find_badge_side(png)
            self.log(
                f"{room}：徽章检查（{attempt + 1}/{BADGE_CHECK_MAX}）："
                f"{side or '无徽章（只有优惠券或无法判断）'}"
            )
            if side:
                for x, y in self.device_profile["bag_icon_candidates"]:
                    if (side == "left") != (x < 90):
                        continue
                    self.log(f"{room}：徽章在{side}侧，点 ({x},{y})")
                    if not self.dry_run:
                        self.adb.tap(x, y)
                    time.sleep(ENTRY_TO_PANEL_SECONDS / ENTRY_RETRIES)
                    png, text = self.shot_text()
                    if "福袋" in text and ("倒计时" in text or "开奖" in text):
                        return text
                # 点了徽章但面板没打开：不死磕，落到购物车兜底再复查。
            if not cart_tried:
                cart_tried = True
                cart_text = self._cart_fallback(room)
                if cart_text:
                    return cart_text
                # 购物车已关掉（或本来就没打开）：循环继续，做一次
                # 新的徽章检查——徽章可能在购物车开着时才出现。
            time.sleep(2.0)
        self.log(f"{room}：多次检查未确认福袋徽章，记 UNKNOWN，不参加")
        return None

    def _cart_fallback(self, room: str) -> Optional[str]:
        """Open the cart, look for a lucky-bag entry, and ALWAYS close
        the cart before returning without a bag (GPT-6 裁决 2026-12-11：
        旧代码打开购物车后没找到袋子时不关购物车，2026-12-10 19:25
        复测事后购物车还开着）。找到袋子并打开面板时返回面板文本
        （面板开着，不关）；没找到时关掉购物车再返回 None。
        """
        if not self.dry_run:
            self.adb.tap(*self.device_profile["cart_tap"])
            time.sleep(3.0)
        png, text = self.shot_text()
        hit = self.shot_find(png, "福袋")
        if hit and not self.dry_run:
            self.adb.tap(*hit)
            time.sleep(4.0)
            _, text = self.shot_text()
            if "开奖" in text:
                return text
        self._close_cart_panel(room)
        return None

    def _close_cart_panel(self, room: str) -> bool:
        """Close an open cart panel and confirm the room page is back.
        Only presses Back when the room markers are gone (the cart or
        another overlay is covering the room); if the room is still
        visible the cart never opened and no Back is pressed. Returns
        True when the room page is confirmed afterwards."""
        page = self._classify_page()
        if page in ("room", "coupon"):
            # 房内仍可见：购物车没打开（或已经关掉），不用按返回。
            return True
        if page == "list":
            self.log(f"{room}：关购物车前已回到列表页，不再按返回")
            return False
        # page == "unknown": 房内特征消失。先等一等再重新截图
        # （过渡期的短暂空白会过去），仍无法判断才按一次返回。
        time.sleep(2.0)
        page = self._classify_page()
        if page in ("room", "coupon"):
            return True
        if page == "list":
            self.log(f"{room}：关购物车前已回到列表页，不再按返回")
            return False
        self.log(f"{room}：购物车可能开着，按一次返回关掉，再确认页面")
        if not self.dry_run:
            self.adb.back()
            time.sleep(1.0)
        page = self._classify_page()
        if page in ("room", "coupon"):
            return True
        self.log(f"{room}：购物车关闭后页面仍无法确认（{page}），不继续")
        return False

    def reenter_once(self) -> None:
        if not REENTER_ONCE or self.dry_run:
            return
        self.adb.back()
        time.sleep(2.0)
        self.adb.back()
        time.sleep(2.0)

    # -- opening verification ----------------------------------------------

    def verify_opening(
        self, room: str, first_text: str, first_at: datetime
    ) -> tuple[Optional[datetime], bool]:
        """Second screenshot: the countdown must move with elapsed time.

        Returns (opening_at, verified). Unverified times stay approximate
        and must be written with 约, never as fixed HH:MM:SS.
        """
        # 2026-12-10：每次读数绑定其来源子串与当前帧文本；两帧读数
        # 各自独立解析，绝不复用旧帧读数。来源子串写入日志供人工核对。
        first, first_src = parse_countdown_with_source(first_text)
        if first is None:
            return None, False
        time.sleep(VERIFY_DELAY_SECONDS)
        _, second_text = self.shot_text()
        second, second_src = parse_countdown_with_source(second_text)
        self.log(
            f"倒计时核对：首次 {first_src!r}→{first}s；"
            f"二次 {second_src!r}→{second}s"
        )
        if second is None:
            return first_at + timedelta(seconds=first), False
        elapsed = VERIFY_DELAY_SECONDS + SCREENSHOT_ROUND_TRIP_SECONDS
        delta = first - second
        verified = abs(delta - elapsed) <= VERIFY_TOLERANCE_SECONDS
        opening = first_at + timedelta(seconds=first)
        return opening, verified

    # -- participation ------------------------------------------------------
    # One-tap comment, three states (user 2026-12-08), with an explicit
    # tri-state panel classification (see _classify_panel_state):
    #   * participated: panel explicitly shows 任务已完成 / 等待开奖 /
    #     已参与 -> stop tapping at once and record success.
    #   * not_done: panel explicitly shows the task still incomplete
    #     (e.g. "任务 (0/2)" or the one-tap button text) -> a tap is
    #     allowed; only after a tap AND a fresh panel read that still
    #     shows not_done may ONE confirmed failure be counted.
    #   * unknown: UI dump empty / OCR failed / panel unreadable, or
    #     the panel text shows neither state -> NEVER count a
    #     confirmed failure and NEVER tap again blindly. Re-check the
    #     panel; after 3 unknown re-checks abandon the round with
    #     reason "状态不明" so the loop cannot hang.
    # Three CONFIRMED failures in one round = give up on this room, go
    # to the next room; no re-entry, no waiting, no manual typing
    # (except 陈泽, whose panel itself requires manual input -- that is
    # handled outside this function, by the user, not by the runner).
    last_comment_failures: int = 0
    last_comment_abandon_reason: str = ""

    # Markers that explicitly show the task is still incomplete (P0
    # final fix 2026-12-08, tightened again in the P0 round-2 fix
    # 2026-12-08). A bare "任务" on its own is NOT evidence:
    # ordinary task descriptions ("福袋任务说明：…", "任务说明：…")
    # carry the word without saying the task is undone. Only an
    # explicit incomplete state counts: a progress fraction that is
    # not finished yet ("任务 (0/2)", "任务 1/2"), the words
    # "任务未完成", or a button whose label means the comment still
    # has to be sent ("一键发表评论", "去发表评论", "发表评论").
    # P0 round-2: a button label counts ONLY when it comes from a
    # proven button source (see _classify_panel_state): a clickable
    # UI-dump node. P0 round-3 (2026-12-08) removed the OCR
    # fallback: OCR text cropped to the panel's button region can
    # NOT prove the words belong to a real button -- OCR returns
    # only text and a coordinate, with no clickable/control
    # information -- so it is no longer button evidence at all.
    # A button-like word inside plain panel text -- e.g. a task
    # description saying "发送评论即可参与" -- is NOT button
    # evidence and must classify as unknown, never not_done.
    # A panel read without any of these (and without a participated
    # marker) is NOT evidence of failure -- it is unreadable /
    # ambiguous.
    PANEL_NOT_DONE_BUTTONS = ("一键发表评论", "去发表评论", "发送评论", "发表评论")
    PANEL_NOT_DONE_PROGRESS_RE = re.compile(r"任务\s*[（(]?\s*(\d+)\s*/\s*(\d+)")

    @staticmethod
    def _classify_panel_state(text: str, button_texts: str = "") -> str:
        """Tri-state panel reading: "participated" | "not_done" | "unknown".

        - "participated": panel explicitly shows 任务已完成 / 等待开奖 /
          已参与.
        - "not_done": panel EXPLICITLY shows the task still
          incomplete: a progress fraction not yet finished
          ("任务 (0/2)"), the words "任务未完成", or a button label
          that is PROVEN to be a button. Proof means the label
          appears in ``button_texts`` -- text of clickable UI-dump
          nodes ONLY (see _panel_button_texts). Since P0 round-3
          (2026-12-08) OCR text is never button evidence: OCR
          returns only text and a coordinate and cannot prove the
          words belong to a real clickable button. A button-like
          word in plain panel text (task description, rules,
          activity intro) is NOT proof: with no ``button_texts``
          it classifies as unknown, never not_done. A bare "任务"
          (ordinary task description) is NOT enough either.
        - "unknown": UI dump empty / OCR failed / panel unreadable, or
          readable text that shows neither state, or button/layout
          information too weak to tell a button from prose.
          Callers must re-check, never count this as a confirmed
          failure, never tap blindly.
        """
        if not text or not text.strip():
            return "unknown"
        if (
            "任务已完成" in text or "等待开奖" in text or "已参与" in text
        ):
            return "participated"
        if "任务未完成" in text:
            return "not_done"
        progress = Runner.PANEL_NOT_DONE_PROGRESS_RE.search(text)
        if progress and int(progress.group(1)) < int(progress.group(2)):
            return "not_done"
        if button_texts and any(
            m in button_texts for m in Runner.PANEL_NOT_DONE_BUTTONS
        ):
            return "not_done"
        return "unknown"

    def _panel_shows_participated(self, text: str) -> bool:
        return self._classify_panel_state(text) == "participated"

    def _panel_state_text(self) -> str:
        """Current panel text, UI dump first, cropped screenshot fallback.

        P0 final fix 2026-12-08: an exception in ANY read step (UI
        dump, screenshot, OCR) is "unknown", never a failure and never
        a reason to tap. The caller classifies an empty return as
        unknown and re-checks instead of counting a failure.
        """
        try:
            text = self.adb.ui_dump_text()
        except Exception:
            text = ""
        if text.strip():
            return text
        try:
            _, text = self.shot_region_text("panel")
        except Exception:
            return ""
        return text

    def _panel_button_texts(self) -> str:
        """Button evidence only, never plain panel text.

        P0 round-3 fix 2026-12-08: a button label is trusted ONLY
        from a clickable UI-dump node (see
        ``Adb.ui_dump_button_nodes``). The P0 round-2 OCR fallback
        -- OCR text cropped to the panel's button region
        (``REGIONS["button"]``, the bottom button row) when the
        dump yielded no button node -- is REMOVED: that text cannot
        prove the words belong to a real button. OCR returns only
        text and a coordinate, with no clickable/control
        information, so an ordinary instruction ("点击一键发表评论
        参与抽奖") sitting in the bottom strip was indistinguishable
        from a real button and could be tapped. Ordinary task
        descriptions, rules and activity intros never reach this
        return value. Empty string means no reliable button
        evidence: callers must treat that as unknown, never guess
        a button from plain text or OCR coordinates.
        """
        try:
            nodes = self.adb.ui_dump_button_nodes()
        except Exception:
            nodes = []
        if nodes:
            return "\n".join(label for label, _, _ in nodes)
        return ""

    def _read_panel_state(self) -> str:
        return self._read_panel_state_and_text()[0]

    def _read_panel_state_and_text(self) -> tuple[str, str]:
        """Classify the current panel, with button evidence kept apart.

        Plain panel text is classified first: participated markers,
        "任务未完成" and an unfinished progress fraction are
        explicit on their own. Only when that says unknown do we
        consult proven button evidence -- a button-like word in
        plain text must never turn an unknown panel into not_done.
        Returns (state, panel_text) so callers that need the text
        for the strict success confirmation do not read twice.
        """
        panel_text = self._panel_state_text()
        state = self._classify_panel_state(panel_text)
        if state == "unknown":
            state = self._classify_panel_state(
                panel_text, button_texts=self._panel_button_texts()
            )
        return state, panel_text

    @staticmethod
    def _panel_confirms_success(text: str) -> bool:
        """Strict post-participation confirmation (GPT-6 闭环验收，
        2026-12-10): BOTH “任务已完成 等待开奖” and “请勿离开直播间”
        must appear in the panel text. A single marker (“已参与”,
        or only one of the two) is NOT success: the caller must
        re-check and never report a success it cannot prove.
        """
        if not text:
            return False
        return (
            "任务已完成" in text
            and "等待开奖" in text
            and "请勿离开直播间" in text
        )

    def _find_comment_button(self) -> tuple[Optional[tuple[int, int]], str]:
        """Locate the one-tap button; returns (coords, last panel text).

        P0 round-3 fix 2026-12-08: the button is located ONLY from
        a clickable UI-dump node (see
        ``Adb.find_button_in_ui_dump``). The P0 round-2 OCR fallback
        -- ``shot_find`` on the cropped button region -- is REMOVED:
        an OCR hit only proves the words appear somewhere in that
        strip, not that they belong to a real clickable button, so
        an ordinary instruction ("点击一键发表评论参与抽奖") could
        be mistaken for the button and tapped. When the dump yields
        no button node, return (None, ""): the caller re-checks the
        panel and abandons as unknown instead of tapping blindly.
        Any read step that raises (UI dump) is treated the same way:
        (None, "") -- the caller re-checks the panel instead of
        tapping blindly or counting a failure.
        """
        try:
            hit = self.adb.find_button_in_ui_dump(
                "一键发表评论"
            ) or self.adb.find_button_in_ui_dump("去发表评论")
            if hit is not None:
                try:
                    return hit, self.adb.ui_dump_text()
                except Exception:
                    return hit, ""
        except Exception:
            pass
        return None, ""

    def _abandon_unknown(self, confirmed_failures: int, detail: str) -> str:
        """Shared exit for the unknown state: never counts a failure."""
        self.last_comment_failures = confirmed_failures
        self.last_comment_abandon_reason = (
            f"状态不明：{detail}，未累计确认失败，未重复点击"
        )
        return "action_failed"

    def _observe_after_uncertain_tap(self, confirmed_failures: int) -> str:
        """Read-only re-observation after a tap whose result is uncertain.

        P0 round-2 fix 2026-12-08: a tap exception does NOT prove the
        tap never reached the phone -- the device may have executed
        it and only the reply/transport failed. The result is
        UNCERTAIN: never tap the same button again, never retry to
        "clear" the uncertainty, never count a confirmed failure.
        Only read-only panel reads are allowed here. If one shows
        participated, the tap did land; otherwise abandon as unknown
        and let the caller move on to the next room. "Still seeing
        some keyword" is NOT proof the tap did not land.
        """
        for _ in range(COMMENT_TAP_RETRIES):
            time.sleep(2.0)
            if self._read_panel_state() == "participated":
                return "participated"
        return self._abandon_unknown(
            confirmed_failures,
            "点击后发生异常，结果不确定（设备可能已执行），未再点击、未累计确认失败",
        )

    def participate(self, room: str) -> str:
        """Tap the panel's one-tap comment button. Never type by hand."""
        self.last_comment_failures = 0
        self.last_comment_abandon_reason = ""
        confirmed_failures = 0
        unknown_rechecks = 0
        while True:
            state, panel_text = self._read_panel_state_and_text()
            if state == "participated":
                # Strict success confirmation (GPT-6 闭环验收)：面板只
                # 显示“已参与”或只有两项证据之一不算成功；不点按、
                # 不记成功，先复核，复核满 3 次仍不全就按未知放弃。
                if self._panel_confirms_success(panel_text):
                    return "participated"
                unknown_rechecks += 1
                if unknown_rechecks >= COMMENT_TAP_RETRIES:
                    return self._abandon_unknown(
                        confirmed_failures,
                        "面板显示已参与，但未同时识别到“任务已完成 等待开奖”"
                        "和“请勿离开直播间”",
                    )
                time.sleep(2.0)
                continue
            if state == "unknown":
                # Panel unreadable before any tap: re-check, never tap.
                unknown_rechecks += 1
                if unknown_rechecks >= COMMENT_TAP_RETRIES:
                    return self._abandon_unknown(
                        confirmed_failures,
                        "复核 3 次仍无法读取面板（UI dump 为空 / OCR 失败 / 面板异常）",
                    )
                time.sleep(2.0)
                continue
            # state == "not_done": panel explicitly shows task incomplete.
            hit, _text = self._find_comment_button()
            if hit is None:
                # Task shown incomplete but no button found: re-check,
                # never tap blindly, never count a confirmed failure.
                unknown_rechecks += 1
                if unknown_rechecks >= COMMENT_TAP_RETRIES:
                    return self._abandon_unknown(
                        confirmed_failures,
                        "面板显示任务未完成，但复核 3 次均未见一键评论按钮",
                    )
                time.sleep(2.0)
                continue
            if not self.dry_run:
                try:
                    self.adb.tap(*hit)
                except Exception:
                    # P0 round-2 fix: the exception proves nothing
                    # about whether the tap landed. Do NOT loop back
                    # and tap again -- go to read-only observation.
                    return self._observe_after_uncertain_tap(
                        confirmed_failures
                    )
            time.sleep(2.0)
            # Fresh panel read after the tap: only an explicit
            # not_done read may count as one confirmed failure.
            # Success needs the strict double confirmation (see above).
            state, panel_text = self._read_panel_state_and_text()
            if state == "participated":
                if self._panel_confirms_success(panel_text):
                    return "participated"
                unknown_rechecks += 1
                if unknown_rechecks >= COMMENT_TAP_RETRIES:
                    return self._abandon_unknown(
                        confirmed_failures,
                        "点击后面板显示已参与，但未同时识别到“任务已完成 等待开奖”"
                        "和“请勿离开直播间”",
                    )
                time.sleep(2.0)
                continue
            if state == "unknown":
                # Panel unreadable after a tap: NOT a confirmed failure.
                # Do not count it; loop back to the top re-check and
                # do not tap again until the panel can be read.
                unknown_rechecks += 1
                if unknown_rechecks >= COMMENT_TAP_RETRIES:
                    return self._abandon_unknown(
                        confirmed_failures,
                        "点击后面板无法读取（UI dump 为空 / OCR 失败 / 面板异常），复核 3 次仍不明",
                    )
                time.sleep(2.0)
                continue
            confirmed_failures += 1
            self.last_comment_failures = confirmed_failures
            if confirmed_failures >= COMMENT_TAP_RETRIES:
                self.last_comment_abandon_reason = (
                    f"一键评论连续确认失败 {confirmed_failures} 次"
                )
                return "action_failed"
            # Loop: the top re-checks the panel before any next tap.

    # -- result confirmation -------------------------------------------------

    def check_result(self, room: str, opening_at: datetime) -> str:
        """Confirm a result after the opening.

        Evidence only: result popup screenshot (10-20 s after opening),
        or the 消息页 "超级福袋助手" notice. Anything else is
        "unconfirmed" -- never "not_won" without evidence.
        """
        wait = (opening_at - datetime.now()).total_seconds()
        if wait > 0:
            time.sleep(min(wait, 30.0))
        time.sleep(RESULT_POPUP_EARLIEST_SECONDS)
        _, text = self.shot_text()
        if WON_TEXT_RE.search(text) and "未中奖" not in text:
            return "won"
        if NOT_WON_TEXT_RE.search(text):
            return "not_won"
        if not self.dry_run:
            self.open_messages_and_check_assistant()
            _, text = self.shot_text()
            if WON_TEXT_RE.search(text) and "未中奖" not in text:
                return "won"
            if NOT_WON_TEXT_RE.search(text):
                return "not_won"
        return "unconfirmed"

    def open_messages_and_check_assistant(self) -> None:
        # Per user correction 2026-12-07 13:35: the full draw history is
        # in 首页左上角的消息通知, not the bottom 消息页 assistant thread.
        # Try the UI dump first; only screenshot when the dump is empty.
        self.adb.back()
        time.sleep(1.0)
        hit = self.adb.find_in_ui_dump("消息")
        if hit is None:
            png, _ = self.shot_text()
            hit = self.shot_find(png, "消息")
        if hit:
            self.adb.tap(*hit)
            time.sleep(2.0)
        hit = self.adb.find_in_ui_dump(ASSISTANT_NAME)
        if hit is None:
            png, _ = self.shot_text()
            hit = self.shot_find(png, ASSISTANT_NAME)
        if hit:
            self.adb.tap(*hit)
            time.sleep(2.0)

    # -- scanning -------------------------------------------------------------

    # -- per-segment skip list (user 2026-12-10 10:07) -------------------
    # A room whose bag is found to be neither iPhone nor MacBook is
    # skipped for the rest of the current golden segment (08:00-15:00
    # or 20:00-01:30); the list is cleared when a new segment starts.
    # The old session-only set never cleared, so it is now keyed by
    # segment. When the user says “红米也抽” (include_other_phones),
    # the skip is bypassed and skipped rooms are re-checked; non-phone
    # prizes still stay skipped.

    def _segment_key(self, now: datetime) -> str:
        hour = now.hour + now.minute / 60.0
        if 8.0 <= hour < 15.0:
            return f"day-{now.date().isoformat()}"
        if hour >= 20.0 or hour < 1.5:
            start = now.date() if hour >= 20.0 else now.date() - timedelta(days=1)
            return f"night-{start.isoformat()}"
        return f"off-{now.date().isoformat()}-{now.hour:02d}"

    def _refresh_segment_skip(self, now: Optional[datetime] = None) -> None:
        key = self._segment_key(now or datetime.now())
        if key != self.skip_segment_key:
            self.skip_segment_key = key
            self.session_skipped_rooms.clear()

    # -- ledger recording (never crashes the loop) ------------------------

    def _record_participation(
        self, item, entered_at: datetime, result: str,
        note: str | None = None, participated: str = "是",
    ) -> bool:
        """Append one ledger row for a round. Returns True on success.

        Duplicate handling is diagnostic only (GPT-6 第三轮，
        2026-12-10): the same (room, opening) must NOT be
        intercepted — a failed first attempt followed by a
        successful retry in the same round must still be recorded.
        When a duplicate is detected, only a diagnostic line is
        logged and the row is still written; reconcile duplicates
        by opening time when tallying. A ledger write failure is
        never swallowed silently: the row goes to a fallback file
        next to the ledger, the failure is recorded in
        self.ledger_errors (surfaced by run_round), and the caller
        must NOT report the round as confirmed. The method returns
        False instead of raising, so bookkeeping can never crash
        run_round() again.
        """
        key = (item.room, item.opening_at)
        if key in self.recorded_openings:
            self.log(
                f"重复记账诊断：{item.room} 开奖 {item.opening_at} 已记过一次，"
                "本次仍写入（人工对账时按开奖时间去重）"
            )
        try:
            self.append_participation(
                item, entered_at, result, note=note, participated=participated
            )
        except OSError as exc:
            self.log(f"记账失败 {item.room}：{exc}，该轮未记入台账")
            self.ledger_errors.append(
                f"{item.room} 开奖 {item.opening_at} 记账失败：{exc}"
            )
            try:
                row = participation_row(
                    entered_at=entered_at,
                    room=item.room,
                    prize=item.assessment.observation.prize_text or "见面板",
                    conditions=item.assessment.observation.conditions_text or "",
                    result=result,
                    note=note
                    if note is not None
                    else f"开奖 {item.opening_at.strftime('%H:%M:%S')}",
                    participated=participated,
                )
                fallback = self.ledger_path.with_name(
                    self.ledger_path.name + ".failed.log"
                )
                with open(fallback, "a", encoding="utf-8") as fh:
                    fh.write(row)
                self.log(f"记账失败的记录已写入备份文件 {fallback}")
            except OSError:
                self.log("备份文件也无法写入，记账记录丢失")
                self.ledger_errors.append(
                    f"{item.room} 开奖 {item.opening_at} 备份文件也无法写入"
                )
            return False
        self.recorded_openings.add(key)
        return True

    def process_room(self, room: str) -> Optional[Assessment]:
        """Enter a room ONCE, inspect its bag, and (only when due)
        participate in the same session before leaving.

        One entry and one exit per room per call: the old scan-then-
        re-enter structure entered every eligible room twice. Returns
        the assessment so the caller can schedule the next opening;
        None when the room could not be entered or no bag panel was
        found. A room whose panel already shows participated is never
        participated in or recorded a second time.
        """
        if not self.enter_room(room):
            return None
        entered_at = datetime.now()
        try:
            panel_text = self.open_bag_panel(room)
            if panel_text is None:
                self.log(f"{room}: 未找到福袋面板，跳过本房")
                return None
            obs = Observation(
                room=room, observed_at=datetime.now(), ocr_text=panel_text,
                # GPT-6 裁决 2026-12-10：D 阶段奖品名称记录未通过。
                # 面板 OCR 里有奖品名时必须写进 prize_text（台账行
                # 才有真实奖品名，不再写“见面板”）；原始 OCR 文本
                # 保留在 ocr_text 里。只取 OCR 原文里的行，判定
                # （combined_text）不增加新词，资格规则不变。
                prize_text=parse_prize_name(panel_text),
                participants=parse_participants(panel_text),
                countdown_seconds=parse_countdown(panel_text),
            )
            assessment = check_eligible(
                obs, include_other_phones=self.include_other_phones
            )
            if assessment.decision is not Decision.ELIGIBLE:
                return assessment
            gap = (assessment.opening_at - datetime.now()).total_seconds()
            if gap > GAP_SCAN_MIN_SECONDS:
                # Not due yet: leave the round for the schedule.
                return assessment
            # Due within 5 minutes: verify the opening with a second
            # countdown read before participating, unless the round is
            # so close that the verification delay would miss it.
            opening = assessment.opening_at
            verified = False
            if gap > VERIFY_DELAY_SECONDS + 60.0:
                opening, verified = self.verify_opening(
                    room, panel_text, obs.observed_at
                )
                if opening is None:
                    self.log(f"{room}：开奖时间二次核实失败，跳过本轮")
                    return assessment
            # Already participated (e.g. a re-scan after a round this
            # run just finished): never tap or record twice.
            if self._read_panel_state() == "participated":
                self.log(f"{room}：面板已显示已参与，不重复参加、不重复记账")
                return assessment
            item = ScheduleItem(
                room=room, opening_at=opening, return_at=datetime.now(),
                lead_seconds=0.0, idle_seconds=0.0, assessment=assessment,
            )
            outcome = self.participate(room)
            if outcome == "participated":
                note = None
                if not verified:
                    note = f"开奖约 {opening:%H:%M:%S}（未二次核实）"
                if self._record_participation(
                    item, entered_at, "已参与，待查", note=note
                ):
                    self.log(f"{room}：已确认参加，开奖 {opening}")
                else:
                    self.log(
                        f"{room}：已参与，但记账失败（台账未写入，"
                        "见备份文件与本轮记账错误汇总）"
                    )
            else:
                note = (f"开奖 {opening:%H:%M:%S}；确认失败 "
                        f"{self.last_comment_failures} 次；"
                        f"原因：{self.last_comment_abandon_reason or '未确认'}")
                if not self._record_participation(
                    item, entered_at, "未确认参加",
                    note=note, participated="否",
                ):
                    self.log(f"{room}：未确认参加，且记账失败（见上条日志）")
            return assessment
        finally:
            self.leave_room()

    def append_skip(self, room: str, reason: str) -> None:
        """Record an excluded / skipped room in the ledger (once per room
        per run) so the skip is durable, not just a console line."""
        if room in self.excluded_skip_logged:
            return
        self.excluded_skip_logged.add(room)
        row = participation_row(
            entered_at=datetime.now(),
            room=room,
            prize="—",
            conditions="",
            result="跳过（已排除）",
            note=reason,
            participated="否",
        )
        if self.dry_run:
            self.log(f"[dry-run] {row.strip()}")
            return
        with open(self.ledger_path, "a", encoding="utf-8") as fh:
            fh.write(row)

    def scan_follow_list(self, follow_rooms: Sequence[str]) -> list[Assessment]:
        """Quick-scan every live room on the follow page.

        Excluded rooms (森觅美学, user 2026-12-07 20:06) are skipped
        here, at the scan entry, before any ADB work for that room:
        the exclusion lives in code (is_excluded_room), not just in
        docs. Each skip is logged and written to the ledger once.
        """
        self._refresh_segment_skip()
        found: list[Assessment] = []
        for room in follow_rooms:
            if is_excluded_room(room):
                self.log(f"{room}：已排除（{EXCLUDED_ROOM_REASON}），跳过")
                self.append_skip(room, EXCLUDED_ROOM_REASON)
                continue
            if self.until and datetime.now() > self.until:
                break
            state = self.rooms.setdefault(room, RoomState(room))
            if not self.include_other_phones and room in self.session_skipped_rooms:
                continue
            if state.skip_until and datetime.now() < state.skip_until:
                continue
            try:
                result = self.process_room(room)
            except AdbError as exc:
                self.log(f"{room}: ADB 异常 {exc}，记录后继续")
                continue
            if result is None:
                continue
            if result.decision is Decision.SKIP:
                # Current-session exclusion: non-target prize rooms are not revisited.
                self.session_skipped_rooms.add(room)
                continue
            found.append(result)
            self.track_room(room, result)
        self.last_scan_at = datetime.now()
        self.last_scan_results = list(found)
        if not any(a.decision is Decision.ELIGIBLE for a in found):
            self.last_empty_scan_at = self.last_scan_at
        return found

    def track_room(self, room: str, assessment: Assessment) -> None:
        """Participant-drop streak / five-hour skip rule was abolished."""
        self.rooms.setdefault(room, RoomState(room))

    # -- main loop -------------------------------------------------------------

    def run_round(self, follow_rooms: Sequence[str]) -> Optional[datetime]:
        """One pass over the follow rooms, nearest-first by opening.

        Each room is entered at most once per pass: process_room()
        inspects the bag and, when a round is due within 5 minutes,
        participates in the same session before leaving. Returns the
        earliest known upcoming opening (or None) so the caller can
        handle the gap before the next round.
        """
        assessments = self.scan_follow_list(follow_rooms)
        schedule = build_schedule(
            [a for a in assessments if a.decision is Decision.ELIGIBLE],
            now=datetime.now(), lead_seconds=120.0,
        )
        if self.ledger_errors:
            errors, self.ledger_errors = self.ledger_errors, []
            self.log(
                "本轮记账错误（台账未写入，需人工补记）：" + "；".join(errors)
            )
        return schedule[0].opening_at if schedule else None

    def append_participation(
        self, item, entered_at: datetime, result: str, note: str | None = None,
        participated: str = "是",
    ) -> None:
        # Restored verbatim from the pre-V1 implementation (backup
        # douyin-fudai-2026-12-10-1215-pre-gpt-v1): V1 deleted this
        # method while run_round() still called it, so any real
        # participation crashed the main loop. Callers must use
        # _record_participation(), which catches a write failure and
        # never lets bookkeeping crash the loop or fake a success.
        row = participation_row(
            entered_at=entered_at,
            room=item.room,
            prize=item.assessment.observation.prize_text or "见面板",
            conditions=item.assessment.observation.conditions_text or "",
            result=result,
            note=note
            if note is not None
            else f"开奖 {item.opening_at.strftime('%H:%M:%S')}",
            participated=participated,
        )
        if self.dry_run:
            self.log(f"[dry-run] {row.strip()}")
            return
        with open(self.ledger_path, "a", encoding="utf-8") as fh:
            fh.write(row)

    def handle_gap(
        self, follow_rooms: Sequence[str], next_opening_at: Optional[datetime],
        now: Optional[datetime] = None,
        clock: Optional[Callable[[], datetime]] = None,
    ) -> str:
        """Scan only when no known round or next opening is more than 5 min away."""
        now_fn = clock or ((lambda: now) if now is not None else datetime.now)
        current = now_fn()
        if next_opening_at is not None and (next_opening_at - current).total_seconds() <= 300:
            return "go_direct"
        if self.last_scan_at and (current - self.last_scan_at).total_seconds() < 60:
            return "scan_found" if any(
                a.decision is Decision.ELIGIBLE for a in self.last_scan_results
            ) else "cooldown"
        if self.last_empty_scan_at and (current - self.last_empty_scan_at).total_seconds() < 600:
            return "cooldown"
        results = self.scan_follow_list(follow_rooms)
        if not any(a.decision is Decision.ELIGIBLE for a in results):
            self.last_empty_scan_at = now_fn()
            return "scan_empty"
        return "scan_found"

    def idle_browse(self, seconds: float, *, now_fn=None, sleep_fn=None) -> None:
        """Browse short videos between rounds. Read only: no likes,
        comments, or follows. Varied dwell / swipe rhythm.

        P0 final fix 2026-12-08: deadline-aware. The old loop slept a
        random 4-12 s after the last swipe, so the final wait could
        run past the deadline (2 minutes before the next opening).
        Now the remaining time is re-checked before EVERY swipe and
        EVERY wait: a wait never lasts longer than the time left, a
        swipe is only started when at least
        IDLE_SWIPE_MIN_REMAINING_SECONDS remain, and each swipe's
        ADB call is capped at min(IDLE_SWIPE_TIMEOUT_SECONDS,
        remaining). ``now_fn`` / ``sleep_fn`` are injectable for
        tests; production uses time.monotonic / time.sleep.
        P0 round-2 fix 2026-12-08: a swipe that raises (ADB error /
        timeout) or a failing time source stops this browsing round
        at once -- no further swipe, no further wait. A swipe
        exception never proves the swipe did not happen, and a
        timeout is not a licence to keep going past the deadline.
        """
        now = now_fn or time.monotonic
        sleep = sleep_fn or time.sleep
        try:
            end = now() + max(0.0, seconds)
        except Exception:
            return
        while True:
            try:
                remaining = end - now()
            except Exception:
                return
            if remaining < IDLE_SWIPE_MIN_REMAINING_SECONDS:
                return
            if not self.dry_run:
                try:
                    self.adb.swipe(
                        360, 1100, 360, 400, random.randint(250, 600),
                        timeout=min(IDLE_SWIPE_TIMEOUT_SECONDS, remaining),
                    )
                except Exception:
                    # Swipe failed / timed out: stop this round now.
                    return
            try:
                remaining = end - now()
            except Exception:
                return
            if remaining <= 0:
                return
            try:
                sleep(min(random.uniform(4.0, 12.0), remaining))
            except Exception:
                return


# ---------------------------------------------------------------------------
# Text helpers (pure; unit-tested in test_runner.py)
# ---------------------------------------------------------------------------


def parse_countdown(text: str) -> Optional[float]:
    from statistics_core import parse_countdown_seconds

    return parse_countdown_seconds(text)


def parse_countdown_with_source(
    text: str,
) -> tuple[Optional[float], Optional[str]]:
    """Parse a countdown and report the exact substring it came from.

    2026-12-10 阶段 B：解析值必须绑定到它出自的那段面板 OCR 文本，
    不得把旧帧读数当新帧读数用。见 statistics_core。
    """
    from statistics_core import parse_countdown_with_source as _pcs

    return _pcs(text)


def parse_participants(text: str) -> Optional[int]:
    match = PARTICIPANTS_RE.search(text or "")
    if not match:
        return None
    value = float(match.group(1))
    if "万" in text[max(0, match.start() - 2) : match.end()]:
        value *= 10000
    return int(value)


def gap_action(gap_seconds: float, has_target_room: bool = True) -> str:
    """What to do in the gap before the next opening (user 2026-12-08).

    - Gap <= 5 minutes: go straight to the next room.
    - Gap > 5 minutes: scan for new target rooms.
    Browsing is conditional, never the unconditional default.
    """
    if gap_seconds <= GAP_SCAN_MIN_SECONDS:
        return "go_direct"
    if has_target_room:
        return "scan"
    return "browse"


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="抖音福袋执行器（见模块 docstring）")
    parser.add_argument("--adb-path", default="adb")
    parser.add_argument("--serial", default=None)
    parser.add_argument("--ledger", default="ledger.md")
    parser.add_argument("--rooms", default="", help="逗号分隔的关注房间名；为空则只跑 --room")
    parser.add_argument("--room", default=None, help="只跑单个房间（调试用）")
    parser.add_argument("--include-other-phones", action="store_true",
                        help="显式允许参加 iPhone/MacBook 以外的手机（默认关闭）")
    parser.add_argument("--until", default=None, help="HH:MM，到点停")
    parser.add_argument("--dry-run", action="store_true", help="只打印计划，不点按")
    parser.add_argument("--once", action="store_true", help="只跑一轮就停")
    parser.add_argument(
        "--check-results", action="store_true",
        help="结果核查模式：不抽奖，按凌晨 3 点通知核查规则逐间核查结果。",
    )
    parser.add_argument(
        "--allow-run",
        action="store_true",
        help="显式确认可以启动执行流程。默认拒绝运行（设备未获本轮明确授权）。"
        "不加本参数时 main() 在任何 ADB 操作之前退出；也可改用环境变量 "
        "DOUYIN_FUDAI_ALLOW_RUN=1。",
    )
    parser.add_argument(
        "--device-profile",
        # 2026-12-10 GPT-6 裁决：默认改红米（主力机）；不加参数启动
        # 默认华为是静默点错的成因。华为备用机须显式指定 mate20pro。
        default="redmi-k100",
        # 新对话 GPT 验收补充：redmi_k100 是输入兼容形式，argparse
        # 也须接受它，否则归一化在命令行入口永远走不到。
        choices=sorted(DEVICE_PROFILES) + ["redmi_k100"],
        help="设备配置（见 DEVICE_PROFILES）。未校准的配置（如 ace6）"
        "拒绝运行，不得用比例换算的坐标点击。",
    )
    args = parser.parse_args(argv)

    until = None
    if args.until:
        hour, minute = (int(v) for v in args.until.split(":"))
        now = datetime.now()
        until = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
        if until <= now:
            until += timedelta(days=1)

    rooms = [r for r in (args.rooms.split(",") if args.rooms else []) if r]
    if args.room:
        rooms = [args.room]

    if not rooms:
        print("没有指定房间：用 --rooms a,b,c 或 --room 某主播", file=sys.stderr)
        return 2

    # Device stop protection (P0 fix 2026-12-08): default is refusal.
    # This check runs BEFORE any Adb object is created, so a refused
    # run performs no ADB operation at all (no devices query, no
    # stay-awake, no Douyin launch).
    allowed, reason = device_run_allowed(args)
    if not allowed:
        print(reason, file=sys.stderr)
        print("已拒绝启动：未做任何 ADB 操作。", file=sys.stderr)
        return 2

    # Uncalibrated device profile (Ace 6, 2026-12-08): refuse before
    # any Adb object is created, like the allow-run gate above.
    try:
        device_profile = resolve_device_profile(args.device_profile)
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        print("已拒绝启动：未做任何 ADB 操作。", file=sys.stderr)
        return 2
    # GPT-6 裁决 2026-12-12（启动前配置完整性检查）：在启动抖音、
    # 执行任何 ADB 手机操作之前，先验必需字段齐全、类型/格式正确。
    # 缺键不得回退到其他设备配置、不得静默默认值。预检通过只代表
    # 结构/格式合格，不代表坐标已经实机验证。
    profile_errors = validate_device_profile(
        device_profile, normalize_device_profile_name(args.device_profile)
    )
    if profile_errors:
        for profile_error in profile_errors:
            print(profile_error, file=sys.stderr)
        print("配置预检未通过，已拒绝启动：未做任何 ADB 操作。", file=sys.stderr)
        return 2
    # 2026-12-10 GPT-6 裁决：启动时打印解析后的 profile（必须是
    # 最终实际用的那一份），防默认/参数不一致导致静默点错。
    print(
        f"设备配置：{normalize_device_profile_name(args.device_profile)} "
        f"screen={device_profile['screen']} "
        f"density={device_profile['density']} "
        f"bag={device_profile['bag_icon_candidates']} "
        f"cart={device_profile['cart_tap']}"
    )

    adb = Adb(adb_path=args.adb_path, serial=args.serial)
    print("ADB 设备：")
    devices_text = adb.devices()
    print(devices_text)
    # GPT-6 裁决 2026-12-11（修复 ADB 门禁）：启动抖音之前必须先
    # 门禁——逐行解析、精确匹配目标 serial、状态严格等于 device
    # 才放行；不存在、offline、unauthorized、输出为空一律 fail closed。
    # 多设备环境不得省略 serial（否则无法确定目标设备）。
    if args.serial:
        state = device_state(devices_text, args.serial)
        print(f"目标设备 {args.serial}：{state or '不存在'}")
        if state != "device":
            print(
                f"目标设备 {args.serial} 不在线（{state or '不存在'}），"
                "停止，不启动抖音、不执行任何手机操作"
            )
            return 1
    else:
        # 未指定 serial：只有恰好一台设备时才安全（目标唯一）；
        # 多设备或零设备时无法确定目标，必须指定 --serial。
        serials = device_serials(devices_text)
        if len(serials) != 1:
            print(
                f"未指定 --serial 且检测到 {len(serials)} 台设备"
                f"（{serials}），无法确定目标设备，停止"
            )
            return 1
        print(f"未指定 --serial，唯一设备 {serials[0]}，继续")
    try:
        ocr: OcrBackend = RapidOcr()
        print("OCR：RapidOCR（本地，不花额度）")
    except RuntimeError:
        ocr = TesseractOcr()
        print("OCR：Tesseract（本地，不花额度；RapidOCR 不可用时回退）")
    runner = Runner(
        adb=adb,
        ocr=ocr,
        ledger_path=Path(args.ledger),
        dry_run=args.dry_run,
        until=until,
        include_other_phones=args.include_other_phones,
        device_profile=device_profile,
    )
    adb.launch_douyin()
    if args.check_results:
        # 结果核查模式：不抽奖、不进房参加。开奖时间已过，
        # check_result() 内的等待为 0，直接读结果并走消息通知核查。
        for room in rooms:
            result = runner.check_result(room, datetime.now())
            runner.log(f"{room}：结果核查 {result}")
        return 0
    while True:
        next_opening = runner.run_round(rooms)
        if args.once or (until and datetime.now() > until):
            break
        # Gap handling (user 2026-12-08): scan while a live target room
        # exists; browse videos only when no target room is live, and
        # only until 2 minutes before the next opening. The old
        # unconditional idle_browse(60.0) after every round is gone.
        runner.handle_gap(rooms, next_opening)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
