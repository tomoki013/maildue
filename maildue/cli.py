"""Command line interface.

Examples:
    python3 -m maildue --demo
    python3 -m maildue samples/inbox.mbox samples/notes.txt --tz Asia/Tokyo
    python3 -m maildue mail.eml --format ics --out calendar.ics
    cat notes.txt | python3 -m maildue - --reference-date 2026-12-19
"""

from __future__ import annotations

import argparse
import os
import sys
from datetime import date, datetime
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from .dates import extract_entries
from .ingest import load_document, parse_reference
from .ledger import build_ledger
from .output import to_digest, to_html, to_ics, to_json

FORMATS = {"digest": to_digest, "json": to_json, "ics": to_ics, "html": to_html}


def _sample_paths():
    here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    return [os.path.join(here, "samples", "inbox.mbox"),
            os.path.join(here, "samples", "notes.txt")]


def build_parser():
    p = argparse.ArgumentParser(
        prog="maildue",
        description="Turn messy mail/notes into an evidence-backed "
                    "schedule ledger. Ambiguous items are flagged, "
                    "never silently guessed.")
    p.add_argument("files", nargs="*",
                   help=".eml / .mbox / text files, or - for stdin")
    p.add_argument("--demo", action="store_true",
                   help="run on the bundled sample inbox")
    p.add_argument("--format", choices=sorted(FORMATS), default="digest")
    p.add_argument("--out", help="write output to this file instead of stdout")
    p.add_argument("--reference-date",
                   help="anchor for relative dates, YYYY-MM-DD "
                        "(default: each email's Date header, else today)")
    p.add_argument("--tz",
                   help="IANA timezone to assume for times that carry none, "
                        "e.g. Asia/Tokyo. Without it such times are "
                        "flagged needs_review.")
    return p


def run(argv=None, stdin_bytes=None) -> int:
    args = build_parser().parse_args(argv)
    files = _sample_paths() if args.demo else args.files
    if not files:
        build_parser().print_usage(sys.stderr)
        print("maildue: give files, - for stdin, or --demo", file=sys.stderr)
        return 2

    default_tz = None
    if args.tz:
        try:
            default_tz = ZoneInfo(args.tz)
        except (ZoneInfoNotFoundError, ValueError):
            print("maildue: unknown timezone %r" % args.tz, file=sys.stderr)
            return 2
    reference = None
    if args.reference_date:
        try:
            reference = parse_reference(args.reference_date)
        except ValueError:
            print("maildue: --reference-date must be YYYY-MM-DD",
                  file=sys.stderr)
            return 2

    entries, warnings = [], []
    for path in files:
        if path == "-":
            raw = stdin_bytes if stdin_bytes is not None \
                else sys.stdin.buffer.read()
            name = "stdin"
        else:
            try:
                with open(path, "rb") as fh:
                    raw = fh.read(20_000_001)  # cap before loading more
            except OSError as exc:
                print("maildue: cannot read %s: %s" % (path, exc),
                      file=sys.stderr)
                return 2
            name = os.path.basename(path)
        for doc_name, doc_ref, text, doc_warnings in load_document(name, raw):
            warnings.extend("%s: %s" % (doc_name, w) for w in doc_warnings)
            entries.extend(extract_entries(
                text, document=doc_name,
                reference=reference or doc_ref or (
                    datetime.now(default_tz).date() if default_tz
                    else date.today()),
                default_tz=default_tz))

    ledger = build_ledger(entries, warnings=sorted(set(warnings)))
    rendered = FORMATS[args.format](ledger)
    if args.out:
        try:
            with open(args.out, "w", encoding="utf-8", newline="") as fh:
                fh.write(rendered)
        except OSError as exc:
            print("maildue: cannot write %s: %s" % (args.out, exc),
                  file=sys.stderr)
            return 2
    else:
        sys.stdout.write(rendered)
    return 0


def main():
    raise SystemExit(run())
