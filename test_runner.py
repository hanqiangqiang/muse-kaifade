"""Tests for douyin_fudai_runner.py.

The live loop (ADB + OCR + Douyin) cannot run in CI, so tests use a
fake ADB backend and a scripted OCR backend. They cover the rules that
must never regress: eligibility, no manual typing, gap handling,
countdown parsing, and ledger row format.
"""

import os
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock

from douyin_fudai_runner import (
    Adb,
    Runner,
    check_eligible,
    gap_action,
    is_eligible_prize,
    parse_participants,
    participation_row,
)
from statistics_core import Decision, Observation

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
    """Scripted OCR: texts cycle per screenshot, find() answers by needle."""

    def __init__(self, texts, finds=None):
        self.texts = list(texts)
        self.finds = finds or {}
        self.calls = 0

    def text(self, png: bytes) -> str:
        self.calls += 1
        if self.calls <= len(self.texts):
            return self.texts[self.calls - 1]
        return self.texts[-1]

    def find(self, png: bytes, needle: str):
        return self.finds.get(needle)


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

    def test_redmi_and_xiaomi_eligible_by_default(self):
        # Prize scope (user 2026-12-08 17:18): any phone is drawn.
        # The 2-hour Xiaomi/Redmi temporary authorization is abolished.
        self.assertTrue(is_eligible_prize("一等奖 红米 14C"))
        self.assertTrue(is_eligible_prize("一等奖 小米 15"))
        self.assertFalse(is_eligible_prize("REDMI Pad"))

    def test_other_prizes_not_eligible(self):
        self.assertFalse(is_eligible_prize("一等奖 拍立得"))
        self.assertFalse(is_eligible_prize("一等奖 复古 CCD 相机"))
        self.assertFalse(is_eligible_prize("一等奖 Pocket4 云台相机"))

    def test_redmi_observation_is_eligible_by_default(self):
        obs = Observation("广东夫妇", NOW, ocr_text="红米 14C 福袋 02:00")
        self.assertEqual(
            check_eligible(obs).decision, Decision.ELIGIBLE
        )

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


class GapTests(unittest.TestCase):
    def test_gap_over_two_minutes_scans(self):
        self.assertEqual(gap_action(180.0), "scan")
        self.assertEqual(gap_action(120.0), "scan")
        self.assertEqual(gap_action(180.0, has_target_room=True), "scan")

    def test_short_gap_goes_direct(self):
        self.assertEqual(gap_action(119.0), "go_direct")
        self.assertEqual(gap_action(30.0), "go_direct")
        self.assertEqual(gap_action(30.0, has_target_room=False), "go_direct")

    def test_gap_without_target_room_allows_browsing(self):
        # User 2026-12-08: browsing is allowed ONLY when no live target
        # (iPhone) room exists; with a target room the gap is for scanning.
        self.assertEqual(gap_action(180.0, has_target_room=False), "browse")
        self.assertEqual(gap_action(120.0, has_target_room=False), "browse")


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
        completed_xml = _dump_xml(
            _dump_node("任务已完成 等待开奖", False, "[100,500][620,560]")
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
        # at once, no tap at all.
        ocr = FakeOcr(["福袋面板 任务已完成 等待开奖"])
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
        completed_xml = _dump_xml(
            _dump_node("任务已完成 等待开奖", False, "[100,500][620,560]")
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
    """handle_gap() is wired into main(): scan / browse / go_direct.

    P0 fix 2026-12-08: scanning is a real loop, not one pass. The
    fake clock advances on every read, like wall-clock time passing
    while real scans run.
    """

    def _runner_with_scan(self, assessments):
        ocr = FakeOcr(["福袋面板"])
        runner = make_runner(ocr)
        scanned = []
        browsed = []

        def fake_scan(rooms):
            scanned.append(list(rooms))
            return assessments

        runner.scan_follow_list = fake_scan
        runner.idle_browse = lambda seconds: browsed.append(seconds)
        return runner, scanned, browsed

    @staticmethod
    def _advancing_clock(start, step_seconds=60):
        """A clock that moves forward on every read."""
        state = {"t": start}

        def clock():
            t = state["t"]
            state["t"] = t + timedelta(seconds=step_seconds)
            return t

        return clock

    def test_short_gap_goes_direct_without_scanning_or_browsing(self):
        from douyin_fudai_runner import check_eligible

        runner, scanned, browsed = self._runner_with_scan([])
        with mock.patch("douyin_fudai_runner.time.sleep", lambda *_: None):
            action = runner.handle_gap(
                ["琦儿"], NOW + timedelta(seconds=60), now=NOW
            )
        self.assertEqual(action, "go_direct")
        self.assertEqual(scanned, [])
        self.assertEqual(browsed, [])

    def test_gap_with_target_room_scans_continuously_until_two_minutes_before(self):
        # Target room live, 300 s gap, clock +60 s per read:
        # scan at 300 s -> 240 s left, scan -> 180 s, scan -> 120 s
        # left -> stop. Exactly 3 scan passes, no browsing, and no
        # scan after the 2-minute mark.
        runner, scanned, browsed = self._runner_with_scan(
            [
                check_eligible(
                    Observation("琦儿", NOW, ocr_text="iPhone 17 福袋 05:00")
                )
            ]
        )
        with mock.patch("douyin_fudai_runner.time.sleep", lambda *_: None):
            action = runner.handle_gap(
                ["琦儿"],
                NOW + timedelta(seconds=300),
                clock=self._advancing_clock(NOW, 60),
            )
        self.assertEqual(action, "scan")
        self.assertEqual(len(scanned), 3)
        self.assertEqual(browsed, [])

    def test_gap_without_target_room_browse_uses_post_scan_remaining(self):
        # No target room, 300 s gap, clock +60 s per read: the scan
        # pass itself takes 60 s, so the browse time must be computed
        # from the POST-scan remaining (240 - 120 = 120 s), NOT from
        # the pre-scan gap (300 - 120 = 180 s).
        runner, scanned, browsed = self._runner_with_scan([])
        with mock.patch("douyin_fudai_runner.time.sleep", lambda *_: None):
            action = runner.handle_gap(
                ["琦儿"],
                NOW + timedelta(seconds=300),
                clock=self._advancing_clock(NOW, 60),
            )
        self.assertEqual(action, "browse")
        self.assertEqual(len(scanned), 1)
        self.assertEqual(browsed, [120.0])

    def test_browse_duration_recomputed_after_long_scan(self):
        # Same rule, longer scan: 300 s gap, scan takes 150 s, so the
        # browse is 150 - 120 = 30 s, not 180 s.
        runner, scanned, browsed = self._runner_with_scan([])
        with mock.patch("douyin_fudai_runner.time.sleep", lambda *_: None):
            action = runner.handle_gap(
                ["琦儿"],
                NOW + timedelta(seconds=300),
                clock=self._advancing_clock(NOW, 150),
            )
        self.assertEqual(action, "browse")
        self.assertEqual(browsed, [30.0])

    def test_no_browse_when_scan_ends_within_two_minutes(self):
        # Scan takes 240 s of a 300 s gap: only 60 s remain, so stop
        # scanning and browse nothing (browse would be <= 0).
        runner, scanned, browsed = self._runner_with_scan([])
        with mock.patch("douyin_fudai_runner.time.sleep", lambda *_: None):
            action = runner.handle_gap(
                ["琦儿"],
                NOW + timedelta(seconds=300),
                clock=self._advancing_clock(NOW, 240),
            )
        self.assertEqual(action, "scan")
        self.assertEqual(len(scanned), 1)
        self.assertEqual(browsed, [])

    def test_frozen_clock_scan_loop_terminates(self):
        # Backstop: even if the clock never advances, the loop ends
        # after MAX_GAP_SCAN_PASSES passes instead of looping forever.
        from douyin_fudai_runner import MAX_GAP_SCAN_PASSES

        runner, scanned, browsed = self._runner_with_scan(
            [
                check_eligible(
                    Observation("琦儿", NOW, ocr_text="iPhone 17 福袋 05:00")
                )
            ]
        )
        with mock.patch("douyin_fudai_runner.time.sleep", lambda *_: None):
            action = runner.handle_gap(
                ["琦儿"], NOW + timedelta(seconds=300), now=NOW
            )
        self.assertEqual(action, "scan")
        self.assertEqual(len(scanned), MAX_GAP_SCAN_PASSES)
        self.assertEqual(browsed, [])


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
            runner.scan_room = lambda room: (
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
            mock_runner_cls.return_value.run_round.return_value = None
            rc = main([
                "--rooms", "琦儿", "--allow-run", "--once",
                "--device-profile", "mate20pro",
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


if __name__ == "__main__":
    unittest.main()
