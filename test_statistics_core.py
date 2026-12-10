from datetime import datetime, timedelta
import unittest

from statistics_core import (
    Decision,
    Observation,
    assess,
    build_schedule,
    calibrated_lead_seconds,
    estimate_cadence,
    parse_countdown_seconds,
    rank_assessments,
)


NOW = datetime(2026, 12, 5, 18, 0, 0)


class CountdownParsingTests(unittest.TestCase):
    def test_clock_countdown(self):
        self.assertEqual(parse_countdown_seconds("福袋 02:35 后开奖"), 155)

    def test_chinese_countdown(self):
        self.assertEqual(parse_countdown_seconds("还剩2分35秒开奖"), 155)
        self.assertEqual(parse_countdown_seconds("45秒后开奖"), 45)
        self.assertEqual(parse_countdown_seconds("倒计时1小时2分3秒"), 3723)

    def test_bare_number_is_not_countdown(self):
        self.assertIsNone(parse_countdown_seconds("已有1234人参与"))

    def test_watch_duration_is_not_countdown(self):
        self.assertEqual(
            parse_countdown_seconds("观看5分钟后可参与 03:00"),
            180,
        )


class AssessmentTests(unittest.TestCase):
    def test_iphone_without_exclusions_is_eligible(self):
        result = assess(
            Observation("董先生", NOW, ocr_text="福袋里有 iPhone 18 Pro 02:00")
        )
        self.assertEqual(result.decision, Decision.ELIGIBLE)
        self.assertEqual(result.opening_at, NOW + timedelta(seconds=120))

    def test_redmi_and_xiaomi_eligible_any_phone(self):
        # Prize scope (user 2026-12-08 17:18): any phone is drawn.
        # The 2-hour Xiaomi/Redmi temporary authorization is abolished.
        for text in ("红米 14C 福袋 02:00", "小米 15 福袋 02:00"):
            with self.subTest(text=text):
                result = assess(Observation("某直播间", NOW, ocr_text=text))
                self.assertEqual(result.decision, Decision.ELIGIBLE)
        # A tablet is still not a phone.
        result = assess(
            Observation("某直播间", NOW, ocr_text="REDMI Pad 福袋 02:00")
        )
        self.assertEqual(result.decision, Decision.SKIP)

    def test_redmi_with_watch_time_is_skipped(self):
        result = assess(
            Observation(
                "某直播间",
                NOW,
                ocr_text="红米福袋 观看5分钟后可参与 03:00",
            )
        )
        self.assertEqual(result.decision, Decision.SKIP)

    def test_non_iphone_is_skipped(self):
        result = assess(Observation("某直播间", NOW, ocr_text="福袋奖品为耳机 01:00"))
        self.assertEqual(result.decision, Decision.SKIP)

    def test_watch_time_is_skipped(self):
        result = assess(
            Observation(
                "某直播间",
                NOW,
                ocr_text="iPhone 福袋 观看5分钟后可参与 03:00",
            )
        )
        self.assertEqual(result.decision, Decision.SKIP)
        self.assertIn("watch_time", result.flags)

    def test_paid_and_fan_group_need_confirmation(self):
        result = assess(
            Observation(
                "某直播间",
                NOW,
                ocr_text="iPhone 福袋 加入粉丝团并赠送礼物 03:00",
            )
        )
        self.assertEqual(result.decision, Decision.NEEDS_CONFIRMATION)
        self.assertTrue({"paid", "fan_group"}.issubset(result.flags))

    def test_missing_countdown_is_incomplete(self):
        result = assess(Observation("某直播间", NOW, ocr_text="福袋里有 iPhone"))
        self.assertEqual(result.decision, Decision.INCOMPLETE)


class SchedulingTests(unittest.TestCase):
    def test_rank_by_opening_then_participants(self):
        later = assess(
            Observation("later", NOW, ocr_text="iPhone 03:00", participants=10)
        )
        sooner_many = assess(
            Observation("sooner-many", NOW, ocr_text="iPhone 02:00", participants=100)
        )
        sooner_few = assess(
            Observation("sooner-few", NOW, ocr_text="iPhone 02:00", participants=20)
        )
        ranked = rank_assessments([later, sooner_many, sooner_few])
        self.assertEqual(
            [item.observation.room for item in ranked],
            ["sooner-few", "sooner-many", "later"],
        )

    def test_cadence_uses_median_interval(self):
        openings = [
            NOW,
            NOW + timedelta(minutes=10),
            NOW + timedelta(minutes=21),
            NOW + timedelta(minutes=30),
        ]
        estimate = estimate_cadence("room", openings)
        self.assertEqual(estimate.median_interval_seconds, 600)
        self.assertEqual(
            estimate.predicted_next_opening, NOW + timedelta(minutes=40)
        )

    def test_lead_time_defaults_then_calibrates(self):
        self.assertEqual(calibrated_lead_seconds([]), 7.5)
        self.assertEqual(calibrated_lead_seconds([3, 4, 5, 6, 12]), 14)

    def test_schedule_returns_before_opening(self):
        assessment = assess(Observation("room", NOW, ocr_text="iPhone 02:00"))
        schedule = build_schedule([assessment], now=NOW, lead_seconds=7.5)
        self.assertEqual(len(schedule), 1)
        self.assertEqual(schedule[0].return_at, NOW + timedelta(seconds=112.5))
        self.assertEqual(schedule[0].idle_seconds, 112.5)


if __name__ == "__main__":
    unittest.main()
