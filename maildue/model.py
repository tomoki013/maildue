"""Data model for Maildue.

The core promise: every extracted item carries its evidence (source span,
rule that fired, confidence) and anything ambiguous is separated into
``needs_review`` instead of being silently guessed.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from typing import Optional


@dataclass
class Source:
    """Where an entry came from: document name plus the exact span."""

    document: str
    span_start: int
    span_end: int
    excerpt: str

    def to_dict(self) -> dict:
        return {
            "document": self.document,
            "span": [self.span_start, self.span_end],
            "excerpt": self.excerpt,
        }


@dataclass
class Entry:
    title: str
    kind: str  # "event" | "deadline"
    status: str  # "confirmed" | "needs_review"
    rule: str
    confidence: float
    source: Source
    start: Optional[datetime] = None  # aware datetime, or None
    start_date: Optional[date] = None  # all-day date, or None
    end: Optional[datetime] = None
    end_date: Optional[date] = None
    timezone_name: Optional[str] = None
    reasons: list = field(default_factory=list)  # why needs_review / flags
    candidates: list = field(default_factory=list)  # ISO strings, if ambiguous
    merged_sources: list = field(default_factory=list)  # duplicate sources

    @property
    def sort_key(self):
        if self.start is not None:
            return (0, self.start.astimezone(timezone.utc).isoformat())
        if self.start_date is not None:
            return (0, self.start_date.isoformat() + "T00:00:00+00:00")
        return (1, "9999")

    @property
    def uid(self) -> str:
        basis = "|".join(
            [
                _normalize_title(self.title),
                self.kind,
                self.start.isoformat() if self.start else "",
                self.start_date.isoformat() if self.start_date else "",
                self.end.isoformat() if self.end else "",
                self.end_date.isoformat() if self.end_date else "",
            ]
        )
        return hashlib.sha256(basis.encode("utf-8")).hexdigest()[:24] + "@maildue"

    def to_dict(self) -> dict:
        return {
            "title": self.title,
            "kind": self.kind,
            "status": self.status,
            "start": self.start.isoformat() if self.start else None,
            "start_date": self.start_date.isoformat() if self.start_date else None,
            "end": self.end.isoformat() if self.end else None,
            "end_date": self.end_date.isoformat() if self.end_date else None,
            "timezone": self.timezone_name,
            "confidence": round(self.confidence, 2),
            "rule": self.rule,
            "reasons": list(self.reasons),
            "candidates": list(self.candidates),
            "source": self.source.to_dict(),
            "merged_sources": [s.to_dict() for s in self.merged_sources],
        }


_WS = re.compile(r"\s+")


def _normalize_title(title: str) -> str:
    return _WS.sub(" ", title.strip().lower()).strip(" .。・-—:：")


@dataclass
class Ledger:
    entries: list = field(default_factory=list)  # confirmed, deduped, sorted
    needs_review: list = field(default_factory=list)
    duplicates: list = field(default_factory=list)  # dicts describing merges
    possible_duplicates: list = field(default_factory=list)
    conflicts: list = field(default_factory=list)  # dicts describing overlaps
    warnings: list = field(default_factory=list)  # ingest-level warnings

    def to_dict(self) -> dict:
        return {
            "entries": [e.to_dict() for e in self.entries],
            "needs_review": [e.to_dict() for e in self.needs_review],
            "duplicates": self.duplicates,
            "possible_duplicates": self.possible_duplicates,
            "conflicts": self.conflicts,
            "warnings": self.warnings,
            "stats": {
                "confirmed": len(self.entries),
                "needs_review": len(self.needs_review),
                "duplicates_merged": len(self.duplicates),
                "conflicts": len(self.conflicts),
            },
        }
