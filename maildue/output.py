"""Outputs: JSON, human digest, iCalendar (RFC 5545) and static HTML."""

from __future__ import annotations

import html
import json
from datetime import datetime, timedelta, timezone


def to_json(ledger) -> str:
    return json.dumps(ledger.to_dict(), ensure_ascii=False, indent=2) + "\n"


def _when(entry) -> str:
    if entry.start is not None:
        text = entry.start.strftime("%Y-%m-%d %H:%M %Z").strip()
        if entry.end is not None:
            text += " – " + entry.end.strftime("%H:%M %Z").strip()
        return text
    if entry.start_date is not None:
        text = entry.start_date.isoformat() + " (all day)"
        if entry.end_date is not None:
            text += " – " + entry.end_date.isoformat()
        return text
    return "(no exact date)"


def to_digest(ledger) -> str:
    lines = ["Maildue digest — never silently guess", "=" * 38, ""]
    lines.append("Confirmed (%d)" % len(ledger.entries))
    lines.append("-" * 38)
    if not ledger.entries:
        lines.append("  (none)")
    for e in ledger.entries:
        mark = "⏰" if e.kind == "deadline" else "📅"
        lines.append("%s %s  %s" % (mark, _when(e), _sanitize(e.title)))
        lines.append("     rule=%s confidence=%.2f source=%s %r"
                     % (e.rule, e.confidence, e.source.document,
                        e.source.excerpt))
        if e.reasons:
            lines.append("     flags=%s" % ", ".join(e.reasons))
        if e.merged_sources:
            lines.append("     (+%d duplicate source(s) merged)"
                         % len(e.merged_sources))
    lines += ["", "Needs review (%d) — not guessed" % len(ledger.needs_review),
              "-" * 38]
    if not ledger.needs_review:
        lines.append("  (none)")
    for e in ledger.needs_review:
        lines.append("? %s  %s" % (_when(e), e.title))
        lines.append("     reasons=%s" % ", ".join(e.reasons))
        if e.candidates:
            lines.append("     candidates=%s" % ", ".join(e.candidates))
        lines.append("     source=%s %r" % (e.source.document, e.source.excerpt))
    if ledger.conflicts:
        lines += ["", "Conflicts (%d)" % len(ledger.conflicts), "-" * 38]
        for c in ledger.conflicts:
            lines.append("⚠ %s overlaps %s (%s – %s)"
                         % (c["titles"][0], c["titles"][1],
                            c["overlap_start"], c["overlap_end"]))
    if ledger.possible_duplicates:
        lines += ["", "Possible duplicates (%d) — kept separate"
                  % len(ledger.possible_duplicates), "-" * 38]
        for p in ledger.possible_duplicates:
            lines.append("~ %r vs %r at %s (similarity %.2f)"
                         % (p["titles"][0], p["titles"][1], p["when"],
                            p["similarity"]))
    if ledger.warnings:
        lines += ["", "Warnings", "-" * 38]
        lines += ["! " + w for w in ledger.warnings]
    return "\n".join(lines) + "\n"


import re as _re

_CONTROL_RE = _re.compile(
    "[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\u202a-\u202e\u2066-\u2069]")


def _sanitize(text: str) -> str:
    return _CONTROL_RE.sub("", text)


def _ics_escape(text: str) -> str:
    text = _sanitize(text)
    # Order matters: backslash first.  CR/LF can never inject a new
    # property because they are escaped here, not passed through.
    return (text.replace("\\", "\\\\").replace(";", "\\;")
            .replace(",", "\\,").replace("\r\n", "\\n")
            .replace("\n", "\\n").replace("\r", "\\n"))


def _ics_fold(line: str) -> str:
    """Fold to <=75 octets per RFC 5545, never splitting a UTF-8 char."""
    out, current = [], ""
    for ch in line:
        if len((current + ch).encode("utf-8")) > 75:
            out.append(current)
            current = " " + ch
        else:
            current += ch
    out.append(current)
    return "\r\n".join(out)


def to_ics(ledger, dtstamp=None) -> str:
    """Confirmed entries only; needs_review items are never exported."""
    if dtstamp is None:
        dtstamp = datetime.now(timezone.utc)
    stamp = dtstamp.astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    lines = ["BEGIN:VCALENDAR", "VERSION:2.0",
             "PRODID:-//Maildue//Precision//EN", "CALSCALE:GREGORIAN"]
    for e in ledger.entries:
        lines.append("BEGIN:VEVENT")
        lines.append("UID:" + e.uid)
        lines.append("DTSTAMP:" + stamp)
        if e.start is not None:
            lines.append("DTSTART:" + e.start.astimezone(timezone.utc)
                         .strftime("%Y%m%dT%H%M%SZ"))
            if e.end is not None:  # never invent an end time
                lines.append("DTEND:" + e.end.astimezone(timezone.utc)
                             .strftime("%Y%m%dT%H%M%SZ"))
        else:
            lines.append("DTSTART;VALUE=DATE:"
                         + e.start_date.strftime("%Y%m%d"))
            end_date = (e.end_date or e.start_date) + timedelta(days=1)
            lines.append("DTEND;VALUE=DATE:" + end_date.strftime("%Y%m%d"))
        summary = ("[Deadline] " if e.kind == "deadline" else "") + e.title
        lines.append("SUMMARY:" + _ics_escape(summary))
        lines.append("DESCRIPTION:" + _ics_escape(
            "rule=%s confidence=%.2f source=%s excerpt=%s"
            % (e.rule, e.confidence, e.source.document, e.source.excerpt)))
        lines.append("END:VEVENT")
    lines.append("END:VCALENDAR")
    return "\r\n".join(_ics_fold(line) for line in lines) + "\r\n"


def to_html(ledger, title="Maildue demo") -> str:
    """Self-contained static demo page.  All user text is escaped."""
    def rows(entries, review=False):
        out = []
        for e in entries:
            extra = ""
            if review:
                extra = "<br><span class=reason>%s</span>" % html.escape(
                    ", ".join(e.reasons))
                if e.candidates:
                    extra += "<br><span class=cand>candidates: %s</span>" % \
                        html.escape(", ".join(e.candidates))
            out.append(
                "<tr><td>%s</td><td>%s%s</td><td>%s</td><td>%.2f</td>"
                "<td><code>%s</code><br><small>%s</small></td></tr>"
                % (html.escape(_when(e)), html.escape(e.title), extra,
                   html.escape(e.kind), e.confidence,
                   html.escape(e.source.excerpt),
                   html.escape(e.source.document)))
        return "\n".join(out) or "<tr><td colspan=5>(none)</td></tr>"

    conflicts = "".join(
        "<li>⚠ %s overlaps %s</li>" % (html.escape(c["titles"][0]),
                                        html.escape(c["titles"][1]))
        for c in ledger.conflicts)
    return """<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>%s</title>
<style>
body{font-family:system-ui,sans-serif;margin:2rem auto;max-width:960px;
padding:0 1rem;line-height:1.5;color:#1a1a2e;background:#fafafa}
h1{margin-bottom:.2rem}.sub{color:#555;margin-top:0}
table{border-collapse:collapse;width:100%%;margin:1rem 0;background:#fff}
th,td{border:1px solid #ddd;padding:.5rem;text-align:left;vertical-align:top}
th{background:#1a1a2e;color:#fff}.reason{color:#b00020}.cand{color:#555}
code{background:#f0f0f5;padding:.1rem .3rem;border-radius:3px}
.review{border-left:6px solid #b00020}.ok{border-left:6px solid #1b7f4d}
</style></head><body>
<h1>Maildue — never silently guess</h1>
<p class="sub">Messy mail and notes in; an evidence-backed ledger out.
Ambiguous items are separated for review instead of being guessed.
Generated from the bundled sample inbox; no API key, no network.</p>
<h2>Confirmed (%d)</h2>
<table class="ok"><tr><th>When</th><th>Title</th><th>Kind</th>
<th>Conf.</th><th>Evidence (source span)</th></tr>
%s</table>
<h2>Needs review (%d) — not guessed</h2>
<table class="review"><tr><th>When</th><th>Title</th><th>Kind</th>
<th>Conf.</th><th>Evidence (source span)</th></tr>
%s</table>
%s
<p><small>Precision lane · Code Olympics Winter Championship 2026 ·
Python 3 standard library only · tests: <code>python3 -m unittest</code></small></p>
</body></html>
""" % (html.escape(title), len(ledger.entries), rows(ledger.entries),
       len(ledger.needs_review), rows(ledger.needs_review, review=True),
       ("<h2>Conflicts</h2><ul>%s</ul>" % conflicts) if conflicts else "")
