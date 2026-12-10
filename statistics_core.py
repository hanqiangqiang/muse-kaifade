"""Statistics and scheduling core for Douyin lucky-bag observations.

This module deliberately does not control a phone or Douyin. It consumes OCR
text / structured observations once the Android device is connected, applies
the user's confirmed rules, and produces a ranked schedule.

Confirmed rules encoded here:
- any phone prize is eligible (user 2026-12-08 17:18, replacing the
  iPhone-only rule of 2026-12-07 20:03 and the Xiaomi/Redmi 2-hour
  temporary authorization of 2026-12-08, which is abolished);
  a prize counts as a phone when a phone brand/model marker is
  present (iPhone, Xiaomi/Redmi, Huawei/Honor, OPPO, vivo, OnePlus,
  Samsung and others, or the word 手机) and no non-phone category
  marker is present (平板, 相机, 家电 and others);
- skip bags requiring watch time;
- do not execute paid or fan-group conditions while those rules are unconfirmed;
- rank by opening time, then participant count when known;
- retain historical opening cadence and estimate the next round;
- calibrate return lead time from measured end-to-end latency.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from enum import Enum
import math
import re
from statistics import median
from typing import Iterable, Sequence


class Decision(str, Enum):
    ELIGIBLE = "eligible"
    SKIP = "skip"
    NEEDS_CONFIRMATION = "needs_confirmation"
    INCOMPLETE = "incomplete"


@dataclass(frozen=True)
class Observation:
    room: str
    observed_at: datetime
    ocr_text: str = ""
    prize_text: str | None = None
    countdown_seconds: float | None = None
    participants: int | None = None
    conditions_text: str | None = None

    @property
    def combined_text(self) -> str:
        return "\n".join(
            part for part in (self.prize_text, self.conditions_text, self.ocr_text) if part
        )

    @property
    def resolved_countdown_seconds(self) -> float | None:
        if self.countdown_seconds is not None:
            return self.countdown_seconds
        return parse_countdown_seconds(self.combined_text)

    @property
    def opening_at(self) -> datetime | None:
        countdown = self.resolved_countdown_seconds
        if countdown is None:
            return None
        return self.observed_at + timedelta(seconds=countdown)


@dataclass(frozen=True)
class Assessment:
    observation: Observation
    decision: Decision
    reasons: tuple[str, ...] = ()
    flags: frozenset[str] = field(default_factory=frozenset)

    @property
    def opening_at(self) -> datetime | None:
        return self.observation.opening_at


@dataclass(frozen=True)
class CadenceEstimate:
    room: str
    sample_intervals: int
    median_interval_seconds: float | None
    predicted_next_opening: datetime | None
    confidence: str


@dataclass(frozen=True)
class ScheduleItem:
    room: str
    opening_at: datetime
    return_at: datetime
    lead_seconds: float
    idle_seconds: float
    assessment: Assessment


_IPHONE_RE = re.compile(
    r"(?:i\s*phone|iph0ne|iphone|苹果\s*(?:手机|iphone))",
    re.IGNORECASE,
)
_XIAOMI_RE = re.compile(r"(?:小米|xiaomi|红米|redmi)", re.IGNORECASE)
_PHONE_BRAND_RE = re.compile(
    r"(?:i\s*phone|iph0ne|iphone|苹果\s*(?:手机|iphone)"
    r"|小米|xiaomi|红米|redmi"
    r"|华为|huawei|荣耀|honor"
    r"|oppo|vivo|一加|oneplus|三星|samsung"
    r"|真我|realme|魅族|meizu|努比亚|nubia|中兴|zte"
    r"|摩托罗拉|motorola|索尼|sony|xperia|谷歌|pixel"
    r"|手机)",
    re.IGNORECASE,
)
_NON_PHONE_RE = re.compile(
    r"(?:平板|ipad|\bpad\b|相机|ccd|拍立得|家电|电视|耳机|手表|手环"
    r"|音箱|电脑|笔记本|键盘|鼠标|手机壳|钢化膜|手机膜|充电宝|路由器)",
    re.IGNORECASE,
)


def is_phone_prize(text: str) -> bool:
    """True when the prize text names a phone, not another category.

    A non-phone category marker wins over a phone brand: "REDMI Pad"
    and "荣耀X10 平板" are tablets even though the brands also make
    phones. A prize with no phone marker at all (e.g. "全新数码11代11",
    "米家家电组合装") is not a phone either.
    """
    if not text:
        return False
    if _NON_PHONE_RE.search(text):
        return False
    return bool(_PHONE_BRAND_RE.search(text))
_WATCH_RE = re.compile(
    r"(?:观看|看播|停留|在线).{0,12}?(?:\d+\s*(?:秒|分钟|分)|时长|满)"
    r"|(?:累计|连续)观看|观看时长|看满\s*\d+",
    re.IGNORECASE,
)
_PAID_RE = re.compile(
    r"付费|充值|钻石|送礼|赠送礼物|购买后|下单后|消费满|抖币",
    re.IGNORECASE,
)
_FAN_GROUP_RE = re.compile(r"粉丝团|粉丝灯牌|加入粉丝|灯牌等级", re.IGNORECASE)
_COMMENT_RE = re.compile(r"评论|留言|发送指定|口令", re.IGNORECASE)
_FOLLOW_RE = re.compile(r"关注主播|加关注|先关注|关注后", re.IGNORECASE)


def _normalize_text(text: str) -> str:
    return (
        text.replace("：", ":")
        .replace("，", ",")
        .replace(" ", "")
        .replace("\u3000", "")
    )


def parse_countdown_seconds(text: str) -> float | None:
    """Parse common countdown forms found in OCR text.

    Supported examples: ``02:35``, ``1:02:03``, ``2分35秒后开奖``,
    ``还剩3分钟``, and ``45秒后开奖``. Ambiguous bare numbers are ignored.
    """

    if not text:
        return None
    normalized = _normalize_text(text)

    # Prefer an explicit Chinese duration near opening/countdown wording.
    # Skip durations that describe a watch-time condition rather than the
    # countdown itself (for example, "观看5分钟后可参与 03:00").
    for chinese in re.finditer(
        r"(?:还剩|剩余|倒计时|距开奖|开奖倒计时)?"
        r"(?:(\d+(?:\.\d+)?)小时)?"
        r"(?:(\d+(?:\.\d+)?)分(?:钟)?)?"
        r"(?:(\d+(?:\.\d+)?)秒)?"
        r"(?:后)?(?:开奖|开启|结束)?",
        normalized,
    ):
        if not any(chinese.groups()) or not any(
            unit in chinese.group(0) for unit in ("小时", "分", "秒")
        ):
            continue
        prefix = normalized[max(0, chinese.start() - 8) : chinese.start()]
        if any(word in prefix for word in ("观看", "看播", "看满", "停留", "在线")):
            continue
        hours, minutes, seconds = (float(v or 0) for v in chinese.groups())
        return hours * 3600 + minutes * 60 + seconds

    clock = re.search(r"(?<!\d)(?:(\d{1,2}):)?(\d{1,3}):(\d{2})(?!\d)", normalized)
    if clock:
        hours = int(clock.group(1) or 0)
        minutes = int(clock.group(2))
        seconds = int(clock.group(3))
        if seconds < 60 and (clock.group(1) is None or minutes < 60):
            return float(hours * 3600 + minutes * 60 + seconds)

    return None


def detect_flags(text: str) -> frozenset[str]:
    flags: set[str] = set()
    if _IPHONE_RE.search(text):
        flags.add("iphone")
    if _XIAOMI_RE.search(text):
        flags.add("xiaomi")
    if is_phone_prize(text):
        flags.add("phone")
    if _WATCH_RE.search(text):
        flags.add("watch_time")
    if _PAID_RE.search(text):
        flags.add("paid")
    if _FAN_GROUP_RE.search(text):
        flags.add("fan_group")
    if _COMMENT_RE.search(text):
        flags.add("comment")
    if _FOLLOW_RE.search(text):
        flags.add("follow")
    return frozenset(flags)


def assess(
    observation: Observation,
) -> Assessment:
    """Apply confirmed rules without guessing unconfirmed permissions.

    Any phone prize is eligible (user 2026-12-08 17:18). Non-phone
    prizes are SKIP.
    """

    flags = detect_flags(observation.combined_text)
    reasons: list[str] = []

    if "phone" not in flags:
        reasons.append("奖品不是手机（一等奖）")
        return Assessment(observation, Decision.SKIP, tuple(reasons), flags)

    if "watch_time" in flags:
        reasons.append("有观看时长要求")
        return Assessment(observation, Decision.SKIP, tuple(reasons), flags)

    unconfirmed = flags.intersection({"paid", "fan_group", "comment", "follow"})
    if unconfirmed:
        labels = {
            "paid": "付费",
            "fan_group": "粉丝团",
            "comment": "评论",
            "follow": "关注",
        }
        reasons.append(
            "含尚未确认可执行的条件：" + "、".join(labels[f] for f in sorted(unconfirmed))
        )
        return Assessment(
            observation, Decision.NEEDS_CONFIRMATION, tuple(reasons), flags
        )

    if observation.opening_at is None:
        reasons.append("倒计时未读到")
        return Assessment(observation, Decision.INCOMPLETE, tuple(reasons), flags)

    return Assessment(
        observation, Decision.ELIGIBLE, ("手机（一等奖），且无已确认的排除条件",), flags
    )


def rank_assessments(assessments: Iterable[Assessment]) -> list[Assessment]:
    """Rank eligible bags by opening time, then fewer participants."""

    eligible = [a for a in assessments if a.decision is Decision.ELIGIBLE]
    return sorted(
        eligible,
        key=lambda a: (
            a.opening_at or datetime.max,
            a.observation.participants
            if a.observation.participants is not None
            else math.inf,
            a.observation.room,
        ),
    )


def estimate_cadence(room: str, opening_times: Sequence[datetime]) -> CadenceEstimate:
    """Estimate next opening from the median historical interval."""

    ordered = sorted(set(opening_times))
    if len(ordered) < 2:
        return CadenceEstimate(room, 0, None, None, "insufficient")

    intervals = [
        (later - earlier).total_seconds()
        for earlier, later in zip(ordered, ordered[1:])
        if later > earlier
    ]
    if not intervals:
        return CadenceEstimate(room, 0, None, None, "insufficient")

    median_interval = float(median(intervals))
    predicted = ordered[-1] + timedelta(seconds=median_interval)

    if len(intervals) >= 4:
        spread = max(intervals) - min(intervals)
        confidence = "high" if spread <= max(60, median_interval * 0.25) else "medium"
    elif len(intervals) >= 2:
        confidence = "medium"
    else:
        confidence = "low"

    return CadenceEstimate(
        room=room,
        sample_intervals=len(intervals),
        median_interval_seconds=median_interval,
        predicted_next_opening=predicted,
        confidence=confidence,
    )


def calibrated_lead_seconds(
    measured_total_latencies: Sequence[float],
    *,
    default_seconds: float = 7.5,
    safety_seconds: float = 2.0,
    minimum_seconds: float = 5.0,
    maximum_seconds: float = 20.0,
) -> float:
    """Return a lead time based on the 90th percentile measured latency.

    Before measurements exist, this returns 7.5 seconds, the midpoint of the
    user's initial 5-10 second estimate.
    """

    values = sorted(v for v in measured_total_latencies if v >= 0)
    if not values:
        return default_seconds

    # Nearest-rank p90; stable for the small samples expected during setup.
    index = max(0, math.ceil(0.90 * len(values)) - 1)
    lead = values[index] + safety_seconds
    return min(maximum_seconds, max(minimum_seconds, lead))


def build_schedule(
    assessments: Iterable[Assessment],
    *,
    now: datetime,
    lead_seconds: float,
) -> list[ScheduleItem]:
    """Build return times for ranked eligible observations."""

    schedule: list[ScheduleItem] = []
    for assessment in rank_assessments(assessments):
        opening_at = assessment.opening_at
        if opening_at is None or opening_at <= now:
            continue
        return_at = opening_at - timedelta(seconds=lead_seconds)
        idle_seconds = max(0.0, (return_at - now).total_seconds())
        schedule.append(
            ScheduleItem(
                room=assessment.observation.room,
                opening_at=opening_at,
                return_at=max(now, return_at),
                lead_seconds=lead_seconds,
                idle_seconds=idle_seconds,
                assessment=assessment,
            )
        )
    return schedule
