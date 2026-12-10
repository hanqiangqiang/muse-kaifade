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
    build_schedule,
    detect_flags,
    is_phone_prize,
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
ENTRY_RETRIES = 3                 # taps on the bag icon before trying cart
REENTER_ONCE = True               # exit and re-enter once if entry fails
GAP_SCAN_MIN_SECONDS = 120.0      # >= 2 min gap -> quick-scan other rooms
GAP_SCAN_TARGET_SECONDS = 180.0   # 2-3 min gap is the useful scan window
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


def resolve_device_profile(name: str) -> dict:
    """Return the device profile, refusing uncalibrated tap coordinates.

    Raises ValueError for an unknown profile, or for a profile whose
    tap coordinates are still None: running the runner with guessed
    or ratio-converted coordinates would tap the wrong place.
    """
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

    def screencap_png(self) -> bytes:
        """One screenshot round trip.

        Ace 6 over the Tailscale-proxy relay, measured 2026-12-08
        (720x1560 override, live room, exec-out): 37.4 / 19.3 /
        33.5 / 20.2 s, one run past 60 s. The phone generates the
        PNG in ~1 s; the rest is transfer through the relay
        (~20-45 KB/s). The old 30 s timeout failed 2 of 5 runs, so
        the bound is 90 s. See docs/reviews/
        2026-12-08-ace6-screenshot-uiautomator-adaptation/.
        """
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
        import io
        import tempfile

        from PIL import Image

        with tempfile.NamedTemporaryFile(suffix=".png", delete=True) as fh:
            fh.write(png)
            fh.flush()
            result, _ = self._eng(fh.name)
        if not result:
            return None
        img_w, img_h = Image.open(io.BytesIO(png)).size
        for box, text, conf in result:
            if needle in text and conf >= 0.5:
                xs = [p[0] for p in box]
                ys = [p[1] for p in box]
                cx = sum(xs) / len(xs) * SCREEN_W / img_w
                cy = sum(ys) / len(ys) * SCREEN_H / img_h
                return int(cx), int(cy)
        return None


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
        proc = self._run(png, ["tsv"])
        scale_x, scale_y = 1.0, 1.0
        try:
            import io

            from PIL import Image

            img_w, img_h = Image.open(io.BytesIO(png)).size
            scale_x, scale_y = SCREEN_W / img_w, SCREEN_H / img_h
        except Exception:
            pass
        for line in proc.stdout.decode(errors="replace").splitlines()[1:]:
            parts = line.split("\t")
            if len(parts) < 12 or not parts[11].strip():
                continue
            if needle in parts[11]:
                x, y, w, h = (int(parts[i]) for i in (6, 7, 8, 9))
                return (
                    int((x + w // 2) * scale_x),
                    int((y + h // 2) * scale_y),
                )
        return None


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
# Eligibility (current rules, 2026-12-08 17:18): any phone prize.
# statistics_core.assess() is the conservative primitive; keep the two
# in sync.
# ---------------------------------------------------------------------------


def is_eligible_prize(text: str) -> bool:
    return is_phone_prize(text or "")


def check_eligible(observation: Observation) -> Assessment:
    """Apply the current rules to one observation.

    Returns SKIP for a non-target prize or a watch-time requirement,
    NEEDS_CONFIRMATION for a paid condition. Fan-group join and the
    one-tap specified comment are executable under the current
    authorizations (free fan-group join authorized 2026-12-06; the
    panel's own one-tap comment button is the approved method), so
    unlike statistics_core.assess() -- the conservative primitive --
    they do not block eligibility here once paid conditions are out.
    Any phone prize is eligible (user 2026-12-08 17:18); tablets,
    cameras and other non-phones are SKIP.
    """
    flags = detect_flags(observation.combined_text)
    if not is_eligible_prize(observation.combined_text):
        return Assessment(
            observation, Decision.SKIP, ("奖品不是手机",), flags
        )
    if "watch_time" in flags:
        return Assessment(observation, Decision.SKIP, ("有观看时长要求",), flags)
    if "paid" in flags:
        return Assessment(
            observation,
            Decision.NEEDS_CONFIRMATION,
            ("含付费 / 送礼 / 充抖币条件，须先问用户",),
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

    # -- room entry --------------------------------------------------------

    def open_bag_panel(self, room: str) -> Optional[str]:
        """Enter a room and open its lucky-bag panel. Returns OCR text."""
        self.close_popups()
        for attempt in range(ENTRY_RETRIES):
            png, _ = self.shot_text()
            for x, y in BAG_ICON_CANDIDATES:
                if not self.dry_run:
                    self.adb.tap(x, y)
                time.sleep(ENTRY_TO_PANEL_SECONDS / ENTRY_RETRIES)
                png, text = self.shot_text()
                if "福袋" in text and ("倒计时" in text or "开奖" in text):
                    return text
            time.sleep(2.0)
        # Fallback: the cart list can contain a lucky-bag entry.
        if not self.dry_run:
            self.adb.tap(650, 1450)  # cart icon, bottom bar
            time.sleep(3.0)
        png, text = self.shot_text()
        hit = self.shot_find(png, "福袋")
        if hit and not self.dry_run:
            self.adb.tap(*hit)
            time.sleep(4.0)
            _, text = self.shot_text()
            if "开奖" in text:
                return text
        return None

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
        first = parse_countdown(first_text)
        if first is None:
            return None, False
        time.sleep(VERIFY_DELAY_SECONDS)
        _, second_text = self.shot_text()
        second = parse_countdown(second_text)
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
        """Classify the current panel, with button evidence kept apart.

        Plain panel text is classified first: participated markers,
        "任务未完成" and an unfinished progress fraction are
        explicit on their own. Only when that says unknown do we
        consult proven button evidence -- a button-like word in
        plain text must never turn an unknown panel into not_done.
        """
        panel_text = self._panel_state_text()
        state = self._classify_panel_state(panel_text)
        if state == "unknown":
            state = self._classify_panel_state(
                panel_text, button_texts=self._panel_button_texts()
            )
        return state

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
            state = self._read_panel_state()
            if state == "participated":
                return "participated"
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
            state = self._read_panel_state()
            if state == "participated":
                return "participated"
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

    def scan_room(self, room: str) -> Optional[Assessment]:
        """Enter one room, read its bag, assess it. Returns None if no bag."""
        panel_text = self.open_bag_panel(room)
        if panel_text is None:
            if not self.dry_run:
                self.reenter_once()
                panel_text = self.open_bag_panel(room)
            if panel_text is None:
                self.log(f"{room}: 入口打不开，已记录并跳过")
                return None
        now = datetime.now()
        obs = Observation(
            room=room,
            observed_at=now,
            ocr_text=panel_text,
            participants=parse_participants(panel_text),
            countdown_seconds=parse_countdown(panel_text),
        )
        return check_eligible(obs)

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
        found: list[Assessment] = []
        for room in follow_rooms:
            if is_excluded_room(room):
                self.log(f"{room}：已排除（{EXCLUDED_ROOM_REASON}），跳过")
                self.append_skip(room, EXCLUDED_ROOM_REASON)
                continue
            if self.until and datetime.now() > self.until:
                break
            state = self.rooms.setdefault(room, RoomState(room))
            if state.skip_until and datetime.now() < state.skip_until:
                continue
            try:
                result = self.scan_room(room)
            except AdbError as exc:
                self.log(f"{room}: ADB 异常 {exc}，记录后继续")
                continue
            if result is None:
                continue
            found.append(result)
            self.track_room(room, result)
        return found

    def track_room(self, room: str, assessment: Assessment) -> None:
        """Declining-room rule: 3 consecutive participant drops on a
        non-target room -> skip it for 5 hours. Target rooms are exempt."""
        state = self.rooms.setdefault(room, RoomState(room))
        obs = assessment.observation
        if obs.participants is None:
            return
        if state.last_participants is not None:
            if obs.participants < state.last_participants:
                state.drop_streak += 1
            else:
                state.drop_streak = 0
        state.last_participants = obs.participants
        if (
            assessment.decision is Decision.SKIP
            and state.drop_streak >= MAX_PARTICIPANTS_DROP_STREAK
        ):
            state.skip_until = datetime.now() + timedelta(hours=DECLINED_ROOM_SKIP_HOURS)
            self.log(f"{room}: 参与人数连续 3 次下降，5 小时内跳过")

    # -- main loop -------------------------------------------------------------

    def run_round(self, follow_rooms: Sequence[str]) -> Optional[datetime]:
        """One full pass: scan, rank nearest-first, participate, move on.

        Returns the earliest upcoming opening time found (or None),
        so the caller can handle the gap before the next round.
        """
  # calibrated_lead_seconds(self.latencies) once measured
        schedule = build_schedule(assessments, now=datetime.now(), lead_seconds=lead)
        next_opening: Optional[datetime] = None
        if schedule:
            next_opening = schedule[0].opening_at
        for item in schedule:
            if self.until and datetime.now() > self.until:
                return next_opening
            gap = (item.opening_at - datetime.now()).total_seconds()
            if gap >= GAP_SCAN_MIN_SECONDS:
                # Useful gap: quick-scan other live rooms first.
                self.log(f"空档 {gap:.0f}s：快扫其他在播房间")
                self.scan_follow_list(
                    [r for r in follow_rooms if r != item.room]
                )

            entered_at = datetime.now()
            if outcome == "participated":
                self.append_participation(item, entered_at, "未确认")
                self.log(f"{item.room}: 参加成功，开奖 {item.opening_at}")
            else:
                # 08:33 / 2026-12-08: record the failure in the ledger
                # with the confirmed-failure count and the abandon
                # reason, then move on to the next room (no re-entry,
                # no waiting, no manual typing).
                note = (
                    f"开奖 {item.opening_at.strftime('%H:%M:%S')}；"
                    f"一键评论确认失败 {self.last_comment_failures} 次；"
                    f"放弃原因：{self.last_comment_abandon_reason or '未记录'}"
                )
                self.append_participation(
                    item,
                    entered_at,
                    "未参与（一键评论失灵）",
                    note=note,
                    participated="否",
                )
                self.log(
                    f"{item.room}: 一键评论失灵（确认失败 "
                    f"{self.last_comment_failures} 次），未手动输入，"
                    f"已记台账，去下一间"
                )
            # 09:04 rule: do not stay in the room waiting. Results are
            # checked afterwards via check_result().
        return next_opening

    def append_participation(
        self, item, entered_at: datetime, result: str, note: str | None = None,
        participated: str = "是",
    ) -> None:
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
        """Handle the gap before the next opening (user 2026-12-08).

        Continuous scanning, not a single pass (P0 fix 2026-12-08):
        - Gap under 2 minutes: go straight to the next room.
        - Gap >= 2 minutes and a live target (phone) room exists:
          keep scanning rooms in a loop, re-checking the remaining
          time after every pass, until 2 minutes before the opening;
          then stop scanning so the main loop can enter the target
          room. The loop always terminates: the remaining time is
          recomputed after each pass (real clock by default; an
          injectable ``clock`` callable in tests) and the pass count
          is capped (MAX_GAP_SCAN_PASSES) as a backstop.
        - Gap >= 2 minutes and NO live target room: browsing short
          videos is allowed, but only for the remaining time measured
          AFTER the scan pass minus 2 minutes (remaining - 120 s);
          if that is <= 0, do not browse at all.
        Returns the action taken: "go_direct" / "scan" / "browse".
        Wired into main(); the old unconditional idle_browse(60) is gone.
        """
        if clock is not None:
            now_fn = clock
        elif now is not None:
            now_fn = lambda: now  # noqa: E731 -- frozen clock (tests)
        else:
            now_fn = datetime.now
        if next_opening_at is None:
            return "go_direct"
        if (next_opening_at - now_fn()).total_seconds() < GAP_SCAN_MIN_SECONDS:
            return "go_direct"
        for _ in range(MAX_GAP_SCAN_PASSES):
            assessments = self.scan_follow_list(follow_rooms)
            remaining = (next_opening_at - now_fn()).total_seconds()
            if remaining <= GAP_SCAN_MIN_SECONDS:
                # 2 minutes (or less) left: stop scanning, enter the room.
                return "scan"
            has_target = any(
                a.decision is Decision.ELIGIBLE for a in assessments
            )
            if not has_target:
                # No live target room: browse only for the remaining
                # time measured AFTER this scan pass, minus 2 minutes.
                browse_seconds = remaining - GAP_SCAN_MIN_SECONDS
                if browse_seconds > 0:
                    self.idle_browse(browse_seconds)
                return "browse"
            # Live target room: keep scanning until 2 min before opening.
        return "scan"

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

    - Gap under 2 minutes: go straight to the next room.
    - Gap >= 2 minutes and a live target (phone) room exists: keep
      scanning rooms, until 2 minutes before the opening.
    - Gap >= 2 minutes and NO live target room: browsing short videos
      is allowed until 2 minutes before the opening.
    Browsing is conditional, never the unconditional default.
    """
    if gap_seconds < GAP_SCAN_MIN_SECONDS:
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
    parser.add_argument("--until", default=None, help="HH:MM，到点停")
    parser.add_argument("--dry-run", action="store_true", help="只打印计划，不点按")
    parser.add_argument("--once", action="store_true", help="只跑一轮就停")
    parser.add_argument(
        "--allow-run",
        action="store_true",
        help="显式确认可以启动执行流程。默认拒绝运行（设备未获本轮明确授权）。"
        "不加本参数时 main() 在任何 ADB 操作之前退出；也可改用环境变量 "
        "DOUYIN_FUDAI_ALLOW_RUN=1。",
    )
    parser.add_argument(
        "--device-profile",
        default="mate20pro",
        choices=sorted(DEVICE_PROFILES),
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
        resolve_device_profile(args.device_profile)
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        print("已拒绝启动：未做任何 ADB 操作。", file=sys.stderr)
        return 2

    adb = Adb(adb_path=args.adb_path, serial=args.serial)
    print("ADB 设备：")
    print(adb.devices())
    adb.stay_awake()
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
    )
    adb.launch_douyin()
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
