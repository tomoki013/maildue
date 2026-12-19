"""Ingest, ledger and output tests, including hostile mail and ICS."""

import json
import unittest
from datetime import date, datetime, timezone
from zoneinfo import ZoneInfo

from maildue.cli import run
from maildue.dates import extract_entries
from maildue.ingest import load_document, parse_eml, split_mbox
from maildue.ledger import build_ledger
from maildue.output import to_digest, to_html, to_ics, to_json

REF = date(2026, 12, 19)
TOKYO = ZoneInfo("Asia/Tokyo")


def ledger_of(text, **kw):
    return build_ledger(extract_entries(text, reference=REF, **kw))


class TestIngest(unittest.TestCase):
    def test_eml_subject_and_body_scanned(self):
        raw = (b"From: a@example.com\nSubject: Party 2026-12-25\n"
               b"Date: Fri, 18 Dec 2026 09:00:00 +0900\n\nSee you there.\n")
        subject, reference, body, _ = parse_eml(raw)
        self.assertEqual(reference, date(2026, 12, 18))
        self.assertIn("2026-12-25", body)

    def test_eml_relative_anchored_to_date_header(self):
        raw = (b"Subject: Hi\nDate: Fri, 18 Dec 2026 09:00:00 +0900\n\n"
               b"Dentist tomorrow\n")
        docs = list(load_document("a.eml", raw))
        entries = extract_entries(docs[0][2], reference=docs[0][1])
        self.assertEqual(entries[0].start_date, date(2026, 12, 19))

    def test_broken_eml_never_crashes(self):
        for raw in (b"", b"\xff\xfe\x00garbage", b"Subject: [broken\n\nParty 2026-12-25",
                    b"Content-Type: multipart/mixed; boundary=x\n\n--x\njunk"):
            subject, reference, body, warnings = parse_eml(raw)
            self.assertIsInstance(body, str)

    def test_eml_base64_body(self):
        import base64
        payload = base64.b64encode("Party 2026-12-25".encode()).decode()
        raw = ("Subject: Hi\nContent-Transfer-Encoding: base64\n"
               "Content-Type: text/plain; charset=utf-8\n\n" + payload).encode()
        _, _, body, _ = parse_eml(raw)
        self.assertIn("2026-12-25", body)

    def test_eml_html_only_body(self):
        raw = (b"Subject: Hi\nContent-Type: text/html\n\n"
               b"<p>Party <b>2026-12-25</b></p><script>alert(1)</script>")
        _, _, body, _ = parse_eml(raw)
        self.assertIn("2026-12-25", body)
        self.assertNotIn("alert", body)

    def test_eml_unknown_charset(self):
        raw = (b"Subject: Hi\nContent-Type: text/plain; charset=x-bogus\n\n"
               b"Party 2026-12-25")
        _, _, body, _ = parse_eml(raw)
        self.assertIn("2026-12-25", body)

    def test_mbox_split(self):
        raw = (b"From a@example.com Fri Dec 18 09:00:00 2026\n"
               b"Subject: One\n\nParty 2026-12-25\n"
               b"From b@example.com Fri Dec 18 10:00:00 2026\n"
               b"Subject: Two\n\nMeet 2026-12-26\n")
        messages, _ = split_mbox(raw)
        self.assertEqual(len(messages), 2)

    def test_mbox_empty(self):
        self.assertEqual(split_mbox(b"")[0], [])

    def test_text_document(self):
        docs = list(load_document("notes.txt", "Party 2026-12-25".encode()))
        self.assertEqual(docs[0][0], "notes.txt")


class TestLedger(unittest.TestCase):
    def test_exact_duplicate_merged(self):
        ledger = ledger_of("Night shift 2026-12-22 17:00 JST\n"
                           "Night shift 2026-12-22 17:00 JST")
        self.assertEqual(len(ledger.entries), 1)
        self.assertEqual(len(ledger.duplicates), 1)
        self.assertEqual(len(ledger.entries[0].merged_sources), 1)

    def test_same_time_different_title_kept(self):
        ledger = ledger_of("Dentist 2026-12-24 10:00 JST\n"
                           "Lunch 2026-12-24 10:00 JST")
        self.assertEqual(len(ledger.entries), 2)

    def test_possible_duplicate_reported_not_merged(self):
        ledger = ledger_of("Design review meeting 2026-12-25 15:00 JST\n"
                           "Design review 2026-12-25 15:00 JST")
        self.assertEqual(len(ledger.entries), 2)
        self.assertEqual(len(ledger.possible_duplicates), 1)

    def test_conflict_overlap(self):
        ledger = ledger_of("Dentist 2026-12-24 10:00-11:00 JST\n"
                           "Lunch 2026-12-24 10:30-11:30 JST")
        self.assertEqual(len(ledger.conflicts), 1)

    def test_touching_events_no_conflict(self):
        ledger = ledger_of("A meeting 2026-12-24 10:00-11:00 JST\n"
                           "B meeting 2026-12-24 11:00-12:00 JST")
        self.assertEqual(ledger.conflicts, [])

    def test_deadline_overlap_no_conflict(self):
        ledger = ledger_of("Submit by 2026-12-24 10:30 JST\n"
                           "Lunch 2026-12-24 10:00-11:00 JST")
        self.assertEqual(ledger.conflicts, [])

    def test_all_day_no_conflict(self):
        ledger = ledger_of("Holiday 2026-12-24\n"
                           "Lunch 2026-12-24 10:00-11:00 JST")
        self.assertEqual(ledger.conflicts, [])

    def test_needs_review_separated(self):
        ledger = ledger_of("Party 2026-12-25\nMeet 03/04/2027")
        self.assertEqual(len(ledger.entries), 1)
        self.assertEqual(len(ledger.needs_review), 1)

    def test_entries_sorted(self):
        ledger = ledger_of("B 2026-12-26\nA 2026-12-25")
        self.assertEqual([e.title for e in ledger.entries], ["A", "B"])


class TestOutput(unittest.TestCase):
    def test_json_round_trip(self):
        data = json.loads(to_json(ledger_of("Party 2026-12-25\nMeet 03/04/2027")))
        self.assertEqual(data["stats"]["confirmed"], 1)
        self.assertEqual(data["stats"]["needs_review"], 1)
        self.assertEqual(data["needs_review"][0]["candidates"],
                         ["2027-03-04", "2027-04-03"])

    def test_digest_shows_review_reasons(self):
        digest = to_digest(ledger_of("Meet 03/04/2027"))
        self.assertIn("ambiguous_day_month_order", digest)
        self.assertIn("Needs review", digest)

    def test_ics_basic_structure_crlf(self):
        ics = to_ics(ledger_of("Party 2026-12-25 15:00-16:00 JST"),
                     dtstamp=datetime(2026, 12, 19, tzinfo=timezone.utc))
        self.assertIn("BEGIN:VCALENDAR\r\n", ics)
        self.assertIn("DTSTART:20261225T060000Z", ics)
        self.assertTrue(ics.endswith("END:VCALENDAR\r\n"))
        self.assertNotIn("\n", ics.replace("\r\n", ""))

    def test_ics_all_day_dtend_next_day(self):
        ics = to_ics(ledger_of("Party 2026-12-25"))
        self.assertIn("DTSTART;VALUE=DATE:20261225", ics)
        self.assertIn("DTEND;VALUE=DATE:20261226", ics)

    def test_ics_excludes_needs_review(self):
        ics = to_ics(ledger_of("Meet 03/04/2027"))
        self.assertNotIn("VEVENT", ics)

    def test_ics_crlf_injection_escaped(self):
        ledger = ledger_of("Party;evil,2026-12-25")
        ledger.entries[0].title = "x\r\nBEGIN:VEVENT\r\nSUMMARY:pwned"
        ics = to_ics(ledger)
        self.assertEqual(ics.split("\r\n").count("BEGIN:VEVENT"), 1)
        self.assertIn("\\nBEGIN:VEVENT", ics)

    def test_ics_escapes_semicolon_comma_backslash(self):
        ledger = ledger_of("Party 2026-12-25")
        ledger.entries[0].title = "a;b,c\\d"
        self.assertIn("SUMMARY:a\\;b\\,c\\\\d", to_ics(ledger))

    def test_ics_line_folding_75_octets_utf8(self):
        ledger = ledger_of("Party 2026-12-25")
        ledger.entries[0].title = "あ" * 100
        for line in to_ics(ledger).split("\r\n"):
            self.assertLessEqual(len(line.encode("utf-8")), 75)

    def test_ics_uid_stable(self):
        a = ledger_of("Party 2026-12-25").entries[0].uid
        b = ledger_of("Party 2026-12-25").entries[0].uid
        self.assertEqual(a, b)

    def test_html_escapes_user_text(self):
        ledger = ledger_of("<script>alert(1)</script> 2026-12-25")
        page = to_html(ledger)
        self.assertNotIn("<script>alert", page)
        self.assertIn("&lt;script&gt;", page)

    def test_html_self_contained(self):
        page = to_html(ledger_of("Party 2026-12-25"))
        self.assertNotIn("http://", page)
        self.assertNotIn("https://", page)


class TestCli(unittest.TestCase):
    def test_demo_runs(self):
        self.assertEqual(run(["--demo", "--reference-date", "2026-12-19",
                              "--tz", "Asia/Tokyo"]), 0)

    def test_stdin_text(self):
        self.assertEqual(run(["-", "--reference-date", "2026-12-19"],
                             stdin_bytes=b"Party 2026-12-25"), 0)

    def test_missing_file_exit_2(self):
        self.assertEqual(run(["/nonexistent/nope.txt"]), 2)

    def test_bad_timezone_exit_2(self):
        self.assertEqual(run(["--demo", "--tz", "Mars/Olympus"]), 2)

    def test_bad_reference_date_exit_2(self):
        self.assertEqual(run(["--demo", "--reference-date", "19-12-2026"]), 2)

    def test_no_args_exit_2(self):
        self.assertEqual(run([]), 2)

    def test_json_format_via_stdin(self):
        self.assertEqual(run(["-", "--format", "json"],
                             stdin_bytes=b"Party 2026-12-25"), 0)


if __name__ == "__main__":
    unittest.main()
