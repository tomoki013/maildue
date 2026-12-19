"""Regression tests from the independent adversarial review pass."""

import unittest
from datetime import date

from maildue.dates import extract_entries
from maildue.ledger import build_ledger
from maildue.output import to_ics

REF = date(2026, 12, 19)


def one(text, **kw):
    entries = extract_entries(text, reference=REF, **kw)
    assert len(entries) == 1, (text, entries)
    return entries[0]


class TestReviewRegressions(unittest.TestCase):
    def test_est_is_fixed_offset_in_july(self):
        e = one("Call 2026-07-01 12:00 EST")
        self.assertEqual(e.start.utcoffset().total_seconds(), -5 * 3600)

    def test_iana_name_dst_gap(self):
        e = one("Call 2026-03-08 02:30 America/New_York")
        self.assertEqual(e.status, "needs_review")
        self.assertIn("nonexistent_local_time_dst_gap", e.reasons)

    def test_iana_name_dst_fold(self):
        e = one("Call 2026-11-01 01:30 America/New_York")
        self.assertEqual(e.status, "needs_review")
        self.assertIn("ambiguous_local_time_dst_fold", e.reasons)

    def test_ampm_inherited_from_range_end(self):
        e = one("Meet 2026-12-25 3:00-5:00 PM JST")
        self.assertEqual((e.start.hour, e.end.hour), (15, 17))

    def test_jp_ampm_inherited_from_range_start(self):
        e = one("会議 2026年12月25日 午後3時〜5時 JST")
        self.assertEqual((e.start.hour, e.end.hour), (15, 17))

    def test_utc_plus_9(self):
        e = one("Call 2026-12-25 15:00 UTC+9")
        self.assertEqual(e.start.utcoffset().total_seconds(), 9 * 3600)

    def test_invalid_offset_minutes(self):
        self.assertEqual(one("Call 2026-12-25 15:00 +12:99").status,
                         "needs_review")

    def test_implausible_offset_hours(self):
        self.assertEqual(one("Call 2026-12-25 15:00 +23:00").status,
                         "needs_review")

    def test_end_side_ambiguous_tz_flagged(self):
        e = one("Meet 2026-12-25 15:00 JST-16:00 CST")
        self.assertEqual(e.status, "needs_review")

    def test_month_year_only_is_vague(self):
        e = one("Budget December 2026")
        self.assertEqual(e.status, "needs_review")
        self.assertIn("vague_period", e.reasons)

    def test_long_number_not_sliced_into_date(self):
        self.assertEqual(extract_entries("Order 12026-12-25 shipped",
                                         reference=REF), [])
        self.assertEqual(extract_entries("Party 2026-12-255",
                                         reference=REF), [])

    def test_japanese_era_year(self):
        e = one("会議 令和7年12月25日")
        self.assertEqual(e.start_date, date(2025, 12, 25))

    def test_japanese_no_connector_time(self):
        from zoneinfo import ZoneInfo
        e = one("会議 12月25日の15時 JST")
        self.assertEqual(e.status, "confirmed")
        self.assertEqual(e.start.hour, 15)

    def test_weekday_mismatch_flagged(self):
        # 2026-12-25 is a Friday, not Monday.
        e = one("会議 2026年12月25日（月）")
        self.assertEqual(e.status, "needs_review")
        self.assertIn("weekday_mismatch", e.reasons)

    def test_cancelled_flagged(self):
        e = one("Party cancelled 2026-12-25")
        self.assertEqual(e.status, "needs_review")
        self.assertIn("cancelled_marker", e.reasons)

    def test_alternative_dates_flagged(self):
        entries = extract_entries("Meet 2026-12-25 or 2026-12-26",
                                  reference=REF)
        self.assertTrue(all(e.status == "needs_review" for e in entries))

    def test_moved_from_first_superseded(self):
        entries = extract_entries(
            "Meeting moved from 2026-12-25 to 2026-12-26", reference=REF)
        self.assertEqual(entries[0].status, "needs_review")
        self.assertEqual(entries[1].status, "confirmed")

    def test_approximate_flagged(self):
        e = one("Party around 2026-12-25")
        self.assertEqual(e.status, "needs_review")

    def test_ics_no_invented_end(self):
        ledger = build_ledger(extract_entries("Call 2026-12-25 15:00 JST",
                                              reference=REF))
        self.assertNotIn("DTEND", to_ics(ledger))

    def test_date_range_with_single_time_flagged(self):
        e = one("Trip 2026-12-25 - 2026-12-27 15:00 JST")
        self.assertEqual(e.status, "needs_review")

    def test_abbreviated_english_range(self):
        e = one("Party December 25-27, 2026")
        self.assertEqual(e.end_date, date(2026, 12, 27))

    def test_abbreviated_japanese_range(self):
        e = one("忘年会 12月25日〜27日")
        self.assertEqual(e.end_date, date(2026, 12, 27))

    def test_bare_hour_after_at_flagged(self):
        e = one("Party 2026-12-25 at 3")
        self.assertEqual(e.status, "needs_review")

    def test_13pm_invalid(self):
        self.assertEqual(one("Call 2026-12-25 13pm JST").status,
                         "needs_review")

    def test_lowercase_tz_abbrev(self):
        e = one("Call 2026-12-25 15:00 jst")
        self.assertEqual(e.status, "confirmed")

    def test_crlf_span_offsets(self):
        text = "A 2026-12-25\r\nB 2026-12-26"
        entries = extract_entries(text, reference=REF)
        for e in entries:
            self.assertEqual(
                text[e.source.span_start:e.source.span_end],
                e.source.excerpt)

    def test_same_instant_different_tz_merged(self):
        ledger = build_ledger(extract_entries(
            "Party 2026-12-25 15:00 JST\nParty 2026-12-25 06:00 UTC",
            reference=REF))
        self.assertEqual(len(ledger.entries), 1)

    def test_next_weekday_reason_stated(self):
        e = one("Review next Friday")
        self.assertIn("next_weekday_means_next_week", e.reasons)


if __name__ == "__main__":
    unittest.main()
