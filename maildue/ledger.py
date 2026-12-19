"""Ledger assembly: deduplication, possible duplicates, conflicts."""

from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone

from .model import Ledger, _normalize_title


def _identity(entry):
    when = entry.start.astimezone(timezone.utc).isoformat() \
        if entry.start else (
            entry.start_date.isoformat() if entry.start_date else "")
    end = entry.end.astimezone(timezone.utc).isoformat() \
        if entry.end else (
            entry.end_date.isoformat() if entry.end_date else "")
    return (_normalize_title(entry.title), entry.kind, when, end)


def _tokens(title):
    return set(re.findall(r"[a-z0-9]+|[぀-ヿ一-鿿]", title.lower()))


def build_ledger(entries, warnings=None) -> Ledger:
    ledger = Ledger(warnings=list(warnings or []))
    confirmed = [e for e in entries if e.status == "confirmed"]
    ledger.needs_review = sorted(
        [e for e in entries if e.status != "confirmed"],
        key=lambda e: (e.source.document, e.source.span_start))

    seen = {}
    for entry in sorted(confirmed, key=lambda e: e.sort_key):
        key = _identity(entry)
        if key in seen:
            kept = seen[key]
            kept.merged_sources.append(entry.source)
            ledger.duplicates.append({
                "title": kept.title,
                "when": key[2],
                "kept_from": kept.source.document,
                "merged_from": entry.source.document,
            })
        else:
            seen[key] = entry
            ledger.entries.append(entry)

    # Near duplicates: same start, very similar (but not identical) titles.
    # Reported, never auto-merged -- merging them would be a guess.
    for i, a in enumerate(ledger.entries):
        for b in ledger.entries[i + 1:]:
            if a.sort_key != b.sort_key or a.kind != b.kind:
                continue
            ta, tb = _tokens(a.title), _tokens(b.title)
            if not ta or not tb:
                continue
            jaccard = len(ta & tb) / len(ta | tb)
            if jaccard >= 0.6:
                ledger.possible_duplicates.append({
                    "titles": [a.title, b.title],
                    "when": a.start.isoformat() if a.start else
                            a.start_date.isoformat(),
                    "similarity": round(jaccard, 2),
                })

    # Conflicts: overlapping timed events.  Touching (end == start) is
    # fine, deadlines do not conflict with events, and all-day entries
    # never conflict -- those would be guesses about intent.
    timed = [e for e in ledger.entries
             if e.kind == "event" and e.start is not None and e.end is not None]
    for i, a in enumerate(timed):
        for b in timed[i + 1:]:
            if a.start < b.end and b.start < a.end:
                ledger.conflicts.append({
                    "titles": [a.title, b.title],
                    "overlap_start": max(a.start, b.start).isoformat(),
                    "overlap_end": min(a.end, b.end).isoformat(),
                })
    return ledger


def upcoming(ledger: Ledger, now: datetime, days: int = 14):
    """Confirmed entries starting within [now, now + days]."""
    horizon = now + timedelta(days=days)
    out = []
    for e in ledger.entries:
        start = e.start or datetime(
            e.start_date.year, e.start_date.month, e.start_date.day,
            tzinfo=timezone.utc)
        if now <= start.astimezone(timezone.utc) <= horizon:
            out.append(e)
    return out
