"""Date/time extraction tests. Reference date: Saturday 2026-12-19."""

import unittest
from datetime import date, timezone
from zoneinfo import ZoneInfo

from maildue.dates import extract_entries

REF = date(2026, 12, 19)  # a Saturday
TOKYO = ZoneInfo("Asia/Tokyo")


def one(text, **kw):
    entries = extract_entries(text, reference=REF, **kw)
    assert len(entries) == 1, (text, entries)
    return entries[0]


class TestIsoAndExplicit(unittest.TestCase):
    def test_iso_date_all_day(self):
        e = one("Party 2026-12-25")
        self.assertEqual(e.status, "confirmed")
        self.assertEqual(e.start_date, date(2026, 12, 25))

    def test_iso_slash_ymd(self):
        self.assertEqual(one("Party 2026/12/25").start_date, date(2026, 12, 25))

    def test_iso_datetime_with_offset(self):
        e = one("Call 2026-12-25T15:00+09:00")
        self.assertEqual(e.start.utcoffset().total_seconds(), 9 * 3600)

    def test_iso_datetime_zulu(self):
        e = one("Call 2026-12-25 15:00Z")
        self.assertEqual(e.start.tzinfo, timezone.utc)

    def test_iso_date_range(self):
        e = one("Trip 2026-12-25 - 2026-12-27")
        self.assertEqual(e.end_date, date(2026, 12, 27))

    def test_reversed_date_range_needs_review(self):
        e = one("Trip 2026-12-27 - 2026-12-25")
        self.assertEqual(e.status, "needs_review")
        self.assertIn("invalid_date_range", e.reasons)

    def test_leap_day_valid(self):
        self.assertEqual(one("Leap 2028-02-29").start_date, date(2028, 2, 29))

    def test_leap_day_invalid_non_leap_year(self):
        e = one("Leap 2026-02-29")
        self.assertEqual(e.status, "needs_review")
        self.assertIn("invalid_date", e.reasons)

    def test_april_31_invalid(self):
        self.assertEqual(one("X 2026-04-31").status, "needs_review")

    def test_month_13_invalid(self):
        self.assertEqual(one("X 2026-13-01").status, "needs_review")

    def test_day_zero_invalid(self):
        self.assertEqual(one("X 2026-12-00").status, "needs_review")

    def test_implausible_year_flagged(self):
        e = one("Old 1800-01-01")
        self.assertEqual(e.status, "needs_review")
        self.assertIn("implausible_year", e.reasons)

    def test_english_month_name(self):
        e = one("Party December 25, 2026")
        self.assertEqual(e.start_date, date(2026, 12, 25))

    def test_english_day_month(self):
        e = one("Party 25 December 2026")
        self.assertEqual(e.start_date, date(2026, 12, 25))

    def test_english_abbrev_month_ordinal(self):
        e = one("Party Dec 25th, 2026")
        self.assertEqual(e.start_date, date(2026, 12, 25))

    def test_english_month_no_year_inferred(self):
        e = one("Party December 25")
        self.assertEqual(e.start_date, date(2026, 12, 25))
        self.assertIn("year_inferred", e.reasons)

    def test_english_month_past_rolls_with_review(self):
        e = one("Party January 5")
        self.assertEqual(e.status, "needs_review")
        self.assertEqual(e.start_date, date(2027, 1, 5))

    def test_japanese_ymd(self):
        e = one("忘年会 2026年12月26日")
        self.assertEqual(e.start_date, date(2026, 12, 26))

    def test_japanese_md_inferred_year(self):
        e = one("忘年会 12月26日")
        self.assertEqual(e.start_date, date(2026, 12, 26))
        self.assertEqual(e.status, "confirmed")

    def test_japanese_md_past_needs_review(self):
        e = one("会議 1月5日")
        self.assertEqual(e.status, "needs_review")

    def test_japanese_leap_day_no_year_needs_review(self):
        e = one("会議 2月29日")
        self.assertEqual(e.status, "needs_review")
        self.assertIn("leap_day_without_year", e.reasons)


class TestAmbiguousNumeric(unittest.TestCase):
    def test_slash_ambiguous_both_candidates(self):
        e = one("Meet 03/04/2027")
        self.assertEqual(e.status, "needs_review")
        self.assertEqual(sorted(e.candidates), ["2027-03-04", "2027-04-03"])

    def test_slash_dmy_unambiguous(self):
        e = one("Meet 25/12/2026")
        self.assertEqual(e.status, "confirmed")
        self.assertEqual(e.start_date, date(2026, 12, 25))

    def test_slash_mdy_unambiguous(self):
        e = one("Meet 12/25/2026")
        self.assertEqual(e.start_date, date(2026, 12, 25))

    def test_slash_both_over_12_invalid(self):
        self.assertEqual(one("Meet 13/14/2026").status, "needs_review")

    def test_slash_same_day_month_single_candidate(self):
        e = one("Meet 04/04/2027")
        self.assertEqual(e.candidates, ["2027-04-04"])


class TestTimesAndTimezones(unittest.TestCase):
    def test_time_without_timezone_needs_review(self):
        e = one("Call 2026-12-25 15:00")
        self.assertEqual(e.status, "needs_review")
        self.assertIn("time_without_timezone", e.reasons)

    def test_time_with_default_tz_confirmed_but_flagged(self):
        e = one("Call 2026-12-25 15:00", default_tz=TOKYO)
        self.assertEqual(e.status, "confirmed")
        self.assertIn("timezone_assumed_from_option", e.reasons)
        self.assertLessEqual(e.confidence, 0.82)

    def test_jst_abbreviation(self):
        e = one("Call 2026-12-25 15:00 JST")
        self.assertEqual(e.timezone_name, "Asia/Tokyo")

    def test_ambiguous_cst_needs_review(self):
        e = one("Call 2026-12-25 15:00 CST")
        self.assertEqual(e.status, "needs_review")
        self.assertTrue(any(r.startswith("ambiguous_timezone")
                            for r in e.reasons))

    def test_negative_offset_space_separated(self):
        e = one("Call 2026-12-25 15:00 -05:00")
        self.assertEqual(e.start.utcoffset().total_seconds(), -5 * 3600)

    def test_hyphen_range_not_offset(self):
        e = one("Shift 2026-12-22 17:00-24:00 JST")
        self.assertEqual(e.status, "confirmed")
        self.assertEqual(e.end.day, 23)
        self.assertEqual(e.end.hour, 0)

    def test_range_end_tz_applies_to_start(self):
        e = one("Meet 2026-12-25 15:00-16:00 JST")
        self.assertEqual(e.timezone_name, "Asia/Tokyo")
        self.assertIn("timezone_from_range_end", e.reasons)

    def test_end_before_start_needs_review(self):
        e = one("Meet 2026-12-25 16:00-15:00 JST")
        self.assertEqual(e.status, "needs_review")
        self.assertIn("end_not_after_start", e.reasons)

    def test_equal_start_end_needs_review(self):
        e = one("Meet 2026-12-25 15:00-15:00 JST")
        self.assertEqual(e.status, "needs_review")

    def test_invalid_hour_25(self):
        e = one("Meet 2026-12-25 25:00 JST")
        self.assertEqual(e.status, "needs_review")

    def test_invalid_minute_60(self):
        e = one("Meet 2026-12-25 15:60 JST")
        self.assertEqual(e.status, "needs_review")

    def test_24_00_rolls_to_next_midnight(self):
        e = one("Shift ends 2026-12-22 24:00 JST")
        self.assertEqual((e.start.day, e.start.hour), (23, 0))

    def test_24_30_invalid(self):
        self.assertEqual(one("X 2026-12-22 24:30 JST").status, "needs_review")

    def test_am_pm(self):
        e = one("Call 2026-12-25 3:30 PM JST")
        self.assertEqual(e.start.hour, 15)

    def test_12_am_is_midnight(self):
        e = one("Call 2026-12-25 12:00 AM JST")
        self.assertEqual(e.start.hour, 0)

    def test_12_pm_is_noon(self):
        e = one("Call 2026-12-25 12:00 PM JST")
        self.assertEqual(e.start.hour, 12)

    def test_japanese_pm_time(self):
        e = one("会議 2026年12月25日 午後3時30分", default_tz=TOKYO)
        self.assertEqual((e.start.hour, e.start.minute), (15, 30))

    def test_japanese_half_hour(self):
        e = one("会議 2026年12月25日 15時半", default_tz=TOKYO)
        self.assertEqual(e.start.minute, 30)

    def test_duration_not_a_time(self):
        entries = extract_entries("作業は3時間かかる", reference=REF)
        self.assertEqual(entries, [])

    def test_dst_gap_nonexistent_time(self):
        # 2026-03-08 02:30 does not exist in America/New_York.
        e = one("Call 2026-03-08 02:30 America/New_York")
        self.assertEqual(e.status, "needs_review")
        self.assertIn("nonexistent_local_time_dst_gap", e.reasons)

    def test_dst_fold_ambiguous_time(self):
        # 2026-11-01 01:30 happens twice in America/New_York.
        e = one("Call 2026-11-01 01:30 America/New_York")
        self.assertEqual(e.status, "needs_review")
        self.assertIn("ambiguous_local_time_dst_fold", e.reasons)

    def test_dst_normal_time_confirmed(self):
        e = one("Call 2026-07-01 12:00 America/New_York")
        self.assertEqual(e.status, "confirmed")
        self.assertEqual(e.start.utcoffset().total_seconds(), -4 * 3600)

    def test_time_only_needs_review(self):
        e = one("Call at 15:00")
        self.assertEqual(e.status, "needs_review")
        self.assertIn("time_without_date", e.reasons)


class TestRelativeAndWeekday(unittest.TestCase):
    def test_tomorrow_en(self):
        self.assertEqual(one("Dentist tomorrow").start_date, date(2026, 12, 20))

    def test_tomorrow_jp(self):
        self.assertEqual(one("明日 健康診断").start_date, date(2026, 12, 20))

    def test_today_jp(self):
        self.assertEqual(one("今日 会議").start_date, REF)

    def test_yesterday_en(self):
        self.assertEqual(one("It was yesterday").start_date, date(2026, 12, 18))

    def test_day_after_tomorrow_jp(self):
        self.assertEqual(one("明後日 出発").start_date, date(2026, 12, 21))

    def test_in_n_days(self):
        self.assertEqual(one("Review in 3 days").start_date, date(2026, 12, 22))

    def test_in_n_weeks(self):
        self.assertEqual(one("Review in 2 weeks").start_date, date(2027, 1, 2))

    def test_n_days_later_jp(self):
        self.assertEqual(one("3日後 レビュー").start_date, date(2026, 12, 22))

    def test_implausible_offset(self):
        self.assertEqual(one("Review in 9999 days").status, "needs_review")

    def test_next_friday_en(self):
        # Reference is Saturday Dec 19; next week's Friday is Dec 25.
        self.assertEqual(one("Review next Friday").start_date,
                         date(2026, 12, 25))

    def test_next_friday_jp(self):
        self.assertEqual(one("来週金曜 レビュー").start_date, date(2026, 12, 25))

    def test_this_friday_past_flagged(self):
        e = one("Review this Friday")
        self.assertEqual(e.status, "needs_review")
        self.assertIn("this_weekday_already_past", e.reasons)

    def test_last_friday_en(self):
        self.assertEqual(one("Review last Friday").start_date,
                         date(2026, 12, 11))

    def test_bare_weekday_en_needs_review(self):
        e = one("Review Friday")
        self.assertEqual(e.status, "needs_review")
        self.assertEqual(e.candidates, ["2026-12-25"])

    def test_bare_weekday_jp_needs_review(self):
        e = one("金曜日 打ち合わせ")
        self.assertEqual(e.status, "needs_review")

    def test_vague_next_week(self):
        e = one("Offsite next week")
        self.assertEqual(e.status, "needs_review")
        self.assertIn("vague_period", e.reasons)

    def test_vague_next_month_jp(self):
        self.assertEqual(one("来月 旅行").status, "needs_review")

    def test_month_end_candidate(self):
        e = one("Pay by month end") if False else one("月末 支払い")
        self.assertEqual(e.candidates, ["2026-12-31"])


class TestKindAndEvidence(unittest.TestCase):
    def test_deadline_by(self):
        e = one("Submit report by 2026-12-25")
        self.assertEqual(e.kind, "deadline")

    def test_deadline_jp_madeni(self):
        e = one("レポートは2026年12月25日までに提出")
        self.assertEqual(e.kind, "deadline")

    def test_deadline_jp_shimekiri(self):
        e = one("締切 2026-12-25")
        self.assertEqual(e.kind, "deadline")

    def test_event_default_kind(self):
        self.assertEqual(one("Party 2026-12-25").kind, "event")

    def test_source_span_points_at_excerpt(self):
        text = "Party on 2026-12-25 with friends"
        e = one(text)
        self.assertEqual(text[e.source.span_start:e.source.span_end],
                         e.source.excerpt)
        self.assertIn("2026-12-25", e.source.excerpt)

    def test_confidence_high_for_explicit(self):
        self.assertGreaterEqual(one("Party 2026-12-25").confidence, 0.9)

    def test_confidence_low_for_ambiguous(self):
        self.assertLess(one("Meet 03/04/2027").confidence, 0.5)

    def test_two_dates_one_line_two_entries(self):
        entries = extract_entries(
            "Flight departs 2027-01-15 11:05 JST arrives 2027-01-15 07:40 PST",
            reference=REF)
        self.assertEqual(len(entries), 2)
        self.assertTrue(all(e.status == "confirmed" for e in entries))


class TestHostileInput(unittest.TestCase):
    def test_empty_string(self):
        self.assertEqual(extract_entries("", reference=REF), [])

    def test_none_input(self):
        self.assertEqual(extract_entries(None, reference=REF), [])

    def test_bytes_input(self):
        entries = extract_entries("Party 2026-12-25".encode(), reference=REF)
        self.assertEqual(len(entries), 1)

    def test_invalid_utf8_bytes(self):
        entries = extract_entries(b"Party 2026-12-25 \xff\xfe", reference=REF)
        self.assertEqual(len(entries), 1)

    def test_no_date_no_entry(self):
        self.assertEqual(extract_entries("hello world", reference=REF), [])

    def test_huge_input_capped_not_crashing(self):
        text = "x" * 2_000_000 + "\nParty 2026-12-25"
        entries = extract_entries(text, reference=REF)
        self.assertTrue(any("input_truncated" in r
                            for e in entries for r in e.reasons))

    def test_many_lines(self):
        text = "\n".join("Event %d 2026-12-25" % i for i in range(5000))
        self.assertEqual(len(extract_entries(text, reference=REF)), 5000)

    def test_unicode_emoji_and_rtl(self):
        e = one("🎉 パーティー 2026-12-25 مرحبا")
        self.assertEqual(e.start_date, date(2026, 12, 25))

    def test_control_characters(self):
        e = one("Party\x00\x07 2026-12-25")
        self.assertEqual(e.start_date, date(2026, 12, 25))

    def test_regex_bait(self):
        entries = extract_entries("(((((((((( 2026-12-25 " + "(" * 10000,
                                  reference=REF)
        self.assertEqual(len(entries), 1)

    def test_crlf_line_endings(self):
        entries = extract_entries("Party 2026-12-25\r\nMeet 2026-12-26",
                                  reference=REF)
        self.assertEqual(len(entries), 2)

    def test_title_capped(self):
        e = one("x" * 5000 + " 2026-12-25")
        self.assertLessEqual(len(e.title), 200)


if __name__ == "__main__":
    unittest.main()
