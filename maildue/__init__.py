"""Maildue — never silently guess.

Turns forwarded mail (.eml/.mbox), pasted text and English/Japanese
natural-language notes into an evidence-backed schedule/deadline ledger.
Ambiguous dates and timezone-less times are separated as needs_review
instead of being guessed.
"""

from .dates import extract_entries
from .ingest import load_document
from .ledger import build_ledger
from .model import Entry, Ledger, Source

__all__ = ["Entry", "Ledger", "Source", "build_ledger", "extract_entries",
           "load_document"]
__version__ = "1.0.0"
