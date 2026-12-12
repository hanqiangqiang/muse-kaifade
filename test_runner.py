"""Tests for douyin_fudai_runner.py.

The live loop (ADB + OCR + Douyin) cannot run in CI, so tests use a
fake ADB backend and a scripted OCR backend. They cover the rules that
must never regress: eligibility, no manual typing, gap handling,
countdown parsing, and ledger row format.
"""

import os
import subprocess
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock

from douyin_fudai_runner import (
    DEVICE_PROFILES,
    Adb,
    Runner,
    check_eligible,
    device_serials,
    device_state,
    find_badge_side,
    gap_action,
    is_device_online,
    is_eligible_prize,
    parse_participants,
    participation_row,
    resolve_device_profile,
    validate_device_profile,
)
from statistics_core import Decision, Observation, ScheduleItem

NOW = datetime(2026, 12, 7, 10, 0, 0)


class FakeAdb(Adb):
    def __init__(self):
        super().__init__(adb_path="fake-adb")
        self.taps: list[tuple[int, int]] = []
        self.keys: list[int] = []
        self.shell_calls: list[str] = []
        self.swipes: list[tuple[int, int, int, int, int, float]] = []
        # P0 round-2 fix: a swipe takes real time on a phone. Tests
        # model that cost with swipe_seconds + advance_time (a
        # callable advancing the simulated clock); default 0 keeps
        # the older deadline tests' behaviour.
        self.swipe_seconds: float = 0.0
        self.advance_time = None

    def screencap_png(self) -> bytes:
        return b"\x89PNG\r\n\x1a\nfake"

    def tap(self, x: int, y: int) -> None:
        self.taps.append((x, y))

    def swipe(self, x1: int, y1: int, x2: int, y2: int, ms: int = 300,
              timeout: float = 10.0) -> None:
        self.swipes.append((x1, y1, x2, y2, ms, timeout))
        if self.advance_time is not None:
            self.advance_time(self.swipe_seconds)
        super().swipe(x1, y1, x2, y2, ms, timeout)

    def keyevent(self, code: int) -> None:
        self.keys.append(code)

    def shell(self, *args: str, timeout: float = 60.0) -> str:
        self.shell_calls.append(" ".join(args))
        return ""

    def devices(self) -> str:
        return "fake-device\tdevice\n"


class FakeOcr:
    """Scripted OCR: texts cycle per screenshot, find() answers by needle.

    ``boxes`` (needle -> list of (text, x, y, conf)) feeds find_all(),
    used by the entry code to tell a host name row from a promo
    banner on the live list. The room-identity gate reads the top
    band via text(), so find_all is list-only and needs no
    per-call sequencing.
    """

    def __init__(self, texts, finds=None, boxes=None):
        self.texts = list(texts)
        self.finds = finds or {}
        self.boxes = boxes or {}
        self.calls = 0
        self.find_all_calls = 0

    def text(self, png: bytes) -> str:
        self.calls += 1
        if self.calls <= len(self.texts):
            return self.texts[self.calls - 1]
        return self.texts[-1]

    def find(self, png: bytes, needle: str):
        return self.finds.get(needle)

    def find_all(self, png: bytes, needle: str):
        self.find_all_calls += 1
        seq = self.boxes.get(needle)
        if seq is None:
            hit = self.finds.get(needle)
            return [(needle, hit[0], hit[1], 0.99)] if hit else []
        return list(seq)


def make_runner(ocr, ledger="/tmp/test-ledger.md"):
    return Runner(adb=FakeAdb(), ocr=ocr, ledger_path=Path(ledger), log=lambda *_: None)


def _dump_xml(nodes: str) -> str:
    """Wrap ``<node .../>`` fragments in a minimal uiautomator dump."""
    return f'<?xml version="1.0" encoding="UTF-8"?><hierarchy>{nodes}</hierarchy>'


def _dump_node(text, clickable, bounds, cls="android.widget.TextView"):
    return (
        f'<node index="0" text="{text}" resource-id="" class="{cls}" '
        'package="com.ss.android.ugc.aweme" content-desc="" '
        'checkable="false" checked="false" '
        f'clickable="{str(clickable).lower()}" enabled="true" '
        'focusable="false" focused="false" scrollable="false" '
        'long-clickable="false" password="false" selected="false" '
        f'bounds="{bounds}"/>'
    )


class DumpXmlAdb(FakeAdb):
    """FakeAdb whose uiautomator dump returns canned XML.

    ``tap()`` flips the dump to ``completed_xml`` so the post-tap
    panel read can show a completed state. Since P0 round-3 the
    OCR backend is never consulted for button evidence: a button
    must come from a clickable dump node, so tests that need a
    button put one here instead of scripting OCR ``finds``.
    """

    def __init__(self, xml, completed_xml=None):
        super().__init__()
        self.dump_xml = xml
        self.completed_xml = completed_xml

    def shell(self, *args: str, timeout: float = 60.0) -> str:
        self.shell_calls.append(" ".join(args))
        if args and args[0] in ("uiautomator", "cat"):
            return self.dump_xml
        return ""

    def tap(self, x: int, y: int) -> None:
        super().tap(x, y)
        if self.completed_xml is not None:
            self.dump_xml = self.completed_xml


class EligibilityTests(unittest.TestCase):
    def test_iphone_eligible(self):
        self.assertTrue(is_eligible_prize("一等奖 iPhone 18 Pro"))

    def test_other_phones_skipped_by_default(self):
        self.assertFalse(is_eligible_prize("一等奖 红米 14C"))
        self.assertFalse(is_eligible_prize("一等奖 小米 15"))
        self.assertTrue(is_eligible_prize("一等奖 红米 14C", include_other_phones=True))
        self.assertTrue(is_eligible_prize("一等奖 小米 15", include_other_phones=True))
        self.assertFalse(is_eligible_prize("REDMI Pad", include_other_phones=True))

    def test_macbook_is_eligible(self):
        self.assertTrue(is_eligible_prize("一等奖 Apple MacBook Pro"))
        self.assertTrue(is_eligible_prize("一等奖 苹果笔记本电脑"))

    def test_other_prizes_not_eligible(self):
        self.assertFalse(is_eligible_prize("一等奖 拍立得"))
        self.assertFalse(is_eligible_prize("一等奖 复古 CCD 相机"))
        self.assertFalse(is_eligible_prize("一等奖 Pocket4 云台相机"))

    def test_redmi_observation_is_skipped_by_default(self):
        obs = Observation("广东夫妇", NOW, ocr_text="红米 14C 福袋 02:00")
        self.assertEqual(check_eligible(obs).decision, Decision.SKIP)

    def test_redmi_with_watch_time_is_skipped(self):
        result = check_eligible(
            Observation("某直播间", NOW, ocr_text="红米福袋 观看5分钟后可参与 03:00")
        )
        self.assertEqual(result.decision, Decision.SKIP)

    def test_paid_condition_needs_confirmation(self):
        result = check_eligible(
            Observation("某直播间", NOW, ocr_text="iPhone 福袋 充值抖币参与 03:00")
        )
        self.assertEqual(result.decision, Decision.NEEDS_CONFIRMATION)

    def test_one_diamond_paid_is_flagged_not_auto_paid(self):
        # 1 钻石可直接付，但支付按钮尚无实测依据，不得猜测点击：
        # 仍返回确认，并把金额写进原因里。
        from douyin_fudai_runner import paid_diamond_amount

        self.assertEqual(paid_diamond_amount("送出 1 钻石礼物参与"), 1.0)
        self.assertEqual(paid_diamond_amount("任务：送 5 钻石礼物"), 5.0)
        self.assertIsNone(paid_diamond_amount("发送评论即可参与"))
        result = check_eligible(
            Observation("某直播间", NOW, ocr_text="iPhone 福袋 送 1 钻石礼物 03:00")
        )
        self.assertEqual(result.decision, Decision.NEEDS_CONFIRMATION)
        self.assertIn("1 钻石", result.reasons[0])

    def test_over_one_diamond_paid_must_ask(self):
        result = check_eligible(
            Observation("某直播间", NOW, ocr_text="iPhone 福袋 送 10 钻石礼物 03:00")
        )
        self.assertEqual(result.decision, Decision.NEEDS_CONFIRMATION)
        self.assertIn("超过 1 钻石", result.reasons[0])


class GapTests(unittest.TestCase):
    def test_gap_over_five_minutes_scans(self):
        self.assertEqual(gap_action(301.0), "scan")
        self.assertEqual(gap_action(600.0), "scan")

    def test_five_minutes_or_less_goes_direct(self):
        self.assertEqual(gap_action(300.0), "go_direct")
        self.assertEqual(gap_action(180.0), "go_direct")
        self.assertEqual(gap_action(30.0), "go_direct")


class ParsingTests(unittest.TestCase):
    def test_participants_wan(self):
        self.assertEqual(parse_participants("2.7万人参与"), 27000)
        self.assertEqual(parse_participants("1.3万人参与"), 13000)

    def test_participants_plain(self):
        self.assertEqual(parse_participants("32363人参与"), 32363)

    def test_participants_missing(self):
        self.assertIsNone(parse_participants("福袋 02:00 后开奖"))


class ParticipationTests(unittest.TestCase):
    def test_one_tap_comment_success(self):
        # P0 round-3: the button is proven by a clickable UI-dump
        # node (OCR can no longer locate a button). First panel
        # read: not done. Button found and tapped. Post-tap
        # re-check: the dump flips to completed.
        button_xml = _dump_xml(
            _dump_node("一键发表评论", True, "[100,1150][620,1250]")
        )
        # GPT-6 闭环验收：成功必须同时有“任务已完成 等待开奖”和
        # “请勿离开直播间”两项证据，缺一项不算成功。
        completed_xml = _dump_xml(
            _dump_node("任务已完成 等待开奖", False, "[100,500][620,560]")
            + _dump_node("请勿离开直播间", False, "[100,600][620,660]")
        )
        runner = Runner(
            adb=DumpXmlAdb(button_xml, completed_xml),
            ocr=FakeOcr([""] * 10),
            ledger_path=Path("/tmp/test-ledger.md"), log=lambda *_: None,
        )
        with mock.patch("douyin_fudai_runner.time.sleep", lambda *_: None):
            # First panel read: not done. Button found and tapped.
            # Post-tap re-check: the dump then shows completed.
            self.assertEqual(runner.participate("琦儿"), "participated")
        self.assertIn((360, 1200), runner.adb.taps)

    def test_participated_stops_tapping_immediately(self):
        # Three states (user 2026-12-08): already participated -> stop
        # at once, no tap at all. GPT-6 闭环验收：两项成功证据须同时有。
        ocr = FakeOcr(["福袋面板 任务已完成 等待开奖 请勿离开直播间"])
        runner = make_runner(ocr)
        with mock.patch("douyin_fudai_runner.time.sleep", lambda *_: None):
            self.assertEqual(runner.participate("琦儿"), "participated")
        self.assertEqual(runner.adb.taps, [])

    def test_three_confirmed_failures_abandon(self):
        # Three CONFIRMED failures (tap + fresh panel check still not
        # done) -> abandon the round, go to the next room. Exactly
        # 3 taps, never a 4th, and the failure count is recorded.
        # P0 round-3: the button is proven by a clickable UI-dump
        # node; the dump never flips, so every post-tap re-check
        # still shows not_done.
        button_xml = _dump_xml(
            _dump_node("一键发表评论", True, "[100,1150][620,1250]")
            + _dump_node("福袋面板 任务 (0/2)", False, "[100,500][620,560]")
        )
        runner = Runner(
            adb=DumpXmlAdb(button_xml),
            ocr=FakeOcr([""] * 10),
            ledger_path=Path("/tmp/test-ledger.md"), log=lambda *_: None,
        )
        with mock.patch("douyin_fudai_runner.time.sleep", lambda *_: None):
            self.assertEqual(runner.participate("四火姐姐"), "action_failed")
        self.assertEqual(len(runner.adb.taps), 3)
        self.assertEqual(runner.last_comment_failures, 3)
        self.assertIn("3", runner.last_comment_abandon_reason)
        typed = [c for c in runner.adb.shell_calls if "input text" in c]
        self.assertEqual(typed, [])

    def test_unknown_state_does_not_tap_and_does_not_count_as_failure(self):
        # Unknown state (no button, panel cannot be confirmed): re-check
        # first, never tap blindly, and the re-checks do NOT count as
        # confirmed failures.
        ocr = FakeOcr(["福袋面板 任务 (0/2)"] * 30, finds={})
        runner = make_runner(ocr)
        with mock.patch("douyin_fudai_runner.time.sleep", lambda *_: None):
            self.assertEqual(runner.participate("四火姐姐"), "action_failed")
        self.assertEqual(runner.adb.taps, [])
        self.assertEqual(runner.last_comment_failures, 0)
        self.assertIn("状态不明", runner.last_comment_abandon_reason)
        typed = [c for c in runner.adb.shell_calls if "input text" in c]
        self.assertEqual(typed, [])

    def test_post_tap_unreadable_panel_counts_no_failure_and_never_retaps(self):
        # P0 fix 2026-12-08: after a tap the panel becomes unreadable
        # (UI dump empty / OCR fails -> empty text). That is UNKNOWN,
        # not a confirmed failure: exactly 1 tap, 0 confirmed failures,
        # abandon with reason 状态不明 after 3 unknown re-checks.
        # P0 round-3: the button is proven by a clickable UI-dump
        # node; after the tap the dump flips to an empty hierarchy
        # and the OCR fallback reads empty too.
        button_xml = _dump_xml(
            _dump_node("一键发表评论", True, "[100,1150][620,1250]")
        )
        runner = Runner(
            adb=DumpXmlAdb(button_xml, _dump_xml("")),
            ocr=FakeOcr([""] * 50),
            ledger_path=Path("/tmp/test-ledger.md"), log=lambda *_: None,
        )
        with mock.patch("douyin_fudai_runner.time.sleep", lambda *_: None):
            self.assertEqual(runner.participate("四火姐姐"), "action_failed")
        self.assertEqual(len(runner.adb.taps), 1)
        self.assertEqual(runner.last_comment_failures, 0)
        self.assertIn("状态不明", runner.last_comment_abandon_reason)
        typed = [c for c in runner.adb.shell_calls if "input text" in c]
        self.assertEqual(typed, [])

    def test_post_tap_garbled_panel_is_unknown_not_failure(self):
        # Same rule, other unreadable shape: the post-tap panel text is
        # readable but carries neither a participated marker nor any
        # task-incomplete marker -- ambiguous, so unknown, not failure.
        # P0 round-3: the button is proven by a clickable UI-dump
        # node; after the tap the dump flips to a garbled text node.
        button_xml = _dump_xml(
            _dump_node("一键发表评论", True, "[100,1150][620,1250]")
        )
        garbled_xml = _dump_xml(
            _dump_node("直播间弹幕乱码", False, "[100,500][620,560]")
        )
        runner = Runner(
            adb=DumpXmlAdb(button_xml, garbled_xml),
            ocr=FakeOcr([""] * 50),
            ledger_path=Path("/tmp/test-ledger.md"), log=lambda *_: None,
        )
        with mock.patch("douyin_fudai_runner.time.sleep", lambda *_: None):
            self.assertEqual(runner.participate("四火姐姐"), "action_failed")
        self.assertEqual(len(runner.adb.taps), 1)
        self.assertEqual(runner.last_comment_failures, 0)
        self.assertIn("状态不明", runner.last_comment_abandon_reason)

    def test_classify_panel_state_tri_state(self):
        from douyin_fudai_runner import Runner as R

        self.assertEqual(R._classify_panel_state("任务已完成 等待开奖"), "participated")
        self.assertEqual(R._classify_panel_state("福袋面板 任务 (0/2)"), "not_done")
        # P0 round-2 fix: a button label in PLAIN panel text proves
        # nothing -- it may be a task description. Without button
        # evidence it is unknown, never not_done.
        self.assertEqual(R._classify_panel_state("一键发表评论"), "unknown")
        self.assertEqual(R._classify_panel_state("发送评论"), "unknown")
        self.assertEqual(R._classify_panel_state("发表评论"), "unknown")
        # The same label IS not_done when it comes from a proven
        # button source (clickable UI-dump node only; P0 round-3
        # removed the button-region OCR source).
        self.assertEqual(
            R._classify_panel_state("福袋面板", button_texts="一键发表评论"),
            "not_done",
        )
        self.assertEqual(
            R._classify_panel_state("福袋面板", button_texts="去发表评论"),
            "not_done",
        )
        self.assertEqual(
            R._classify_panel_state("福袋面板", button_texts="发送评论"),
            "not_done",
        )
        self.assertEqual(R._classify_panel_state(""), "unknown")
        self.assertEqual(R._classify_panel_state("   "), "unknown")
        self.assertEqual(R._classify_panel_state("直播间弹幕乱码"), "unknown")

    def test_bare_task_word_is_not_not_done(self):
        # P0 final fix 2026-12-08: a bare "任务" is an ordinary task
        # description, not evidence the task is undone. Only an
        # explicit incomplete state counts.
        from douyin_fudai_runner import Runner as R

        self.assertEqual(
            R._classify_panel_state("福袋任务说明：参与抽奖，评论指定内容"),
            "unknown",
        )
        self.assertEqual(
            R._classify_panel_state("任务说明：点亮粉丝灯牌即可参与"),
            "unknown",
        )
        self.assertEqual(
            R._classify_panel_state("超级福袋 任务：发送指定评论"),
            "unknown",
        )
        # P0 round-2 fix: a description that literally contains a
        # button-like word ("发送评论" / "发表评论") is still just a
        # description -- no button evidence, so unknown.
        self.assertEqual(
            R._classify_panel_state("任务说明：发送评论即可参与"),
            "unknown",
        )
        self.assertEqual(
            R._classify_panel_state("任务说明：发表评论赢福袋"),
            "unknown",
        )
        self.assertEqual(
            R._classify_panel_state("福袋任务：发送评论，点亮灯牌"),
            "unknown",
        )
        self.assertEqual(
            R._classify_panel_state("活动介绍：点击发表评论参与抽奖"),
            "unknown",
        )
        # Explicit incomplete states still count as not_done.
        self.assertEqual(R._classify_panel_state("福袋面板 任务 (1/2)"), "not_done")
        self.assertEqual(R._classify_panel_state("福袋面板 任务 0/2"), "not_done")
        self.assertEqual(R._classify_panel_state("福袋面板 任务未完成"), "not_done")
        # All tasks done (2/2) without a completed marker is not
        # evidence of failure either -- it is ambiguous, re-check.
        self.assertEqual(R._classify_panel_state("福袋面板 任务 (2/2)"), "unknown")

    def test_ordinary_task_description_never_taps_or_counts_failure(self):
        # Same rule at the participate() level: a panel that only
        # describes the task must never be tapped and never counts a
        # confirmed failure; it abandons as 状态不明 after re-checks.
        ocr = FakeOcr(["福袋任务说明：参与抽奖，评论指定内容"] * 30, finds={})
        runner = make_runner(ocr)
        with mock.patch("douyin_fudai_runner.time.sleep", lambda *_: None):
            self.assertEqual(runner.participate("四火姐姐"), "action_failed")
        self.assertEqual(runner.adb.taps, [])
        self.assertEqual(runner.last_comment_failures, 0)
        self.assertIn("状态不明", runner.last_comment_abandon_reason)

    def test_description_with_send_comment_word_is_unknown_no_tap(self):
        # P0 round-2 fix: the panel description says "发送评论",
        # but the node carrying it is NOT clickable: no proven
        # button, so unknown, 0 confirmed failures, 0 taps.
        # (P0 round-3: OCR is no longer consulted for button
        # evidence at all.)
        desc_xml = _dump_xml(
            _dump_node("任务说明：发送评论即可参与", False, "[100,500][620,560]")
        )
        runner = Runner(
            adb=DumpXmlAdb(desc_xml), ocr=FakeOcr([""] * 30),
            ledger_path=Path("/tmp/test-ledger.md"), log=lambda *_: None,
        )
        with mock.patch("douyin_fudai_runner.time.sleep", lambda *_: None):
            self.assertEqual(runner.participate("四火姐姐"), "action_failed")
        self.assertEqual(runner.adb.taps, [])
        self.assertEqual(runner.last_comment_failures, 0)
        self.assertIn("状态不明", runner.last_comment_abandon_reason)

    def test_description_with_publish_comment_word_is_unknown_no_tap(self):
        # Same shape for "发表评论" in a description node.
        desc_xml = _dump_xml(
            _dump_node("活动介绍：点击发表评论参与抽奖", False, "[100,500][620,560]")
        )
        runner = Runner(
            adb=DumpXmlAdb(desc_xml), ocr=FakeOcr([""] * 30),
            ledger_path=Path("/tmp/test-ledger.md"), log=lambda *_: None,
        )
        with mock.patch("douyin_fudai_runner.time.sleep", lambda *_: None):
            self.assertEqual(runner.participate("四火姐姐"), "action_failed")
        self.assertEqual(runner.adb.taps, [])
        self.assertEqual(runner.last_comment_failures, 0)
        self.assertIn("状态不明", runner.last_comment_abandon_reason)

    def test_non_clickable_node_with_button_label_is_not_a_button(self):
        # A description node that literally mentions the button label
        # ("点击一键发表评论参与抽奖") but is not clickable is prose,
        # not a button: unknown, no tap, no failure.
        desc_xml = _dump_xml(
            _dump_node("点击一键发表评论参与抽奖", False, "[100,500][620,560]")
        )
        runner = Runner(
            adb=DumpXmlAdb(desc_xml), ocr=FakeOcr([""] * 30),
            ledger_path=Path("/tmp/test-ledger.md"), log=lambda *_: None,
        )
        with mock.patch("douyin_fudai_runner.time.sleep", lambda *_: None):
            self.assertEqual(runner.participate("四火姐姐"), "action_failed")
        self.assertEqual(runner.adb.taps, [])
        self.assertEqual(runner.last_comment_failures, 0)
        self.assertIn("状态不明", runner.last_comment_abandon_reason)

    def test_real_clickable_button_still_recognised(self):
        # P0 round-2 fix: a genuinely clickable button node is still
        # recognised as not_done, tapped once, and the round succeeds
        # when the post-tap panel shows completed.
        button_xml = _dump_xml(
            _dump_node("一键发表评论", True, "[100,900][620,980]")
            + _dump_node("超级福袋", False, "[10,20][100,80]")
        )
        # GPT-6 闭环验收：成功必须同时有两项证据。
        completed_xml = _dump_xml(
            _dump_node("任务已完成 等待开奖", False, "[100,500][620,560]")
            + _dump_node("请勿离开直播间", False, "[100,600][620,660]")
        )
        runner = Runner(
            adb=DumpXmlAdb(button_xml, completed_xml),
            ocr=FakeOcr([""] * 10),
            ledger_path=Path("/tmp/test-ledger.md"), log=lambda *_: None,
        )
        with mock.patch("douyin_fudai_runner.time.sleep", lambda *_: None):
            self.assertEqual(runner.participate("琦儿"), "participated")
        self.assertEqual(runner.adb.taps, [(360, 940)])
        self.assertEqual(runner.last_comment_failures, 0)

    def test_ocr_without_layout_info_is_unknown_no_tap(self):
        # P0 round-2 fix: UI dump empty, OCR panel text mentions
        # "发送评论" in a description, and the button-region OCR
        # reads nothing usable: the words cannot be proven to be a
        # button, so unknown, 0 failures, 0 taps.
        # P0 round-3: the button-region OCR read is gone entirely;
        # only the panel read is consulted, and it carries no
        # button proof.
        ocr = FakeOcr(
            ["任务说明：发送评论即可参与", ""] * 3 + [""] * 10, finds={}
        )
        runner = make_runner(ocr)
        with mock.patch("douyin_fudai_runner.time.sleep", lambda *_: None):
            self.assertEqual(runner.participate("四火姐姐"), "action_failed")
        self.assertEqual(runner.adb.taps, [])
        self.assertEqual(runner.last_comment_failures, 0)
        self.assertIn("状态不明", runner.last_comment_abandon_reason)

    def test_ocr_instruction_text_with_button_word_and_coords_is_unknown_no_tap(self):
        # P0 round-3 fix (Grok/GPT review): UI dump has no button
        # node; the button-region OCR reads an ordinary instruction
        # ("点击一键发表评论参与抽奖") AND find() returns a
        # coordinate for it. OCR text plus a coordinate cannot prove
        # the words belong to a real button, so the round must end
        # unknown: 0 taps, 0 confirmed failures. This test FAILS on
        # the pre-fix code (it taps the OCR coordinate).
        ocr = FakeOcr(
            ["福袋任务说明：点击一键发表评论参与抽奖"] * 30,
            finds={"一键发表评论": (360, 1200)},
        )
        runner = make_runner(ocr)
        with mock.patch("douyin_fudai_runner.time.sleep", lambda *_: None):
            self.assertEqual(runner.participate("四火姐姐"), "action_failed")
        self.assertEqual(runner.adb.taps, [])
        self.assertEqual(runner.last_comment_failures, 0)
        self.assertIn("状态不明", runner.last_comment_abandon_reason)

    def test_ocr_go_comment_instruction_with_coords_is_unknown_no_tap(self):
        # Same counter-example for the other one-tap label: the
        # instruction says "去发表评论", OCR find() returns a
        # coordinate, the dump has no button node -- still unknown,
        # 0 taps, 0 confirmed failures.
        ocr = FakeOcr(
            ["任务说明：去发表评论即可参与抽奖"] * 30,
            finds={"去发表评论": (360, 1250)},
        )
        runner = make_runner(ocr)
        with mock.patch("douyin_fudai_runner.time.sleep", lambda *_: None):
            self.assertEqual(runner.participate("四火姐姐"), "action_failed")
        self.assertEqual(runner.adb.taps, [])
        self.assertEqual(runner.last_comment_failures, 0)
        self.assertIn("状态不明", runner.last_comment_abandon_reason)

    def test_ocr_instruction_with_explicit_not_done_still_never_taps_without_button(self):
        # P0 round-3: even when the panel EXPLICITLY shows the task
        # incomplete ("任务 (0/2)"), an OCR coordinate for an
        # instruction phrase is not a button. The panel state may
        # read not_done, but with no proven button the round must
        # abandon as unknown: 0 taps, 0 confirmed failures.
        ocr = FakeOcr(
            ["福袋面板 任务 (0/2) 活动介绍：点击一键发表评论参与抽奖"] * 30,
            finds={"一键发表评论": (360, 1200)},
        )
        runner = make_runner(ocr)
        with mock.patch("douyin_fudai_runner.time.sleep", lambda *_: None):
            self.assertEqual(runner.participate("四火姐姐"), "action_failed")
        self.assertEqual(runner.adb.taps, [])
        self.assertEqual(runner.last_comment_failures, 0)
        self.assertIn("状态不明", runner.last_comment_abandon_reason)

    def test_panel_button_texts_never_uses_ocr_fallback(self):
        # P0 round-3: _panel_button_texts() returns "" when the dump
        # has no button node, even though the button-region OCR
        # would read a label-like text. OCR text is never button
        # evidence.
        runner = make_runner(FakeOcr(["一键发表评论"] * 10))
        self.assertEqual(runner._panel_button_texts(), "")

    def test_find_comment_button_never_uses_ocr_coordinates(self):
        # P0 round-3: _find_comment_button() returns (None, "")
        # when the dump has no button node, even though OCR find()
        # would return a coordinate for the label. An OCR hit only
        # proves the words appear in the strip, not that they are
        # a real clickable button.
        runner = make_runner(
            FakeOcr(["福袋面板"] * 10, finds={"一键发表评论": (360, 1200)})
        )
        self.assertEqual(runner._find_comment_button(), (None, ""))

    def test_button_failure_never_types_manually(self):
        ocr = FakeOcr(["福袋面板 任务 (0/2)"] * 10, finds={})
        runner = make_runner(ocr)
        with mock.patch("douyin_fudai_runner.time.sleep", lambda *_: None):
            self.assertEqual(runner.participate("四火姐姐"), "action_failed")
        typed = [c for c in runner.adb.shell_calls if "input text" in c]
        self.assertEqual(typed, [])


class TapExceptionTests(unittest.TestCase):
    """P0 round-2 fix: a tap exception makes the result UNCERTAIN --
    the device may have executed the tap and only the reply failed.
    Never tap the same button again, never count a failure."""

    def _raising_tap_dump_adb(self, xml, completed_xml=None):
        from douyin_fudai_runner import AdbError

        class RaisingTapDumpAdb(DumpXmlAdb):
            def __init__(self):
                super().__init__(xml, completed_xml)
                self.tap_attempts: list[tuple[int, int]] = []

            def tap(self, x: int, y: int) -> None:
                self.tap_attempts.append((x, y))
                # The device may have executed the tap even though
                # the call raises: flip the dump like DumpXmlAdb
                # does, so the re-observation can see the result.
                if self.completed_xml is not None:
                    self.dump_xml = self.completed_xml
                raise AdbError("adb: input tap failed")

        return RaisingTapDumpAdb()

    def _runner_with(self, adb, ocr):
        return Runner(
            adb=adb, ocr=ocr,
            ledger_path=Path("/tmp/test-ledger.md"), log=lambda *_: None,
        )

    def test_tap_exception_then_participated_means_tap_landed(self):
        # The tap was executed by the device but the call raised;
        # a read-only re-observation shows completed: success, and
        # exactly one tap attempt -- no second tap.
        # P0 round-3: the button is proven by a clickable UI-dump
        # node (OCR can no longer locate a button).
        button_xml = _dump_xml(
            _dump_node("一键发表评论", True, "[100,1150][620,1250]")
        )
        completed_xml = _dump_xml(
            _dump_node("任务已完成 等待开奖", False, "[100,500][620,560]")
        )
        adb = self._raising_tap_dump_adb(button_xml, completed_xml)
        ocr = FakeOcr([""] * 10)
        runner = self._runner_with(adb, ocr)
        with mock.patch("douyin_fudai_runner.time.sleep", lambda *_: None):
            self.assertEqual(runner.participate("琦儿"), "participated")
        self.assertEqual(adb.tap_attempts, [(360, 1200)])
        self.assertEqual(runner.last_comment_failures, 0)

    def test_tap_exception_never_retaps_and_counts_no_failure(self):
        # The tap raised and the panel still shows not_done: the
        # result is uncertain, so no second tap, no counted failure,
        # abandon as 状态不明 after read-only re-observation.
        # P0 round-3: the button is proven by a clickable UI-dump
        # node (OCR can no longer locate a button).
        button_xml = _dump_xml(
            _dump_node("一键发表评论", True, "[100,1150][620,1250]")
            + _dump_node("福袋面板 任务 (0/2)", False, "[100,500][620,560]")
        )
        adb = self._raising_tap_dump_adb(button_xml)
        ocr = FakeOcr([""] * 10)
        runner = self._runner_with(adb, ocr)
        with mock.patch("douyin_fudai_runner.time.sleep", lambda *_: None):
            self.assertEqual(runner.participate("四火姐姐"), "action_failed")
        self.assertEqual(adb.tap_attempts, [(360, 1200)])
        self.assertEqual(len(adb.tap_attempts), 1)
        self.assertEqual(runner.last_comment_failures, 0)
        self.assertIn("状态不明", runner.last_comment_abandon_reason)
        self.assertIn("未再点击", runner.last_comment_abandon_reason)


class HandleGapTests(unittest.TestCase):
    def _runner_with_scan(self, assessments):
        runner = make_runner(FakeOcr(["福袋面板"]))
        scanned = []
        runner.scan_follow_list = lambda rooms: (scanned.append(list(rooms)) or assessments)
        return runner, scanned

    def test_no_known_round_scans(self):
        runner, scanned = self._runner_with_scan([])
        with mock.patch("douyin_fudai_runner.time.sleep", lambda *_: None):
            action = runner.handle_gap(["主播A"], None, now=NOW)
        self.assertEqual(action, "scan_empty")
        self.assertEqual(len(scanned), 1)

    def test_empty_scan_has_ten_minute_cooldown(self):
        runner, scanned = self._runner_with_scan([])
        with mock.patch("douyin_fudai_runner.time.sleep", lambda *_: None):
            first = runner.handle_gap(["主播A"], None, now=NOW)
            second = runner.handle_gap(["主播A"], None, now=NOW + timedelta(minutes=5))
        self.assertEqual(first, "scan_empty")
        self.assertEqual(second, "cooldown")
        self.assertEqual(len(scanned), 1)

    def test_next_opening_within_five_minutes_goes_direct(self):
        runner, scanned = self._runner_with_scan([])
        action = runner.handle_gap(["主播A"], NOW + timedelta(minutes=4), now=NOW)
        self.assertEqual(action, "go_direct")
        self.assertEqual(scanned, [])

    def test_next_opening_over_five_minutes_scans(self):
        runner, scanned = self._runner_with_scan([])
        with mock.patch("douyin_fudai_runner.time.sleep", lambda *_: None):
            action = runner.handle_gap(["主播A"], NOW + timedelta(minutes=8), now=NOW)
        self.assertEqual(action, "scan_empty")
        self.assertEqual(len(scanned), 1)


class ExclusionTests(unittest.TestCase):
    """森觅美学 exclusion lives in code (P0 fix 2026-12-08)."""

    def test_senmi_rooms_skipped_at_scan_entry(self):
        import tempfile

        from douyin_fudai_runner import check_eligible

        with tempfile.TemporaryDirectory() as tmp:
            ledger = Path(tmp) / "ledger.md"
            ocr = FakeOcr(["iPhone 02:00"])
            runner = make_runner(ocr, ledger=str(ledger))
            scanned = []
            logs = []
            runner.log = lambda msg: logs.append(msg)
            runner.process_room = lambda room: (
                scanned.append(room)
                or check_eligible(
                    Observation(room, NOW, ocr_text="iPhone 17 福袋 05:00")
                )
            )
            results = runner.scan_follow_list(["森觅美学", "琦儿", "森觅"])
            self.assertEqual(scanned, ["琦儿"])
            self.assertEqual(len(results), 1)
            self.assertTrue(
                any("森觅美学" in m and "跳过" in m for m in logs)
            )
            self.assertTrue(any("森觅" in m and "跳过" in m for m in logs))
            # The skip is durable: written to the ledger with a reason.
            ledger_text = ledger.read_text(encoding="utf-8")
            self.assertIn("森觅美学", ledger_text)
            self.assertIn("跳过", ledger_text)
            # A second pass logs again but writes no duplicate ledger row.
            runner.scan_follow_list(["森觅美学"])
            self.assertEqual(
                ledger_text.count("森觅美学"),
                ledger.read_text(encoding="utf-8").count("森觅美学"),
            )

    def test_similar_names_are_not_excluded(self):
        from douyin_fudai_runner import is_excluded_room

        self.assertTrue(is_excluded_room("森觅美学"))
        self.assertTrue(is_excluded_room("森觅"))
        self.assertTrue(is_excluded_room("森觅美学直播间"))
        self.assertFalse(is_excluded_room("王一楠"))
        self.assertFalse(is_excluded_room("陈泽"))
        self.assertFalse(is_excluded_room("森林小屋"))
        self.assertFalse(is_excluded_room(""))
        self.assertFalse(is_excluded_room("森系穿搭"))


class DeviceGateTests(unittest.TestCase):
    """Device stop protection (P0 fix 2026-12-08)."""

    def test_main_refuses_by_default_before_any_adb(self):
        from douyin_fudai_runner import main

        with mock.patch("douyin_fudai_runner.Adb") as mock_adb:
            rc = main(["--rooms", "琦儿"])
        self.assertEqual(rc, 2)
        mock_adb.assert_not_called()

    def test_main_refuses_even_with_dry_run(self):
        from douyin_fudai_runner import main

        with mock.patch("douyin_fudai_runner.Adb") as mock_adb:
            rc = main(["--rooms", "琦儿", "--dry-run", "--once"])
        self.assertEqual(rc, 2)
        mock_adb.assert_not_called()

    def test_main_runs_with_explicit_allow_run(self):
        from douyin_fudai_runner import main

        with (
            mock.patch("douyin_fudai_runner.Adb") as mock_adb,
            mock.patch("douyin_fudai_runner.RapidOcr"),
            mock.patch("douyin_fudai_runner.Runner") as mock_runner_cls,
        ):
            mock_adb.return_value.devices.return_value = (
                "List of devices attached\nfake-device\tdevice\n"
            )
            mock_runner_cls.return_value.run_round.return_value = None
            rc = main(["--rooms", "琦儿", "--allow-run", "--once"])
        self.assertEqual(rc, 0)
        mock_adb.assert_called_once()
        mock_runner_cls.return_value.run_round.assert_called_once()

    def test_env_var_allows_run_without_flag(self):
        from douyin_fudai_runner import main

        with (
            mock.patch.dict(os.environ, {"DOUYIN_FUDAI_ALLOW_RUN": "1"}),
            mock.patch("douyin_fudai_runner.Adb") as mock_adb,
            mock.patch("douyin_fudai_runner.RapidOcr"),
            mock.patch("douyin_fudai_runner.Runner") as mock_runner_cls,
        ):
            mock_adb.return_value.devices.return_value = (
                "List of devices attached\nfake-device\tdevice\n"
            )
            mock_runner_cls.return_value.run_round.return_value = None
            rc = main(["--rooms", "琦儿", "--once"])
        self.assertEqual(rc, 0)
        mock_adb.assert_called_once()

    def test_env_var_other_values_do_not_allow(self):
        from douyin_fudai_runner import main

        with (
            mock.patch.dict(os.environ, {"DOUYIN_FUDAI_ALLOW_RUN": "0"}),
            mock.patch("douyin_fudai_runner.Adb") as mock_adb,
        ):
            rc = main(["--rooms", "琦儿"])
        self.assertEqual(rc, 2)
        mock_adb.assert_not_called()

    def test_main_refuses_uncalibrated_device_profile(self):
        """Ace 6 (2026-12-08): coordinates uncalibrated -> refuse
        before any ADB operation, even with --allow-run."""
        from douyin_fudai_runner import main

        with mock.patch("douyin_fudai_runner.Adb") as mock_adb:
            rc = main([
                "--rooms", "琦儿", "--allow-run", "--once",
                "--device-profile", "ace6",
            ])
        self.assertEqual(rc, 2)
        mock_adb.assert_not_called()

    def test_main_accepts_calibrated_device_profile(self):
        from douyin_fudai_runner import main

        with (
            mock.patch("douyin_fudai_runner.Adb") as mock_adb,
            mock.patch("douyin_fudai_runner.RapidOcr"),
            mock.patch("douyin_fudai_runner.Runner") as mock_runner_cls,
        ):
            mock_adb.return_value.devices.return_value = (
                "List of devices attached\nfake-device\tdevice\n"
            )
            mock_runner_cls.return_value.run_round.return_value = None
            # 已校准且字段完整的配置才放行。mate20pro 当前缺三个
            # 进房键（坐标待独立 profile 对话确认，GPT-6 裁决
            # 2026-12-12），会被启动前配置预检拒绝，见
            # ConfigPrecheckTests；此处用完整的红米配置验证放行路径。
            rc = main([
                "--rooms", "琦儿", "--allow-run", "--once",
                "--device-profile", "redmi-k100",
            ])
        self.assertEqual(rc, 0)
        mock_adb.assert_called_once()

    def test_resolve_device_profile(self):
        from douyin_fudai_runner import (
            DEVICE_PROFILES,
            resolve_device_profile,
        )

        mate = resolve_device_profile("mate20pro")
        self.assertTrue(mate["calibrated"])
        self.assertEqual(mate["screen"], (720, 1560))
        self.assertEqual(DEVICE_PROFILES["ace6"]["screen"], (1272, 2800))
        self.assertFalse(DEVICE_PROFILES["ace6"]["calibrated"])
        self.assertIsNone(DEVICE_PROFILES["ace6"]["bag_icon_candidates"])
        # redmi-k100 (GPT-6 第二轮)：实测密度 292，不得留 None；
        # 头像圈列坐标集中在配置里，不散落在函数中。
        redmi = resolve_device_profile("redmi-k100")
        self.assertEqual(redmi["density"], 292)
        self.assertEqual(redmi["live_list_avatar_x"], (60, 430))
        self.assertEqual(redmi["live_list_avatar_column_split_x"], 360)
        with self.assertRaises(ValueError):
            resolve_device_profile("ace6")
        with self.assertRaises(ValueError):
            resolve_device_profile("no-such-phone")


class TesseractFindScalingTests(unittest.TestCase):
    """TesseractOcr.find must scale TSV pixels to the logical screen
    (Ace 6 adaptation 2026-12-08). No tesseract binary is needed: the
    subprocess call is mocked and the PNG is built with PIL."""

    def _png(self, width, height):
        import io

        from PIL import Image

        buf = io.BytesIO()
        Image.new("RGB", (width, height), "white").save(buf, format="PNG")
        return buf.getvalue()

    def _tsv(self, text, left, top, width, height):
        header = "\t".join(
            ["level", "page_num", "block_num", "par_num", "line_num",
             "word_num", "left", "top", "width", "height", "conf", "text"]
        )
        row = "\t".join(
            ["5", "1", "1", "1", "1", "1",
             str(left), str(top), str(width), str(height), "90", text]
        )
        return (header + "\n" + row + "\n").encode()

    def _find(self, png, tsv_bytes):
        import subprocess

        from douyin_fudai_runner import TesseractOcr

        proc = subprocess.CompletedProcess(
            args=["tesseract"], returncode=0, stdout=tsv_bytes, stderr=b""
        )
        with mock.patch(
            "douyin_fudai_runner.subprocess.run", return_value=proc
        ):
            return TesseractOcr().find(png, "一键发表评论")

    def test_find_scales_downscaled_png_to_screen(self):
        # 360x780 PNG (half of 720x1560): centre (140, 210) scales to
        # (280, 420) on the logical screen.
        self.assertEqual(
            self._find(self._png(360, 780),
                       self._tsv("一键发表评论", 100, 200, 80, 20)),
            (280, 420),
        )

    def test_find_is_identity_at_native_screen_size(self):
        self.assertEqual(
            self._find(self._png(720, 1560),
                       self._tsv("一键发表评论", 100, 200, 80, 20)),
            (140, 210),
        )

    def test_find_returns_none_when_needle_absent(self):
        self.assertIsNone(
            self._find(self._png(720, 1560),
                       self._tsv("别的文字", 100, 200, 80, 20))
        )


class TokenSavingTests(unittest.TestCase):
    """2026-12-07 quota work: UI dump first, downscale + crop screenshots."""

    def test_downscale_shrinks_wide_png(self):
        import io

        from PIL import Image

        from douyin_fudai_runner import crop_png, downscale_png

        img = Image.new("RGB", (3120, 1440), "white")
        buf = io.BytesIO()
        img.save(buf, format="PNG")
        small = downscale_png(buf.getvalue())
        self.assertEqual(Image.open(io.BytesIO(small)).size[0], 720)
        self.assertLess(len(small), len(buf.getvalue()))
        panel = crop_png(buf.getvalue(), (0.0, 0.18, 1.0, 0.78))
        self.assertLess(Image.open(io.BytesIO(panel)).size[1], 1440)

    def test_rapidocr_result_join_keeps_confident_rows(self):
        from douyin_fudai_runner import rapidocr_text_from_result

        rows = [
            ([[0, 0], [1, 0], [1, 1], [0, 1]], "超级福袋", 1.0),
            ([[0, 0], [1, 0], [1, 1], [0, 1]], "3万人成功参与／06：49后开奖", 0.98),
            ([[0, 0], [1, 0], [1, 1], [0, 1]], "乱码", 0.3),
        ]
        text = rapidocr_text_from_result(rows)
        self.assertIn("超级福袋", text)
        self.assertIn("06：49", text)
        self.assertNotIn("乱码", text)

    def test_ui_dump_parses_text_and_bounds(self):
        adb = FakeAdb()
        xml = (
            '<node text="一键发表评论" content-desc="" bounds="[100,900][620,980]"/>'
            '<node text="福袋" bounds="[10,20][100,80]"/>'
        )
        adb.shell = lambda *a, **k: xml  # noqa: E731
        self.assertIn("一键发表评论", adb.ui_dump_text())
        self.assertEqual(adb.find_in_ui_dump("一键发表评论"), (360, 940))

    def test_ui_dump_button_nodes_only_clickable(self):
        # P0 round-2 fix: only clickable/Button nodes are buttons; a
        # plain text node is never a button even if it mentions one.
        xml = _dump_xml(
            _dump_node("一键发表评论", True, "[100,900][620,980]")
            + _dump_node("任务说明：发送评论即可参与", False, "[100,500][620,560]")
            + _dump_node("去发表评论", False, "[100,1000][620,1080]")
        )
        adb = DumpXmlAdb(xml)
        self.assertEqual(adb.ui_dump_button_nodes(), [("一键发表评论", 360, 940)])
        self.assertEqual(adb.find_button_in_ui_dump("一键发表评论"), (360, 940))
        self.assertIsNone(adb.find_button_in_ui_dump("发送评论"))
        self.assertIsNone(adb.find_button_in_ui_dump("去发表评论"))


class PanelReadExceptionTests(unittest.TestCase):
    """P0 final fix 2026-12-08: an exception in ANY panel-read step
    (UI dump / screenshot / OCR) is "unknown" -- never a confirmed
    failure, never a blind re-tap."""

    def test_ocr_raising_is_unknown_not_failure(self):
        class RaisingOcr:
            def text(self, png: bytes) -> str:
                raise RuntimeError("OCR crashed")

            def find(self, png: bytes, needle: str):
                raise RuntimeError("OCR crashed")

        runner = make_runner(RaisingOcr())
        with mock.patch("douyin_fudai_runner.time.sleep", lambda *_: None):
            self.assertEqual(runner.participate("四火姐姐"), "action_failed")
        self.assertEqual(runner.adb.taps, [])
        self.assertEqual(runner.last_comment_failures, 0)
        self.assertIn("状态不明", runner.last_comment_abandon_reason)

    def test_screencap_raising_is_unknown_not_failure(self):
        from douyin_fudai_runner import AdbError

        class RaisingScreencapAdb(FakeAdb):
            def screencap_png(self) -> bytes:
                raise AdbError("screencap did not return a PNG")

        ocr = FakeOcr(["福袋面板 任务 (0/2)"] * 30, finds={"一键发表评论": (360, 1200)})
        runner = Runner(
            adb=RaisingScreencapAdb(), ocr=ocr,
            ledger_path=Path("/tmp/test-ledger.md"), log=lambda *_: None,
        )
        with mock.patch("douyin_fudai_runner.time.sleep", lambda *_: None):
            self.assertEqual(runner.participate("四火姐姐"), "action_failed")
        self.assertEqual(runner.adb.taps, [])
        self.assertEqual(runner.last_comment_failures, 0)
        self.assertIn("状态不明", runner.last_comment_abandon_reason)

    def test_ui_dump_raising_falls_back_to_screenshot_state_but_no_button_proof(self):
        # P0 round-3 fix: the UI dump raises, but the screenshot
        # path still reads the panel state (not_done via the
        # progress fraction). The button, however, can no longer
        # come from OCR: with no dump button node there is no proof
        # the OCR words are a button, so the round abandons as
        # unknown -- 0 taps, 0 confirmed failures -- instead of
        # tapping an OCR coordinate. (Pre-fix this test expected
        # "participated" with 1 tap via the OCR fallback; that
        # behaviour is exactly the P0-1 vulnerability.)
        from douyin_fudai_runner import AdbError

        class RaisingUiDumpAdb(FakeAdb):
            def ui_dump_text(self) -> str:
                raise AdbError("uiautomator dump failed")

        ocr = FakeOcr(
            ["福袋面板 任务 (0/2)"] * 30,
            finds={"一键发表评论": (360, 1200)},
        )
        runner = Runner(
            adb=RaisingUiDumpAdb(), ocr=ocr,
            ledger_path=Path("/tmp/test-ledger.md"), log=lambda *_: None,
        )
        with mock.patch("douyin_fudai_runner.time.sleep", lambda *_: None):
            self.assertEqual(runner.participate("琦儿"), "action_failed")
        self.assertEqual(runner.adb.taps, [])
        self.assertEqual(runner.last_comment_failures, 0)
        self.assertIn("状态不明", runner.last_comment_abandon_reason)

    def test_ui_dump_and_ocr_both_raising_is_unknown(self):
        from douyin_fudai_runner import AdbError

        class RaisingUiDumpAdb(FakeAdb):
            def ui_dump_text(self) -> str:
                raise AdbError("uiautomator dump failed")

        class RaisingOcr:
            def text(self, png: bytes) -> str:
                raise RuntimeError("OCR crashed")

            def find(self, png: bytes, needle: str):
                raise RuntimeError("OCR crashed")

        runner = Runner(
            adb=RaisingUiDumpAdb(), ocr=RaisingOcr(),
            ledger_path=Path("/tmp/test-ledger.md"), log=lambda *_: None,
        )
        with mock.patch("douyin_fudai_runner.time.sleep", lambda *_: None):
            self.assertEqual(runner.participate("四火姐姐"), "action_failed")
        self.assertEqual(runner.adb.taps, [])
        self.assertEqual(runner.last_comment_failures, 0)
        self.assertIn("状态不明", runner.last_comment_abandon_reason)

    def test_ocr_find_raising_is_unknown_not_failure(self):
        # Panel text reads fine (not_done), but no button can be
        # proven: the dump has no button node and (P0 round-3) the
        # button lookup no longer consults OCR find at all, even
        # when it would raise. No blind tap, no counted failure.
        class FindRaisingOcr(FakeOcr):
            def find(self, png: bytes, needle: str):
                raise RuntimeError("OCR find crashed")

        ocr = FindRaisingOcr(
            ["福袋面板 任务 (0/2)"] * 30, finds={"一键发表评论": (360, 1200)}
        )
        runner = make_runner(ocr)
        with mock.patch("douyin_fudai_runner.time.sleep", lambda *_: None):
            self.assertEqual(runner.participate("四火姐姐"), "action_failed")
        self.assertEqual(runner.adb.taps, [])
        self.assertEqual(runner.last_comment_failures, 0)
        self.assertIn("状态不明", runner.last_comment_abandon_reason)


class FakeClock:
    """Deterministic clock for idle_browse(): sleep() advances time."""

    def __init__(self):
        self.t = 0.0
        self.sleeps: list[float] = []

    def monotonic(self) -> float:
        return self.t

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.t += seconds

    def advance(self, seconds: float) -> None:
        """Move the clock without recording a sleep (a swipe's cost)."""
        self.t += seconds


class IdleBrowseTests(unittest.TestCase):
    """P0 final fix 2026-12-08: idle_browse() must never run past its
    deadline (2 minutes before the next opening). The remaining time
    is re-checked before every swipe and every wait."""

    def _browse(self, seconds, dwell):
        clock = FakeClock()
        runner = make_runner(FakeOcr(["福袋面板"]))
        with mock.patch("douyin_fudai_runner.random.uniform", return_value=dwell):
            runner.idle_browse(
                seconds, now_fn=clock.monotonic, sleep_fn=clock.sleep
            )
        return runner, clock

    def test_wait_never_exceeds_remaining(self):
        # 5 s left, random dwell wants 12 s: the wait is capped at 5 s.
        runner, clock = self._browse(5.0, dwell=12.0)
        self.assertEqual(clock.sleeps, [5.0])
        self.assertEqual(len(runner.adb.swipes), 1)
        self.assertLessEqual(sum(clock.sleeps), 5.0)

    def test_short_remaining_skips_swipe(self):
        # 1.5 s left is not enough for one swipe plus a dwell: do
        # nothing at all, do not start a swipe that would overrun.
        runner, clock = self._browse(1.5, dwell=12.0)
        self.assertEqual(runner.adb.swipes, [])
        self.assertEqual(clock.sleeps, [])

    def test_multiple_cycles_total_never_exceeds_budget(self):
        # 10 s budget, 4 s dwell: swipe, sleep 4, swipe, sleep 4,
        # swipe, sleep 2 (capped) -- total exactly 10 s, never more.
        runner, clock = self._browse(10.0, dwell=4.0)
        self.assertEqual(clock.sleeps, [4.0, 4.0, 2.0])
        self.assertEqual(len(runner.adb.swipes), 3)
        self.assertEqual(sum(clock.sleeps), 10.0)

    def test_swipe_timeout_capped_by_remaining(self):
        # 3 s left: the swipe's ADB timeout is 3 s, not the 10 s cap.
        runner, _ = self._browse(3.0, dwell=12.0)
        self.assertEqual(len(runner.adb.swipes), 1)
        self.assertEqual(runner.adb.swipes[0][5], 3.0)
        # Long budget: the timeout never exceeds the 10 s hard cap.
        runner, _ = self._browse(30.0, dwell=4.0)
        self.assertTrue(all(s[5] <= 10.0 for s in runner.adb.swipes))
        self.assertEqual(runner.adb.swipes[0][5], 10.0)

    def test_random_wait_capped_at_deadline(self):
        # 7 s left, random dwell wants 12 s: one swipe, one 7 s wait.
        runner, clock = self._browse(7.0, dwell=12.0)
        self.assertEqual(clock.sleeps, [7.0])
        self.assertEqual(len(runner.adb.swipes), 1)

    def _browse_with_swipe(self, seconds, dwell, swipe_seconds):
        # P0 round-2: the fake swipe consumes simulated time, so the
        # test can prove the deadline still holds after a slow swipe.
        clock = FakeClock()
        runner = make_runner(FakeOcr(["福袋面板"]))
        runner.adb.swipe_seconds = swipe_seconds
        runner.adb.advance_time = clock.advance
        with mock.patch("douyin_fudai_runner.random.uniform", return_value=dwell):
            runner.idle_browse(
                seconds, now_fn=clock.monotonic, sleep_fn=clock.sleep
            )
        return runner, clock

    def test_swipe_cost_recomputed_after_swipe(self):
        # Each swipe costs 2 s of a 10 s budget: swipe, wait 4, swipe,
        # wait 2 (capped) -- remaining is re-read after every swipe.
        runner, clock = self._browse_with_swipe(10.0, dwell=4.0, swipe_seconds=2.0)
        self.assertEqual(clock.sleeps, [4.0, 2.0])
        self.assertEqual(len(runner.adb.swipes), 2)
        self.assertEqual(clock.t, 10.0)

    def test_swipe_consuming_near_budget_caps_wait(self):
        # A swipe costs 8 s of a 10 s budget: the wait after it is
        # capped at the 2 s left, never past the deadline.
        runner, clock = self._browse_with_swipe(10.0, dwell=12.0, swipe_seconds=8.0)
        self.assertEqual(clock.sleeps, [2.0])
        self.assertEqual(len(runner.adb.swipes), 1)
        self.assertEqual(clock.t, 10.0)

    def test_swipe_timeout_stops_immediately(self):
        # A swipe that raises (ADB error / timeout) stops the round
        # at once: no second swipe, no wait.
        from douyin_fudai_runner import AdbError

        class RaisingSwipeAdb(FakeAdb):
            def swipe(self, x1, y1, x2, y2, ms=300, timeout=10.0):
                self.swipes.append((x1, y1, x2, y2, ms, timeout))
                raise AdbError("adb: input swipe timed out")

        clock = FakeClock()
        runner = Runner(
            adb=RaisingSwipeAdb(), ocr=FakeOcr(["福袋面板"]),
            ledger_path=Path("/tmp/test-ledger.md"), log=lambda *_: None,
        )
        with mock.patch("douyin_fudai_runner.random.uniform", return_value=4.0):
            runner.idle_browse(30.0, now_fn=clock.monotonic, sleep_fn=clock.sleep)
        self.assertEqual(len(runner.adb.swipes), 1)
        self.assertEqual(clock.sleeps, [])

    def test_swipe_ending_exactly_at_deadline_stops(self):
        # The swipe ends exactly on the deadline: no wait, no new swipe.
        runner, clock = self._browse_with_swipe(10.0, dwell=4.0, swipe_seconds=10.0)
        self.assertEqual(len(runner.adb.swipes), 1)
        self.assertEqual(clock.sleeps, [])
        self.assertEqual(clock.t, 10.0)

    def test_no_new_swipe_when_remaining_under_two_seconds_after_swipe(self):
        # After an 8.5 s swipe only 1.5 s remain: the wait is capped
        # at 1.5 s and no second swipe is ever started.
        runner, clock = self._browse_with_swipe(10.0, dwell=12.0, swipe_seconds=8.5)
        self.assertEqual(len(runner.adb.swipes), 1)
        self.assertEqual(clock.sleeps, [1.5])
        self.assertEqual(clock.t, 10.0)

    def test_now_fn_raising_stops_safely(self):
        # A failing time source stops the round at once: no swipe,
        # no wait.
        calls = {"n": 0}

        def flaky_now():
            calls["n"] += 1
            if calls["n"] == 1:
                return 0.0
            raise RuntimeError("clock failed")

        clock = FakeClock()
        runner = make_runner(FakeOcr(["福袋面板"]))
        with mock.patch("douyin_fudai_runner.random.uniform", return_value=4.0):
            runner.idle_browse(30.0, now_fn=flaky_now, sleep_fn=clock.sleep)
        self.assertEqual(runner.adb.swipes, [])
        self.assertEqual(clock.sleeps, [])


class LedgerTests(unittest.TestCase):
    def test_participation_row_shape(self):
        row = participation_row(
            entered_at=datetime(2026, 12, 7, 8, 1, 24),
            room="王一楠",
            prize="iPhone 17",
            conditions="仅发送指定评论",
            result="未中奖",
            note="开奖 08:06:30",
        )
        self.assertTrue(row.startswith("| 2026-12-07 08:01:24 | 王一楠 | iPhone 17 |"))
        self.assertIn("未中奖", row)
        self.assertTrue(row.endswith("|\n"))


class RedmiProfileTests(unittest.TestCase):
    """GPT-6 裁决 2026-12-10：红米 profile 就地修正 redmi-k100，
    坐标以台账实测为准；main 与 Runner 默认同步为红米。"""

    def test_redmi_profile_values_match_ledger(self):
        profile = resolve_device_profile("redmi-k100")
        self.assertEqual(profile["screen"], (720, 1560))
        self.assertEqual(profile["density"], 292)
        # 台账 2026-12-09 20:43-20:54 实测：徽章 (50,350)/(130,350)，
        # 购物车 (410,1405)；Grok 的右徽章 140 只作待验证备选。
        self.assertEqual(
            profile["bag_icon_candidates"], [(50, 350), (130, 350)]
        )
        self.assertEqual(profile["cart_tap"], (410, 1405))
        # 2026-12-10 Stage A 复测：快路径（直接 shell screencap）
        # 均值 8.1 秒，旧 exec-out 路径均值 27.3 秒作回退。
        self.assertEqual(profile["screenshot_round_trip_seconds"], 8.0)
        self.assertTrue(profile["calibrated"])

    def test_redmi_underscore_name_normalises(self):
        self.assertIs(
            resolve_device_profile("redmi_k100"),
            resolve_device_profile("redmi-k100"),
        )
        # DEVICE_PROFILES 里只能有一个红米键。
        self.assertNotIn("redmi_k100", DEVICE_PROFILES)

    def test_startup_log_prints_normalised_name(self):
        # 新对话 GPT 验收补充：用 redmi_k100 启动时，日志必须打印
        # 归一化后的 redmi-k100，不能打印原始输入。
        import io
        from contextlib import redirect_stdout

        from douyin_fudai_runner import main

        with (
            mock.patch("douyin_fudai_runner.Adb") as mock_adb,
            mock.patch("douyin_fudai_runner.RapidOcr"),
            mock.patch("douyin_fudai_runner.Runner") as mock_runner_cls,
        ):
            mock_adb.return_value.devices.return_value = (
                "List of devices attached\nfake-device\tdevice\n"
            )
            mock_runner_cls.return_value.run_round.return_value = None
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = main([
                    "--rooms", "琦儿", "--allow-run", "--once",
                    "--device-profile", "redmi_k100",
                ])
        self.assertEqual(rc, 0)
        self.assertIn("设备配置：redmi-k100 ", buf.getvalue())
        self.assertNotIn("redmi_k100", buf.getvalue())

    def test_archive_fields_exist_but_are_not_production_keys(self):
        profile = resolve_device_profile("redmi-k100")
        archive = profile["archive_unverified"]
        self.assertEqual(archive["comment_tap"], (360, 1345))
        self.assertEqual(archive["exit_x"], (690, 200))
        self.assertEqual(archive["bag_icon_right_alt"], (140, 350))
        # 档案段不在顶层：生产路径读不到 comment_tap / exit_x。
        self.assertNotIn("comment_tap", profile)
        self.assertNotIn("exit_x", profile)

    def test_defaults_are_redmi_in_runner_and_main(self):
        runner = make_runner(FakeOcr([""]))
        self.assertIs(runner.device_profile, DEVICE_PROFILES["redmi-k100"])
        from douyin_fudai_runner import main

        with (
            mock.patch("douyin_fudai_runner.Adb") as mock_adb,
            mock.patch("douyin_fudai_runner.RapidOcr"),
            mock.patch("douyin_fudai_runner.Runner") as mock_runner_cls,
        ):
            mock_adb.return_value.devices.return_value = (
                "List of devices attached\nfake-device\tdevice\n"
            )
            mock_runner_cls.return_value.run_round.return_value = None
            # 不传 --device-profile：默认必须是红米，不是华为。
            rc = main(["--rooms", "琦儿", "--allow-run", "--once"])
        self.assertEqual(rc, 0)
        _, kwargs = mock_runner_cls.call_args
        self.assertIs(kwargs["device_profile"], DEVICE_PROFILES["redmi-k100"])


class AppendParticipationTests(unittest.TestCase):
    """GPT-6 第二轮 Stage 1/5B：append_participation() 真实写入，
    不 Mock 记账；成功/失败分支都真实执行。同房同开奖的去重
    按 GPT-6 第三轮改：取消拦截、只留诊断，第二次仍写入。"""

    def _item(self):
        obs = Observation(
            "刘媛媛", NOW, ocr_text="iPhone 17 福袋 05:00",
            prize_text="iPhone 17", conditions_text="仅发送指定评论",
            countdown_seconds=300.0,
        )
        assessment = check_eligible(obs)
        self.assertEqual(assessment.decision, Decision.ELIGIBLE)
        return ScheduleItem(
            room="刘媛媛", opening_at=obs.opening_at, return_at=NOW,
            lead_seconds=0.0, idle_seconds=0.0, assessment=assessment,
        )

    def test_append_participation_writes_real_row(self):
        with tempfile.TemporaryDirectory() as tmp:
            ledger = Path(tmp) / "ledger.md"
            runner = make_runner(FakeOcr([""]), ledger=str(ledger))
            runner.append_participation(
                self._item(), NOW, "已参与，待查"
            )
            text = ledger.read_text(encoding="utf-8")
            self.assertIn("刘媛媛", text)
            self.assertIn("iPhone 17", text)
            self.assertIn("已参与，待查", text)

    def test_record_participation_duplicate_writes_with_diagnostic(self):
        # GPT-6 第三轮（2026-12-10）：同房同开奖去重取消拦截、只留
        # 诊断——第二次仍写入（失败首试后成功重试的记录不能丢）。
        with tempfile.TemporaryDirectory() as tmp:
            ledger = Path(tmp) / "ledger.md"
            logs = []
            runner = make_runner(FakeOcr([""]), ledger=str(ledger))
            runner.log = lambda msg: logs.append(msg)
            item = self._item()
            self.assertTrue(
                runner._record_participation(item, NOW, "已参与，待查")
            )
            self.assertTrue(
                runner._record_participation(item, NOW, "已参与，待查")
            )
            rows = ledger.read_text(encoding="utf-8").strip().splitlines()
            self.assertEqual(len(rows), 2)
            self.assertTrue(any("重复记账诊断" in m for m in logs))

    def test_record_participation_failure_returns_false_not_raise(self):
        with tempfile.TemporaryDirectory() as tmp:
            # 台账目录不存在：写盘失败必须返回 False、不崩溃、不谎报成功。
            ledger = Path(tmp) / "missing" / "ledger.md"
            runner = make_runner(FakeOcr([""]), ledger=str(ledger))
            self.assertFalse(
                runner._record_participation(
                    self._item(), NOW, "未确认参加", participated="否"
                )
            )

    def test_append_participation_dry_run_writes_nothing(self):
        with tempfile.TemporaryDirectory() as tmp:
            ledger = Path(tmp) / "ledger.md"
            runner = make_runner(FakeOcr([""]), ledger=str(ledger))
            runner.dry_run = True
            runner.append_participation(self._item(), NOW, "已参与，待查")
            self.assertFalse(ledger.exists())


def _real_png():
    import io

    from PIL import Image

    img = Image.new("RGB", (720, 1560), "white")
    # 2026-12-10 leave-room 修复：ScriptedAdb 的截图模拟“房内左上角
    # 有粉色礼物徽章”，这样 open_bag_panel() 的徽章颜色门禁会放行
    # 左侧候选坐标；无徽章的分支由 BadgeSideTests 的合成图覆盖。
    for x in range(30, 81):
        for y in range(300, 361):
            img.putpixel((x, y), (255, 90, 200))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


class ScriptedAdb(DumpXmlAdb):
    """Dump-driven ADB with tap-accurate page changes, for the
    single-entry integration tests (GPT-6 第二轮 C).

    The dump starts as the “正在直播” list page. Tapping the avatar
    circle flips it to the room page; tapping the comment button
    flips it to the completed panel. Bag-icon taps change nothing.
    Screenshots return a real PNG so downscale_png() works.
    """

    def __init__(self, list_xml, room_xml, completed_xml=None,
                 avatar_xy=None, button_xy=None, avatar_tap_flips=True):
        super().__init__(list_xml, completed_xml)
        self.list_xml = list_xml
        self.room_xml = room_xml
        self.avatar_xy = avatar_xy
        self.button_xy = button_xy
        self.avatar_tap_flips = avatar_tap_flips

    def screencap_png(self):
        return _real_png()

    def tap(self, x, y):
        FakeAdb.tap(self, x, y)
        if self.avatar_xy is not None and (x, y) == self.avatar_xy:
            if self.avatar_tap_flips:
                self.dump_xml = self.room_xml
        elif self.button_xy is not None and (x, y) == self.button_xy:
            if self.completed_xml is not None:
                self.dump_xml = self.completed_xml

    def swipe(self, x1, y1, x2, y2, ms=300, timeout=10.0):
        FakeAdb.swipe(self, x1, y1, x2, y2, ms, timeout)
        # 300 ms long-press on the avatar circle (x1 == x2, y1 == y2).
        if (
            self.avatar_xy is not None
            and (x1, y1) == self.avatar_xy
            and x1 == x2
            and y1 == y2
        ):
            self.dump_xml = self.room_xml

    def back(self):
        # Back exits the room to the list page (the real dump changes).
        FakeAdb.keyevent(self, 4)
        self.dump_xml = self.list_xml


def _list_xml():
    return _dump_xml(
        _dump_node("返回", True, "[11,159][91,239]")
        + _dump_node("正在直播", False, "[298,178][422,220]")
    )


def _room_xml_not_done():
    return _dump_xml(
        _dump_node("说点什么", False, "[100,1400][300,1450]")
        + _dump_node("超级福袋", False, "[200,300][400,360]")
        + _dump_node("任务 (1/2)", False, "[200,900][400,950]")
        + _dump_node("一键发表评论", True, "[300,1300][420,1400]")
    )


def _room_xml_completed():
    return _dump_xml(
        _dump_node("任务已完成 等待开奖", False, "[200,900][500,950]")
        + _dump_node("请勿离开直播间", False, "[200,1000][500,1050]")
    )


class FlakyDumpAdb(ScriptedAdb):
    """ScriptedAdb whose UI dump read fails on chosen reads.

    ``blank_reads`` holds the 1-based indices of ``cat`` reads that
    return "" -- modelling uiautomator failing inside a live room
    while the phone has in fact entered it.
    """

    def __init__(self, *args, blank_reads=(), **kwargs):
        super().__init__(*args, **kwargs)
        self.blank_reads = set(blank_reads)
        self._dump_reads = 0

    def shell(self, *args: str, timeout: float = 60.0) -> str:
        if args and args[0] == "cat":
            self._dump_reads += 1
            if self._dump_reads in self.blank_reads:
                return ""
        return super().shell(*args, timeout=timeout)


class SequencePngAdb(FakeAdb):
    """Screenshots return PNGs from a list, in order, then repeat
    the last. Models a badge appearing late (blank frames first,
    then a pink badge). shot_count records how many fresh
    screenshots were taken (each badge check must re-screenshot,
    never reuse an old frame)."""

    def __init__(self, pngs):
        super().__init__()
        self.pngs = list(pngs)
        self.shot_count = 0

    def screencap_png(self):
        self.shot_count += 1
        idx = min(self.shot_count - 1, len(self.pngs) - 1)
        return self.pngs[idx]


class BackSequenceAdb(DumpXmlAdb):
    """Back presses advance the dump through a sequence. Models a
    Back that first closes an overlay (dump stays a room) and only
    then exits to the list."""

    def __init__(self, xmls):
        super().__init__(xmls[0])
        self.xmls = list(xmls)
        self.idx = 0

    def keyevent(self, code: int) -> None:
        super().keyevent(code)
        if code == 4 and self.idx < len(self.xmls) - 1:
            self.idx += 1
            self.dump_xml = self.xmls[self.idx]


class EnterRoomTests(unittest.TestCase):
    """Avatar-circle entry (GPT-6 第二轮，第二阶段).

    The live list page exposes no room-name text nodes, so the room
    is found by OCR and entered via the avatar circle on the same
    row: left column x=60, right column x=430.
    """

    def _enter_runner(self, finds, avatar_tap_flips=True, boxes=None):
        from douyin_fudai_runner import DEVICE_PROFILES

        adb = ScriptedAdb(
            _list_xml(),
            _room_xml_not_done(),
            _room_xml_completed(),
            avatar_xy=(60, 620),
            button_xy=(360, 1350),
            avatar_tap_flips=avatar_tap_flips,
        )
        if boxes is None:
            # Default: one list-row box at the finds position.
            boxes = {
                name: [(name, x, y, 0.99)] for name, (x, y) in finds.items()
            }
        # Identity-gate text (top band) must name the target room.
        room0 = next(iter(finds), "刘媛媛")
        runner = Runner(
            adb=adb,
            ocr=FakeOcr(
                [f"正在直播 {room0}", f"{room0} 2275"], boxes=boxes
            ),
            ledger_path=Path("/tmp/test-ledger.md"),
            log=lambda *_: None,
            device_profile=DEVICE_PROFILES["redmi-k100"],
        )
        runner.ocr.finds = finds
        return runner

    def test_left_column_avatar_long_press(self):
        # 2026-12-10 Stage A：普通点按 3/3 失效，只用长按 300ms。
        runner = self._enter_runner({"刘媛媛": (140, 620)})
        with mock.patch("douyin_fudai_runner.time.sleep", lambda *_: None):
            self.assertTrue(runner.enter_room("刘媛媛"))
        self.assertEqual(runner.adb.taps, [])
        self.assertIn((60, 620, 60, 620, 300, 10.0), runner.adb.swipes)

    def test_right_column_avatar_long_press(self):
        runner = self._enter_runner({"彩虹夫妇": (500, 625)})
        runner.adb.avatar_xy = (430, 625)
        with mock.patch("douyin_fudai_runner.time.sleep", lambda *_: None):
            self.assertTrue(runner.enter_room("彩虹夫妇"))
        self.assertEqual(runner.adb.taps, [])
        self.assertIn((430, 625, 430, 625, 300, 10.0), runner.adb.swipes)

    def test_long_press_enters_even_when_tap_would_not_flip(self):
        # 普通点按不再尝试：即使 tap 不翻页，长按也能进房。
        runner = self._enter_runner(
            {"刘媛媛": (140, 620)}, avatar_tap_flips=False
        )
        with mock.patch("douyin_fudai_runner.time.sleep", lambda *_: None):
            self.assertTrue(runner.enter_room("刘媛媛"))
        self.assertEqual(runner.adb.taps, [])
        self.assertIn((60, 620, 60, 620, 300, 10.0), runner.adb.swipes)

    def test_room_not_on_list_scrolls_then_gives_up(self):
        runner = self._enter_runner({})
        with mock.patch("douyin_fudai_runner.time.sleep", lambda *_: None):
            self.assertFalse(runner.enter_room("刘媛媛"))
        self.assertEqual(runner.adb.taps, [])
        # Two scrolls across three views, then stop: never tap blindly.
        self.assertEqual(len(runner.adb.swipes), 2)
        self.assertEqual(runner.adb.swipes[0][:4], (360, 1200, 360, 700))

    def test_loading_wait_absorbs_transient_blank_read(self):
        """GPT-6 裁决 2026-12-10：确认读数漏报一次（UI dump 在直播间
        失败）是加载期常态，只等、不重 tap、不滑动、不退回列表；
        下一次读数确认进房后一次长按即成功。"""
        adb = FlakyDumpAdb(
            _list_xml(),
            _room_xml_not_done(),
            _room_xml_completed(),
            avatar_xy=(60, 620),
            button_xy=(360, 1350),
            blank_reads={3},  # 只漏掉长按后那一次确认读数
        )
        runner = Runner(
            adb=adb,
            ocr=FakeOcr(
                ["正在直播 刘媛媛", "刘媛媛 说点什么 发送", "刘媛媛 2275"],
                boxes={"刘媛媛": [("刘媛媛", 140, 620, 0.99)]},
            ),
            ledger_path=Path("/tmp/test-ledger.md"),
            log=lambda *_: None,
            device_profile=DEVICE_PROFILES["redmi-k100"],
        )
        runner.ocr.finds = {"刘媛媛": (140, 620)}
        with mock.patch("douyin_fudai_runner.time.sleep", lambda *_: None):
            self.assertTrue(runner.enter_room("刘媛媛"))
        self.assertEqual(runner.adb.taps, [])
        # 只一次头像长按：加载等待吸掉了漏报，不退回、不重 tap、不滑动。
        self.assertEqual(
            [s[:4] for s in runner.adb.swipes], [(60, 620, 60, 620)]
        )
        self.assertNotIn(4, runner.adb.keys)

    def test_ambiguous_name_row_refuses_to_tap(self):
        """GPT-6 裁决：识别不到唯一可信名行就不点。两个同样可信的
        名字行（横幅已排除）→ 不点按、不进房、只滑动换视图。"""
        boxes = {
            "刘媛媛": [
                ("刘媛媛", 140, 620, 0.99),
                ("刘媛媛", 500, 620, 0.99),
            ]
        }
        runner = self._enter_runner({"刘媛媛": (140, 620)}, boxes=boxes)
        with mock.patch("douyin_fudai_runner.time.sleep", lambda *_: None):
            self.assertFalse(runner.enter_room("刘媛媛"))
        self.assertEqual(runner.adb.taps, [])
        # 只滑动换视图，不点按：两次列表滑动。
        self.assertEqual(len(runner.adb.swipes), 2)
        self.assertEqual(runner.adb.swipes[0][:4], (360, 1200, 360, 700))

    def test_banner_only_refuses_to_tap(self):
        """只有横幅、没有名字行时不点按（17:30 闭环根因的反面）。"""
        boxes = {
            "彩虹夫妇": [
                ("彩虹夫妇&学而思年终收官大促", 370, 764, 0.90)
            ]
        }
        runner = self._enter_runner({"彩虹夫妇": (500, 625)}, boxes=boxes)
        runner.adb.avatar_xy = (430, 625)
        with mock.patch("douyin_fudai_runner.time.sleep", lambda *_: None):
            self.assertFalse(runner.enter_room("彩虹夫妇"))
        self.assertEqual(runner.adb.taps, [])
        self.assertEqual(len(runner.adb.swipes), 2)

    def test_wrong_room_identity_blocks_entry(self):
        """GPT-6 裁决：进房后身份核实是硬门禁。头像圈点到别家卡片
        （列表重排后坐标过期），房内顶部栏没有目标房名 → 安全
        退出、不开福袋、不记成功，进房返回 False。"""
        adb = ScriptedAdb(
            _list_xml(),
            _dump_xml(
                _dump_node("嘉之派", False, "[100,200][300,280]")
                + _dump_node("说点什么", False, "[100,1400][300,1450]")
            ),
            _room_xml_completed(),
            avatar_xy=(60, 620),
            button_xy=(360, 1350),
        )
        runner = Runner(
            adb=adb,
            ocr=FakeOcr(
                ["正在直播 刘媛媛", "嘉之派 2275"],
                boxes={"刘媛媛": [("刘媛媛", 140, 620, 0.99)]},
            ),
            ledger_path=Path("/tmp/test-ledger.md"),
            log=lambda *_: None,
            device_profile=DEVICE_PROFILES["redmi-k100"],
        )
        runner.ocr.finds = {"刘媛媛": (140, 620)}
        with mock.patch("douyin_fudai_runner.time.sleep", lambda *_: None):
            self.assertFalse(runner.enter_room("刘媛媛"))
        self.assertEqual(runner.adb.taps, [])
        # 一次长按进错房，随后一次返回键安全退出；绝无福袋点按。
        self.assertEqual(
            [s[:4] for s in runner.adb.swipes], [(60, 620, 60, 620)]
        )
        self.assertIn(4, runner.adb.keys)

    def test_unknown_identity_blocks_entry(self):
        """身份无法确认（房内读不到任何文字）也不许继续：安全退出。"""
        adb = ScriptedAdb(
            _list_xml(),
            _room_xml_not_done(),
            _room_xml_completed(),
            avatar_xy=(60, 620),
            button_xy=(360, 1350),
        )
        runner = Runner(
            adb=adb,
            ocr=FakeOcr(
                ["正在直播 刘媛媛", ""],
                boxes={"刘媛媛": [("刘媛媛", 140, 620, 0.99)]},
            ),
            ledger_path=Path("/tmp/test-ledger.md"),
            log=lambda *_: None,
            device_profile=DEVICE_PROFILES["redmi-k100"],
        )
        runner.ocr.finds = {"刘媛媛": (140, 620)}
        with mock.patch("douyin_fudai_runner.time.sleep", lambda *_: None):
            self.assertFalse(runner.enter_room("刘媛媛"))
        self.assertEqual(runner.adb.taps, [])
        # 身份无法确认就不碰手机：不退回、不滑动、不点按。
        self.assertEqual(runner.adb.keys, [])
        self.assertEqual(runner.adb.swipes, [(60, 620, 60, 620, 300, 10.0)])
        # 三次等待都重新读了页面（不复用旧状态），最终状态是候选房。
        self.assertEqual(len(runner.last_entry_checks), 3)
        self.assertEqual(runner.last_entry_state, "room_candidate")
        self.assertEqual(runner.last_identity_status, "unknown")

    def test_room_without_comment_box_confirmed_by_name(self):
        """GPT-6 裁决 2026-12-10（修复进房状态漏判）：房内无“说点什么”
        但有“本场点赞”时仍是房内，名字核实后确认进房。19:00 复测的
        漏判就是过度依赖评论区输入框。"""
        adb = ScriptedAdb(
            _list_xml(),
            _dump_xml(
                _dump_node("本场点赞", False, "[100,1400][300,1450]")
            ),
            _room_xml_completed(),
            avatar_xy=(60, 620),
            button_xy=(360, 1350),
        )
        runner = Runner(
            adb=adb,
            ocr=FakeOcr(
                ["正在直播 刘媛媛", "刘媛媛 2275"],
                boxes={"刘媛媛": [("刘媛媛", 140, 620, 0.99)]},
            ),
            ledger_path=Path("/tmp/test-ledger.md"),
            log=lambda *_: None,
            device_profile=DEVICE_PROFILES["redmi-k100"],
        )
        runner.ocr.finds = {"刘媛媛": (140, 620)}
        with mock.patch("douyin_fudai_runner.time.sleep", lambda *_: None):
            self.assertTrue(runner.enter_room("刘媛媛"))
        self.assertEqual(runner.last_entry_state, "room_confirmed")
        self.assertEqual(runner.last_identity_status, "match")

    def test_top_bar_name_confirms_room_without_any_markers(self):
        """19:00 复测的真实故障：dump 读不到、截图里没有评论区和点赞，
        只有顶部栏主播名——名字对上即确认进房，不判 LOADING 死等。"""
        adb = FlakyDumpAdb(
            _list_xml(),
            _room_xml_not_done(),
            _room_xml_completed(),
            avatar_xy=(60, 620),
            button_xy=(360, 1350),
            blank_reads={3},  # 长按后那一次确认读数漏掉
        )
        runner = Runner(
            adb=adb,
            ocr=FakeOcr(
                ["正在直播 刘媛媛", "刘媛媛 2275", "刘媛媛 2275"],
                boxes={"刘媛媛": [("刘媛媛", 140, 620, 0.99)]},
            ),
            ledger_path=Path("/tmp/test-ledger.md"),
            log=lambda *_: None,
            device_profile=DEVICE_PROFILES["redmi-k100"],
        )
        runner.ocr.finds = {"刘媛媛": (140, 620)}
        with mock.patch("douyin_fudai_runner.time.sleep", lambda *_: None):
            self.assertTrue(runner.enter_room("刘媛媛"))
        self.assertEqual(runner.adb.taps, [])
        self.assertEqual(
            [s[:4] for s in runner.adb.swipes], [(60, 620, 60, 620)]
        )
        self.assertEqual(runner.last_entry_state, "room_confirmed")
        self.assertEqual(runner.last_identity_status, "match")

    def test_entry_page_identity_recorded_separately(self):
        """GPT-6 裁决：物理状态、页面状态、身份状态分开记录。进错房时
        三者分别是：进房确认失败（entered False）、页面是房内、
        身份不符并记下实际房间名。"""
        adb = ScriptedAdb(
            _list_xml(),
            _dump_xml(
                _dump_node("嘉之派", False, "[100,200][300,280]")
                + _dump_node("说点什么", False, "[100,1400][300,1450]")
            ),
            _room_xml_completed(),
            avatar_xy=(60, 620),
            button_xy=(360, 1350),
        )
        runner = Runner(
            adb=adb,
            ocr=FakeOcr(
                ["正在直播 刘媛媛", "嘉之派 2275"],
                boxes={"刘媛媛": [("刘媛媛", 140, 620, 0.99)]},
            ),
            ledger_path=Path("/tmp/test-ledger.md"),
            log=lambda *_: None,
            device_profile=DEVICE_PROFILES["redmi-k100"],
        )
        runner.ocr.finds = {"刘媛媛": (140, 620)}
        with mock.patch("douyin_fudai_runner.time.sleep", lambda *_: None):
            self.assertFalse(runner.enter_room("刘媛媛"))
        self.assertEqual(runner.last_entry_state, "wrong_room")
        self.assertEqual(runner.last_page_state, "room")
        self.assertEqual(runner.last_identity_status, "mismatch")
        self.assertIn("嘉之派", runner.last_identity_actual or "")

    def test_unknown_page_state_stops_without_scrolling(self):
        """确认失败后房内/列表都无法判断时：停止进房，不盲目滑动。"""
        adb = FlakyDumpAdb(
            _list_xml(),
            _room_xml_not_done(),
            _room_xml_completed(),
            avatar_xy=(60, 620),
            button_xy=(360, 1350),
            blank_reads={3, 4, 5, 6, 7, 8, 9, 10, 11, 12},
        )
        runner = Runner(
            adb=adb,
            ocr=FakeOcr(["正在直播 刘媛媛", "", "", "", "", ""]),
            ledger_path=Path("/tmp/test-ledger.md"),
            log=lambda *_: None,
            device_profile=DEVICE_PROFILES["redmi-k100"],
        )
        runner.ocr.finds = {"刘媛媛": (140, 620)}
        with mock.patch("douyin_fudai_runner.time.sleep", lambda *_: None):
            self.assertFalse(runner.enter_room("刘媛媛"))
        self.assertEqual(runner.adb.taps, [])
        # 只有一次头像长按，绝无列表滑动。
        self.assertEqual(
            [s[:4] for s in runner.adb.swipes], [(60, 620, 60, 620)]
        )


class RunScriptedAdb(Adb):
    """Adb whose run() answers from a script, no real device.

    script maps an args tuple to (returncode, stdout bytes).
    """

    def __init__(self, script):
        super().__init__(adb_path="fake-adb")
        self.script = script
        self.calls = []

    def run(self, *args, timeout=60.0):
        self.calls.append(args)
        rc, out = self.script[args]
        return subprocess.CompletedProcess(args, rc, stdout=out, stderr=b"")


class ScreencapFallbackTests(unittest.TestCase):
    """2026-12-10 Stage A 复测：截图快路径 + exec-out 回退。

    快路径（adb shell screencap -p）真机 10 次 6.9–9.2 秒，
    旧路径 25.5–30.2 秒；快路径失败必须回退，绝不把旧截图
    当新截图用，两路都失败必须明确报错。
    """

    def test_fast_path_used_when_valid(self):
        png = _real_png()
        adb = RunScriptedAdb({
            ("shell", "screencap", "-p"): (0, png),
            ("exec-out", "screencap", "-p"): (0, b"stale"),
        })
        self.assertEqual(adb.screencap_png(), png)
        self.assertEqual(adb.calls, [("shell", "screencap", "-p")])

    def test_non_png_fast_output_falls_back_to_exec_out(self):
        fresh = _real_png()
        adb = RunScriptedAdb({
            ("shell", "screencap", "-p"): (0, b"not a png"),
            ("exec-out", "screencap", "-p"): (0, fresh),
        })
        # 返回的是回退路径新截的那张，不是快路径的坏数据。
        self.assertEqual(adb.screencap_png(), fresh)
        self.assertEqual(adb.calls, [
            ("shell", "screencap", "-p"),
            ("exec-out", "screencap", "-p"),
        ])

    def test_both_paths_failing_raises(self):
        from douyin_fudai_runner import AdbError

        adb = RunScriptedAdb({
            ("shell", "screencap", "-p"): (0, b"junk"),
            ("exec-out", "screencap", "-p"): (1, b""),
        })
        with self.assertRaises(AdbError):
            adb.screencap_png()


class ProcessRoomTests(unittest.TestCase):
    """Non-Mock run_round integration tests (GPT-6 第二轮 C).

    The real run_round() / process_room() / participate() /
    _record_participation() run end to end. Only the external
    ADB + OCR are controlled stand-ins (FakeAdb / FakeOcr), which
    GPT-6 explicitly allows as long as it is stated. No production
    function is mocked here.
    """

    def _runner(self, tmp, panel_text, verify_text="倒计时 03:30",
                completed=True, avatar_tap_flips=True, ledger_name="ledger.md"):
        from douyin_fudai_runner import DEVICE_PROFILES

        adb = ScriptedAdb(
            _list_xml(),
            _room_xml_not_done(),
            _room_xml_completed() if completed else None,
            avatar_xy=(60, 620),
            button_xy=(360, 1350),
            avatar_tap_flips=avatar_tap_flips,
        )
        # Text consumption order (positional FakeOcr): 1 列表截图、
        # 2 身份核实顶部栏、3 close_popups、4 开袋首拍、5 面板、
        # 6 二次核实、7 退出后列表确认。身份核实多消耗一次截图，
        # 面板与退出确认的文字须按此顺序排，否则面板读不到。
        ocr = FakeOcr(
            ["正在直播 刘媛媛", "刘媛媛 2275", "直播间", "直播间",
             panel_text, verify_text, "正在直播 刘媛媛"],
            finds={"刘媛媛": (140, 620)},
            boxes={"刘媛媛": [("刘媛媛", 140, 620, 0.99)]},
        )
        runner = Runner(
            adb=adb,
            ocr=ocr,
            ledger_path=Path(tmp) / ledger_name,
            log=lambda *_: None,
            device_profile=DEVICE_PROFILES["redmi-k100"],
        )
        return runner

    def test_success_writes_one_row_and_enters_once(self):
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            runner = self._runner(
                tmp, "超级福袋 iPhone 17 倒计时 04:00 任务 (1/2) 发送评论即可参与"
            )
            with mock.patch("douyin_fudai_runner.time.sleep", lambda *_: None):
                nxt = runner.run_round(["刘媛媛"])
            self.assertIsNotNone(nxt)
            rows = (Path(tmp) / "ledger.md").read_text(encoding="utf-8")
            self.assertEqual(rows.count("刘媛媛"), 1)
            self.assertIn("已参与，待查", rows)
            # GPT-6 裁决 2026-12-10：奖品名必须进结构化记录——台账行
            # 里是真实奖品名，不再是“见面板”。
            self.assertIn("iPhone 17", rows)
            self.assertNotIn("见面板", rows)
            # Single entry: one avatar long-press, one bag tap,
            # one comment tap.
            self.assertEqual(runner.adb.taps, [(50, 350), (360, 1350)])
            self.assertIn((60, 620, 60, 620, 300, 10.0), runner.adb.swipes)
            self.assertEqual(runner.adb.keys, [4])

    def test_three_confirmed_failures_record_once(self):
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            runner = self._runner(
                tmp, "超级福袋 iPhone 17 倒计时 04:00 任务 (1/2) 发送评论即可参与",
                completed=False,
            )
            with mock.patch("douyin_fudai_runner.time.sleep", lambda *_: None):
                runner.run_round(["刘媛媛"])
            rows = (Path(tmp) / "ledger.md").read_text(encoding="utf-8")
            self.assertEqual(rows.count("刘媛媛"), 1)
            self.assertIn("未确认参加", rows)
            self.assertIn("否", rows)
            comment_taps = [t for t in runner.adb.taps if t == (360, 1350)]
            self.assertEqual(len(comment_taps), 3)
            self.assertEqual(runner.adb.keys, [4])

    def test_non_target_prize_skips_without_participating(self):
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            runner = self._runner(tmp, "超级福袋 平板电脑 倒计时 04:00")
            with mock.patch("douyin_fudai_runner.time.sleep", lambda *_: None):
                nxt = runner.run_round(["刘媛媛"])
            self.assertIsNone(nxt)
            self.assertFalse((Path(tmp) / "ledger.md").exists())
            self.assertIn("刘媛媛", runner.session_skipped_rooms)
            self.assertEqual(runner.adb.taps, [(50, 350)])
            self.assertIn((60, 620, 60, 620, 300, 10.0), runner.adb.swipes)
            self.assertEqual(runner.adb.keys, [4])

    def test_not_due_round_is_left_for_the_schedule(self):
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            runner = self._runner(tmp, "超级福袋 iPhone 17 倒计时 06:00")
            with mock.patch("douyin_fudai_runner.time.sleep", lambda *_: None):
                nxt = runner.run_round(["刘媛媛"])
            self.assertIsNotNone(nxt)
            self.assertFalse((Path(tmp) / "ledger.md").exists())
            self.assertEqual(runner.adb.taps, [(50, 350)])
            self.assertIn((60, 620, 60, 620, 300, 10.0), runner.adb.swipes)

    def test_already_participated_panel_is_not_recorded_twice(self):
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            from douyin_fudai_runner import DEVICE_PROFILES

            adb = ScriptedAdb(
                _list_xml(),
                _room_xml_completed(),
                _room_xml_completed(),
                avatar_xy=(60, 620),
                button_xy=(360, 1350),
            )
            # Text consumption order: 1 列表、2 身份核实顶部栏
            # （须含房间名）、3 close_popups、4 开袋首拍、5 面板、
            # 6 二次核实、7 退出后列表确认。
            ocr = FakeOcr(
                ["正在直播 刘媛媛", "刘媛媛 说点什么 发送", "直播间", "直播间",
                 "超级福袋 iPhone 17 倒计时 04:00", "倒计时 03:30",
                 "正在直播 刘媛媛"],
                finds={"刘媛媛": (140, 620)},
                boxes={"刘媛媛": [("刘媛媛", 140, 620, 0.99)]},
            )
            runner = Runner(
                adb=adb,
                ocr=ocr,
                ledger_path=Path(tmp) / "ledger.md",
                log=lambda *_: None,
                device_profile=DEVICE_PROFILES["redmi-k100"],
            )
            with mock.patch("douyin_fudai_runner.time.sleep", lambda *_: None):
                runner.run_round(["刘媛媛"])
            self.assertFalse((Path(tmp) / "ledger.md").exists())
            self.assertNotIn((360, 1350), runner.adb.taps)

    def test_partial_success_panel_is_not_counted(self):
        import tempfile

        # 完成面板只有“任务已完成 等待开奖”，没有“请勿离开直播间”：
        # GPT-6 闭环验收要求两项同时出现才算参加成功。
        partial_completed = _dump_xml(
            _dump_node("任务已完成 等待开奖", False, "[200,900][500,950]")
        )
        with tempfile.TemporaryDirectory() as tmp:
            runner = self._runner(
                tmp, "超级福袋 iPhone 17 倒计时 04:00 任务 (1/2) 发送评论即可参与"
            )
            runner.adb.completed_xml = partial_completed
            with mock.patch("douyin_fudai_runner.time.sleep", lambda *_: None):
                runner.run_round(["刘媛媛"])
            rows = (Path(tmp) / "ledger.md").read_text(encoding="utf-8")
            self.assertIn("未确认参加", rows)
            self.assertNotIn("已参与，待查", rows)
            self.assertIn("请勿离开直播间", runner.last_comment_abandon_reason)
            # 只点了一次一键评论（点后复核不全就不再点、不记成功）。
            comment_taps = [t for t in runner.adb.taps if t == (360, 1350)]
            self.assertEqual(len(comment_taps), 1)


class StrictSuccessTests(unittest.TestCase):
    """GPT-6 闭环验收：参加成功必须同时识别到“任务已完成 等待开奖”
    和“请勿离开直播间”；只有一项不算成功。"""

    def test_both_markers_required(self):
        from douyin_fudai_runner import Runner

        self.assertTrue(
            Runner._panel_confirms_success(
                "任务已完成 等待开奖\n请勿离开直播间，否则会失去抽奖资格哦"
            )
        )
        self.assertFalse(
            Runner._panel_confirms_success("任务已完成 等待开奖")
        )
        self.assertFalse(Runner._panel_confirms_success("请勿离开直播间"))
        self.assertFalse(Runner._panel_confirms_success("已参与"))
        self.assertFalse(Runner._panel_confirms_success(""))


class LedgerFailureTests(unittest.TestCase):
    """append_participation() restored (GPT-6 第二轮，第一阶段).

    The real method runs against a real ledger file. No test here
    mocks append_participation() or _record_participation().
    """

    def _item(self):
        from statistics_core import ScheduleItem, assess

        assessment = assess(
            Observation("刘媛媛", NOW, ocr_text="iPhone 17 福袋 02:00")
        )
        return ScheduleItem(
            room="刘媛媛",
            opening_at=assessment.opening_at,
            return_at=NOW,
            lead_seconds=0.0,
            idle_seconds=0.0,
            assessment=assessment,
        )

    def test_append_participation_writes_real_row(self):
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            runner = make_runner(FakeOcr([]), ledger=str(Path(tmp) / "ledger.md"))
            runner.append_participation(self._item(), NOW, "已参与，待查")
            text = (Path(tmp) / "ledger.md").read_text(encoding="utf-8")
            self.assertIn("刘媛媛", text)
            self.assertIn("已参与，待查", text)
            self.assertIn("开奖", text)

    def test_append_participation_dry_run_writes_nothing(self):
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            ledger = Path(tmp) / "ledger.md"
            runner = make_runner(FakeOcr([]), ledger=str(ledger))
            runner.dry_run = True
            logs = []
            runner.log = lambda msg: logs.append(msg)
            runner.append_participation(self._item(), NOW, "已参与，待查")
            self.assertFalse(ledger.exists())
            self.assertTrue(any("[dry-run]" in m for m in logs))

    def test_record_participation_duplicate_writes_with_diagnostic(self):
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            logs = []
            runner = make_runner(FakeOcr([]), ledger=str(Path(tmp) / "ledger.md"))
            runner.log = lambda msg: logs.append(msg)
            item = self._item()
            self.assertTrue(runner._record_participation(item, NOW, "已参与，待查"))
            # GPT-6 第三轮：同房同开奖去重取消拦截、只留诊断——第二
            # 次仍写入（失败首试后成功重试的记录不能丢），只记一条诊断。
            self.assertTrue(runner._record_participation(item, NOW, "已参与，待查"))
            text = (Path(tmp) / "ledger.md").read_text(encoding="utf-8")
            self.assertEqual(text.count("刘媛媛"), 2)
            self.assertTrue(any("重复记账诊断" in m for m in logs))

    def test_record_participation_ledger_failure_falls_back(self):
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            ledger_dir = Path(tmp) / "ledger-dir"
            ledger_dir.mkdir()
            logs = []
            runner = make_runner(FakeOcr([]), ledger=str(ledger_dir))
            runner.log = lambda msg: logs.append(msg)
            ok = runner._record_participation(self._item(), NOW, "已参与，待查")
            self.assertFalse(ok)
            self.assertTrue(any("记账失败" in m for m in logs))
            # 写盘失败不得静默吞：失败记进 ledger_errors，待 run_round 汇总。
            self.assertTrue(runner.ledger_errors)
            fallback = Path(str(ledger_dir) + ".failed.log")
            self.assertTrue(fallback.exists())
            self.assertIn("刘媛媛", fallback.read_text(encoding="utf-8"))

    def test_run_round_survives_ledger_failure(self):
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            ledger_dir = Path(tmp) / "ledger-dir"
            ledger_dir.mkdir()
            runner = ProcessRoomTests()._runner(
                tmp, "超级福袋 iPhone 17 倒计时 04:00 任务 (1/2) 发送评论即可参与",
                ledger_name="ledger-dir",
            )
            with mock.patch("douyin_fudai_runner.time.sleep", lambda *_: None):
                nxt = runner.run_round(["刘媛媛"])
            # The old crash (AttributeError) is gone: the round
            # returns the next opening instead of killing the loop.
            self.assertIsNotNone(nxt)
            fallback = Path(tmp) / "ledger-dir.failed.log"
            self.assertTrue(fallback.exists())
            self.assertIn("已参与，待查", fallback.read_text(encoding="utf-8"))


class SegmentSkipTests(unittest.TestCase):
    """Per-segment skip list (user 2026-12-10 10:07)."""

    def test_skip_clears_on_new_segment(self):
        runner = make_runner(FakeOcr([]))
        runner.session_skipped_rooms = {"刘媛媛"}
        runner.skip_segment_key = "day-2026-12-07"
        runner._refresh_segment_skip(datetime(2026, 12, 7, 10, 0))
        self.assertEqual(runner.session_skipped_rooms, {"刘媛媛"})
        runner._refresh_segment_skip(datetime(2026, 12, 7, 16, 0))
        self.assertEqual(runner.session_skipped_rooms, set())

    def test_night_segment_spans_midnight(self):
        runner = make_runner(FakeOcr([]))
        self.assertEqual(
            runner._segment_key(datetime(2026, 12, 7, 21, 0)), "night-2026-12-07"
        )
        self.assertEqual(
            runner._segment_key(datetime(2026, 12, 8, 1, 0)), "night-2026-12-07"
        )
        self.assertEqual(
            runner._segment_key(datetime(2026, 12, 8, 8, 0)), "day-2026-12-08"
        )
        self.assertEqual(
            runner._segment_key(datetime(2026, 12, 8, 2, 0)), "off-2026-12-08-02"
        )

    def test_include_other_phones_bypasses_segment_skip(self):
        runner = make_runner(FakeOcr([]))
        runner.session_skipped_rooms = {"琦儿"}
        runner.skip_segment_key = runner._segment_key(datetime.now())
        called = []
        runner.process_room = lambda room: (called.append(room) or None)
        runner.include_other_phones = True
        runner.scan_follow_list(["琦儿"])
        self.assertEqual(called, ["琦儿"])
        runner.include_other_phones = False
        called.clear()
        runner.scan_follow_list(["琦儿"])
        self.assertEqual(called, [])


class CheckResultsModeTests(unittest.TestCase):
    """--check-results wires check_result() into the 03:00 flow."""

    def test_check_results_mode_calls_check_result_not_run_round(self):
        from douyin_fudai_runner import main

        with (
            mock.patch("douyin_fudai_runner.Adb") as mock_adb,
            mock.patch("douyin_fudai_runner.RapidOcr"),
            mock.patch("douyin_fudai_runner.Runner") as mock_runner_cls,
        ):
            mock_adb.return_value.devices.return_value = (
                "List of devices attached\nfake-device\tdevice\n"
            )
            mock_runner_cls.return_value.check_result.return_value = "not_won"
            rc = main([
                "--rooms", "琦儿", "--allow-run", "--once", "--check-results",
            ])
        self.assertEqual(rc, 0)
        mock_runner_cls.return_value.check_result.assert_called_once()
        mock_runner_cls.return_value.run_round.assert_not_called()


def _coupon_xml(with_close=True):
    nodes = (
        _dump_node("抖音支付", False, "[300,600][420,650]")
        + _dump_node("0.01元得10.08元无门槛券", False, "[100,700][620,780]")
        + _dump_node("开心收下", True, "[200,1300][520,1400]")
    )
    if with_close:
        nodes += _dump_node("关闭", True, "[319,697][399,777]")
    return _dump_xml(nodes)


def _badge_test_png(kind):
    """Synthetic 720x1560 frame: pink gift patch, orange ticket, or blank."""
    import io

    from PIL import Image

    img = Image.new("RGB", (720, 1560), "white")
    if kind == "pink-left":
        colour, box = (255, 90, 200), (30, 300, 80, 360)
    elif kind == "pink-right":
        colour, box = (255, 90, 200), (110, 300, 160, 360)
    elif kind == "orange-left":
        colour, box = (255, 150, 40), (30, 300, 80, 360)
    else:
        colour, box = None, None
    if colour is not None:
        for x in range(box[0], box[2] + 1):
            for y in range(box[1], box[3] + 1):
                img.putpixel((x, y), colour)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


class LeaveRoomTests(unittest.TestCase):
    """leave_room() 正向确认（2026-12-10 复测：空 dump 假确认）。

    旧逻辑“dump 里无说点什么/发送即判退出”在 dump 为空时返回
    True，实机已证实仍在房内。新逻辑：空读数一律判 unknown、
    返回 False；只有识别到直播列表页正向特征才返回 True。
    """

    def _runner(self, adb, ocr_texts):
        return Runner(
            adb=adb,
            ocr=FakeOcr(ocr_texts),
            ledger_path=Path("/tmp/test-ledger.md"),
            log=lambda *_: None,
        )

    def test_empty_dump_and_empty_ocr_is_not_exit(self):
        adb = FlakyDumpAdb(
            _list_xml(), _room_xml_not_done(), blank_reads={1, 2, 3}
        )
        adb.dump_xml = _room_xml_not_done()
        runner = self._runner(adb, [""])
        with mock.patch("douyin_fudai_runner.time.sleep", lambda *_: None):
            self.assertFalse(runner.leave_room())
        # 页面状态无法判断：一次返回键也不应按。
        self.assertEqual(adb.keys, [])
        self.assertEqual(adb.taps, [])
        # GPT-6 裁决 2026-12-11：空 dump/截图绝不算退出成功，
        # 记 EXIT_UNKNOWN；有限复查（3 次）后明确停止，不无限等。
        self.assertEqual(runner.last_exit_state, "EXIT_UNKNOWN")
        self.assertEqual(adb._dump_reads, 3)

    def test_room_then_list_returns_true(self):
        adb = ScriptedAdb(_list_xml(), _room_xml_not_done())
        adb.dump_xml = _room_xml_not_done()
        # dump-first：第一次分类由 dump 判定为房内，不耗截图；
        # 退回列表后那次分类才截图，OCR 只需给列表文本。
        runner = self._runner(
            adb,
            ["正在直播\n暂时没有更多了\n卖货\n卖货"],
        )
        with mock.patch("douyin_fudai_runner.time.sleep", lambda *_: None):
            self.assertTrue(runner.leave_room())
        self.assertEqual(adb.keys, [4])
        # GPT-6 裁决 2026-12-11：只有确认回到列表页才算 EXIT_VERIFIED。
        self.assertEqual(runner.last_exit_state, "EXIT_VERIFIED")

    def test_back_closing_overlay_is_not_recorded_as_exit(self):
        """GPT-6 裁决 2026-12-11：返回键可能先关掉购物车而不是退房，
        所以每次按返回后都要重新判断页面状态。第一次返回关掉遮挡层
        （仍在房内），第二次返回才退到列表页——只有确认回到列表页
        才记 EXIT_VERIFIED，第一次返回绝不能误记为退出。"""
        adb = BackSequenceAdb(
            [_room_xml_not_done(), _room_xml_not_done(), _list_xml()]
        )
        runner = self._runner(
            adb,
            ["正在直播\n暂时没有更多了\n卖货\n卖货"],
        )
        with mock.patch("douyin_fudai_runner.time.sleep", lambda *_: None):
            self.assertTrue(runner.leave_room())
        # 两次返回：第一次关遮挡层，第二次退房；退出只在列表确认后。
        self.assertEqual(adb.keys, [4, 4])
        self.assertEqual(runner.last_exit_state, "EXIT_VERIFIED")

    def test_transient_blank_recovers_then_exits(self):
        """GPT-6 裁决 2026-12-11：退出时页面暂时无法读取不是失败，
        等一等再重新截图复查（过渡期的短暂空白会过去），复查到房内
        再按返回，确认回到列表页才算退出成功。"""
        adb = FlakyDumpAdb(
            _list_xml(), _room_xml_not_done(), blank_reads={1}
        )
        adb.dump_xml = _room_xml_not_done()
        runner = self._runner(
            adb,
            ["", "正在直播\n暂时没有更多了\n卖货\n卖货"],
        )
        with mock.patch("douyin_fudai_runner.time.sleep", lambda *_: None):
            self.assertTrue(runner.leave_room())
        self.assertEqual(adb.keys, [4])
        self.assertEqual(runner.last_exit_state, "EXIT_VERIFIED")

    def test_coupon_popup_is_not_list_and_closes_via_dump_node(self):
        adb = ScriptedAdb(
            _coupon_xml(),
            _room_xml_not_done(),
            _list_xml(),
            button_xy=(359, 737),
        )
        # dump-first：第一次分类由 dump 判定为券弹窗，不耗截图；
        # 关弹窗后那次分类才截图，OCR 只需给列表文本。
        runner = self._runner(
            adb,
            ["正在直播\n暂时没有更多了"],
        )
        with mock.patch("douyin_fudai_runner.time.sleep", lambda *_: None):
            self.assertTrue(runner.leave_room())
        # 只点了 dump 里的“关闭”节点，没点“开心收下”，没按返回键。
        self.assertEqual(adb.taps, [(359, 737)])
        self.assertEqual(adb.keys, [])

    def test_coupon_popup_without_close_node_stops(self):
        adb = DumpXmlAdb(_coupon_xml(with_close=False))
        runner = self._runner(
            adb, ["抖音支付\n0.01元得10.08元无门槛券\n开心收下"]
        )
        with mock.patch("douyin_fudai_runner.time.sleep", lambda *_: None):
            self.assertFalse(runner.leave_room())
        self.assertEqual(adb.taps, [])
        self.assertEqual(adb.keys, [])


class BadgeSideTests(unittest.TestCase):
    """find_badge_side()：粉色礼物徽章 vs 橙色优惠券（OCR 无法区分）。

    实测依据（2026-12-10，4 张房内截图）：有徽章时粉像素约 321、
    橙黄 ≤85；只有券时橙黄约 2000、粉 ≤85。
    """

    def test_pink_left_is_badge(self):
        self.assertEqual(find_badge_side(_badge_test_png("pink-left")), "left")

    def test_pink_right_is_badge(self):
        self.assertEqual(find_badge_side(_badge_test_png("pink-right")), "right")

    def test_orange_ticket_is_not_badge(self):
        self.assertEqual(find_badge_side(_badge_test_png("orange-left")), "")

    def test_blank_frame_is_not_badge(self):
        self.assertEqual(find_badge_side(_badge_test_png("blank")), "")

    def test_real_frames_agree_with_recorded_evidence(self):
        import os

        # 2026-12-10 修正：复测记录曾写“两轮房内均无福袋”，实为误判。
        # r1-02 右侧确有粉色礼物徽章（倒计时 08:27），左侧是优惠券；
        # 复测先点了左侧 (50,350) 才打开券弹窗，右徽章从未被点。
        # r3-02 两侧均无徽章。检测器在 5 张实机截图上全部判对。
        cases = [
            ("shots/stage-a-20261210-1317/a1-r1-02-in-room.png", "left"),
            ("shots/stage-a-20261210-1317/b3-02-in-room.png", "right"),
            ("shots/stage-a-20261210-retest/r1-02-in-room.png", "right"),
            ("shots/stage-a-20261210-retest/r3-02-in-room.png", ""),
        ]
        if not all(os.path.exists(p) for p, _ in cases):
            self.skipTest("real stage-A frames not present")
        for path, expected in cases:
            with open(path, "rb") as fh:
                self.assertEqual(find_badge_side(fh.read()), expected, path)


class OpenBagPanelNoBadgeTests(unittest.TestCase):
    """无徽章时不点徽章坐标（2026-12-10 复测：盲点开了券弹窗）。"""

    def test_no_badge_never_taps_bag_coordinates(self):
        adb = FakeAdb()
        runner = Runner(
            adb=adb,
            ocr=FakeOcr([""]),
            ledger_path=Path("/tmp/test-ledger.md"),
            log=lambda *_: None,
        )
        with mock.patch("douyin_fudai_runner.time.sleep", lambda *_: None):
            self.assertIsNone(runner.open_bag_panel("广东夫妇"))
        for coord in [(50, 350), (130, 350)]:
            self.assertNotIn(coord, adb.taps)


class ConfigPrecheckTests(unittest.TestCase):
    """启动前配置完整性检查（GPT-6 裁决 2026-12-12：批准修复配置
    缺键和启动前校验）。必需字段缺失、类型错误、坐标格式错误、
    无效值都必须在启动抖音、执行任何 ADB 手机操作之前被拦住，
    报错包含配置名、字段名和原因；不回退到其他设备配置、不静默
    默认值。2026-12-12 19:00 华为复测就是缺键中途崩溃：mate20pro
    缺 live_list_avatar_x 等三个进房键，enter_room() 进房阶段才
    发现、抛 KeyError。"""

    def _complete_profile(self):
        return {
            "screen": (720, 1560),
            "density": 292,
            "calibrated": True,
            "bag_icon_candidates": [(50, 350), (130, 350)],
            "cart_tap": (410, 1405),
            "live_list_avatar_x": (60, 430),
            "live_list_avatar_column_split_x": 360,
            "live_list_scroll": (360, 1200, 360, 700),
        }

    def test_complete_profile_passes(self):
        self.assertEqual(
            validate_device_profile(self._complete_profile(), "test"), []
        )
        # 红米正式配置是完整的，必须通过预检。
        self.assertEqual(
            validate_device_profile(DEVICE_PROFILES["redmi-k100"], "redmi-k100"),
            [],
        )

    def test_missing_entry_keys_are_reported(self):
        # 2026-12-12 华为复测崩溃的真实形状：缺三个进房键。
        profile = self._complete_profile()
        for key in (
            "live_list_avatar_x",
            "live_list_avatar_column_split_x",
            "live_list_scroll",
        ):
            del profile[key]
        errors = validate_device_profile(profile, "mate20pro")
        self.assertEqual(len(errors), 3)
        joined = "\n".join(errors)
        for key in (
            "live_list_avatar_x",
            "live_list_avatar_column_split_x",
            "live_list_scroll",
        ):
            self.assertIn(key, joined)
        self.assertIn("mate20pro", joined)

    def test_missing_field_is_reported(self):
        profile = self._complete_profile()
        del profile["cart_tap"]
        errors = validate_device_profile(profile, "test")
        self.assertEqual(len(errors), 1)
        self.assertIn("cart_tap", errors[0])

    def test_type_error_is_reported(self):
        profile = self._complete_profile()
        profile["density"] = "292"
        profile["cart_tap"] = "410,1405"
        errors = validate_device_profile(profile, "test")
        joined = "\n".join(errors)
        self.assertIn("density", joined)
        self.assertIn("cart_tap", joined)

    def test_format_error_is_reported(self):
        profile = self._complete_profile()
        profile["live_list_scroll"] = (360, 1200, 360)
        profile["live_list_avatar_x"] = (430, 60)
        profile["bag_icon_candidates"] = []
        errors = validate_device_profile(profile, "test")
        joined = "\n".join(errors)
        self.assertIn("live_list_scroll", joined)
        self.assertIn("live_list_avatar_x", joined)
        self.assertIn("bag_icon_candidates", joined)

    def test_invalid_value_is_reported(self):
        profile = self._complete_profile()
        profile["cart_tap"] = (720, 1405)  # x 超出 720 宽屏幕
        profile["calibrated"] = False
        errors = validate_device_profile(profile, "test")
        joined = "\n".join(errors)
        self.assertIn("cart_tap", joined)
        self.assertIn("calibrated", joined)

    def test_main_precheck_failure_never_touches_phone(self):
        # 预检失败时，抖音启动和所有 ADB 手机操作均未发生：
        # Adb 对象根本不创建。
        from douyin_fudai_runner import main

        incomplete = self._complete_profile()
        del incomplete["live_list_avatar_x"]
        with (
            mock.patch.dict(DEVICE_PROFILES, {"test-incomplete": incomplete}),
            mock.patch("douyin_fudai_runner.Adb") as mock_adb,
        ):
            rc = main([
                "--rooms", "琦儿", "--allow-run", "--once",
                "--device-profile", "test-incomplete",
            ])
        self.assertEqual(rc, 2)
        mock_adb.assert_not_called()


class AdbOfflineGateTests(unittest.TestCase):
    """ADB 离线门禁（GPT-6 裁决 2026-12-11：批准切换华为执行设备，
    修复 ADB 门禁）。逐行解析 adb devices，精确匹配目标 serial，
    状态严格等于 device 才放行；不存在、offline、unauthorized、
    输出为空、服务端瞬时掉线一律 fail closed。2026-12-11 19:20
    复测崩溃的根因就是子串判断：华为那行的 "device" 让 offline
    的红米被误放行。"""

    _HUAWEI_ON = (
        "List of devices attached\n"
        "127.0.0.1:15559\tdevice\n"
        "127.0.0.1:15560\toffline\n"
    )
    _REDMI_ON = (
        "List of devices attached\n"
        "127.0.0.1:15559\toffline\n"
        "127.0.0.1:15560\tdevice\n"
    )

    def test_huawei_device_redmi_offline(self):
        self.assertTrue(is_device_online(self._HUAWEI_ON, "127.0.0.1:15559"))
        self.assertFalse(is_device_online(self._HUAWEI_ON, "127.0.0.1:15560"))
        self.assertEqual(device_state(self._HUAWEI_ON, "127.0.0.1:15560"), "offline")

    def test_redmi_device_huawei_offline(self):
        self.assertTrue(is_device_online(self._REDMI_ON, "127.0.0.1:15560"))
        self.assertFalse(is_device_online(self._REDMI_ON, "127.0.0.1:15559"))
        self.assertEqual(device_state(self._REDMI_ON, "127.0.0.1:15559"), "offline")

    def test_target_absent_is_rejected(self):
        out = "List of devices attached\n127.0.0.1:15559\tdevice\n"
        self.assertIsNone(device_state(out, "127.0.0.1:15560"))
        self.assertFalse(is_device_online(out, "127.0.0.1:15560"))

    def test_target_unauthorized_is_rejected(self):
        out = "List of devices attached\n127.0.0.1:15559\tunauthorized\n"
        self.assertEqual(device_state(out, "127.0.0.1:15559"), "unauthorized")
        self.assertFalse(is_device_online(out, "127.0.0.1:15559"))

    def test_empty_output_is_rejected(self):
        self.assertIsNone(device_state("", "127.0.0.1:15559"))
        self.assertFalse(is_device_online("", "127.0.0.1:15559"))
        self.assertEqual(device_serials(""), [])

    def test_multiple_devices_judged_by_serial_only(self):
        out = (
            "List of devices attached\n"
            "127.0.0.1:15559\tdevice\n"
            "127.0.0.1:15560\tdevice\n"
        )
        self.assertTrue(is_device_online(out, "127.0.0.1:15559"))
        self.assertTrue(is_device_online(out, "127.0.0.1:15560"))
        self.assertEqual(
            device_serials(out),
            ["127.0.0.1:15559", "127.0.0.1:15560"],
        )

    def test_adb_server_transient_failure_is_rejected(self):
        # 2026-12-11 19:14:41 实测：adb devices 返回空列表，
        # 2 分钟后自行恢复。空列表、daemon 报错都不得放行。
        self.assertFalse(is_device_online("List of devices attached\n\n", "127.0.0.1:15559"))
        self.assertFalse(
            is_device_online(
                "adb: failed to check server version: cannot connect to daemon\n",
                "127.0.0.1:15559",
            )
        )


class BadgeRecognitionTests(unittest.TestCase):
    """GPT-6 裁决 2026-12-11（福袋徽章漏判与退出状态恢复）：徽章
    识别与购物车遮挡处理。徽章出现时间不固定，购物车兜底打开后
    必须关掉再复查，仍无法确认记 UNKNOWN、不参加。"""

    def _runner(self, adb, ocr_texts):
        return Runner(
            adb=adb,
            ocr=FakeOcr(ocr_texts),
            ledger_path=Path("/tmp/test-ledger.md"),
            log=lambda *_: None,
        )

    def test_delayed_badge_recognised_on_fresh_screenshot(self):
        """徽章延迟出现：前几次检查无徽章，后一次重新截图认出，
        点开面板。每次检查都重新截图（不复用旧结果）。"""
        adb = SequencePngAdb(
            [
                _badge_test_png("blank"),
                _badge_test_png("blank"),
                _badge_test_png("blank"),
                _badge_test_png("pink-left"),
            ]
        )
        runner = self._runner(adb, ["", "福袋 05:35 后开奖"])
        with mock.patch("douyin_fudai_runner.time.sleep", lambda *_: None):
            text = runner.open_bag_panel("广东夫妇")
        self.assertIsNotNone(text)
        self.assertIn("福袋", text)
        self.assertIn((50, 350), adb.taps)
        self.assertGreaterEqual(adb.shot_count, 3)

    def test_cart_fallback_closes_cart_and_badge_rechecked(self):
        """购物车兜底跑过之后必须关掉购物车，再重新检查徽章：
        购物车点按（410,1405）先于徽章点按（50,350），且关购物车
        时只按一次返回。"""
        adb = SequencePngAdb(
            [
                _badge_test_png("blank"),
                _badge_test_png("blank"),
                _badge_test_png("blank"),
                _badge_test_png("pink-left"),
            ]
        )
        runner = self._runner(adb, ["", "福袋 05:35 后开奖"])
        with mock.patch("douyin_fudai_runner.time.sleep", lambda *_: None):
            self.assertIsNotNone(runner.open_bag_panel("广东夫妇"))
        self.assertIn((410, 1405), adb.taps)
        self.assertIn((50, 350), adb.taps)
        self.assertLess(
            adb.taps.index((410, 1405)), adb.taps.index((50, 350))
        )
        # 关购物车只按一次返回（不在未知页面上盲目连按）。
        self.assertEqual(adb.keys.count(4), 1)

    def test_coupon_only_never_counts_as_bag(self):
        """只有橙色优惠券、没有粉色徽章时：不点徽章坐标，购物车
        兜底也找不到袋子，最终返回 None（UNKNOWN），不参加。"""
        adb = SequencePngAdb([_badge_test_png("orange-left")])
        runner = self._runner(adb, [""])
        with mock.patch("douyin_fudai_runner.time.sleep", lambda *_: None):
            self.assertIsNone(runner.open_bag_panel("广东夫妇"))
        for coord in [(50, 350), (130, 350)]:
            self.assertNotIn(coord, adb.taps)

    def test_unknown_badge_blocks_participation(self):
        """徽章无法确认（UNKNOWN）时 process_room 不参加、不记账：
        进房一次、面板 None、返回 None，台账不建文件、评论按钮
        一次也不点。"""
        import tempfile

        from douyin_fudai_runner import DEVICE_PROFILES

        class BlankPngScriptedAdb(ScriptedAdb):
            def screencap_png(self):
                return _badge_test_png("blank")

        with tempfile.TemporaryDirectory() as tmp:
            adb = BlankPngScriptedAdb(
                _list_xml(),
                _room_xml_not_done(),
                _room_xml_completed(),
                avatar_xy=(60, 620),
                button_xy=(360, 1350),
            )
            runner = Runner(
                adb=adb,
                ocr=FakeOcr(
                    ["正在直播 刘媛媛", "刘媛媛 2275", "直播间", "直播间",
                     "福袋 05:35 后开奖", "倒计时 03:30",
                     "正在直播 刘媛媛"],
                    finds={"刘媛媛": (140, 620)},
                    boxes={"刘媛媛": [("刘媛媛", 140, 620, 0.99)]},
                ),
                ledger_path=Path(tmp) / "ledger.md",
                log=lambda *_: None,
                device_profile=DEVICE_PROFILES["redmi-k100"],
            )
            with mock.patch(
                "douyin_fudai_runner.time.sleep", lambda *_: None
            ):
                self.assertIsNone(runner.process_room("刘媛媛"))
            self.assertFalse((Path(tmp) / "ledger.md").exists())
            # 评论按钮（360,1350）一次也没点：没有参加。
            self.assertNotIn((360, 1350), adb.taps)


if __name__ == "__main__":
    unittest.main()
