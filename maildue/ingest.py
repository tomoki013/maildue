"""Ingestion: .eml, .mbox and plain text.  Broken input never crashes."""

from __future__ import annotations

import email
import email.policy
import email.utils
import html
import re
from datetime import date, datetime

MAX_FILE_BYTES = 5_000_000
MAX_MESSAGES = 1000

_TAG_RE = re.compile(r"<[^>]+>")
_SCRIPT_RE = re.compile(r"<(script|style)[^>]*>.*?(?:</\1>|$)",
                        re.IGNORECASE | re.DOTALL)


def _decode_header(value):
    if value is None:
        return ""
    try:
        return str(value).strip()
    except Exception:
        return ""


def _body_text(msg):
    """Best-effort plain text from a (possibly broken) email message."""
    texts, htmls = [], []
    try:
        parts = msg.walk() if msg.is_multipart() else [msg]
        for part in parts:
            try:
                ctype = part.get_content_type()
            except Exception:
                continue
            if ctype not in ("text/plain", "text/html"):
                continue
            try:
                if part.get_content_disposition() == "attachment":
                    continue
            except Exception:
                pass
            try:
                payload = part.get_payload(decode=True)
            except Exception:
                payload = None
            if payload is None:
                raw = part.get_payload()
                payload = raw.encode("utf-8", "replace") if isinstance(raw, str) else b""
            charset = part.get_content_charset() or "utf-8"
            try:
                text = payload.decode(charset, errors="replace")
            except (LookupError, UnicodeDecodeError):
                text = payload.decode("utf-8", errors="replace")
            (texts if ctype == "text/plain" else htmls).append(text)
    except Exception:
        pass
    if texts:
        return "\n".join(texts)
    if htmls:
        stripped = _SCRIPT_RE.sub(" ", htmls[0])
        stripped = re.sub(r"(?i)<br\s*/?>|</p>|</div>|</li>", "\n", stripped)
        return html.unescape(_TAG_RE.sub(" ", stripped))
    return ""


def parse_eml(raw: bytes):
    """Return (subject, reference_date_or_None, body_text, warnings)."""
    warnings = []
    if len(raw) > MAX_FILE_BYTES:
        raw = raw[:MAX_FILE_BYTES]
        warnings.append("message_truncated_at_%d_bytes" % MAX_FILE_BYTES)
    try:
        msg = email.message_from_bytes(raw, policy=email.policy.default)
    except Exception:
        return "", None, raw.decode("utf-8", errors="replace"), \
            warnings + ["unparseable_email_headers"]
    subject = _decode_header(msg.get("Subject"))
    reference = None
    date_header = msg.get("Date")
    if date_header:
        try:
            parsed = email.utils.parsedate_to_datetime(str(date_header))
            if parsed is not None:
                reference = parsed.date()
        except (TypeError, ValueError):
            warnings.append("unparseable_date_header")
    body = _body_text(msg)
    if subject:
        # The subject often carries the date; scan it as its own line.
        body = subject + "\n" + body
    return subject, reference, body, warnings


def split_mbox(raw: bytes):
    """Split an mbox into raw messages without trusting its structure."""
    if len(raw) > MAX_FILE_BYTES * 4:
        raw = raw[:MAX_FILE_BYTES * 4]
    chunks = re.split(
        rb"(?m)^From \S+ (?:Mon|Tue|Wed|Thu|Fri|Sat|Sun) [^\n]*\n", raw)
    messages = [c for c in chunks if c.strip()]
    warnings = []
    if len(messages) > MAX_MESSAGES:
        messages = messages[:MAX_MESSAGES]
        warnings.append("mbox_truncated_at_%d_messages" % MAX_MESSAGES)
    return messages, warnings


def load_document(name: str, raw: bytes):
    """Yield (document_name, reference_or_None, text, warnings) tuples."""
    lower = name.lower()
    if lower.endswith(".mbox"):
        messages, warnings = split_mbox(raw)
        for i, chunk in enumerate(messages, start=1):
            subject, reference, body, w = parse_eml(chunk)
            yield ("%s#%d" % (name, i), reference, body, warnings + w)
    elif lower.endswith(".eml"):
        subject, reference, body, warnings = parse_eml(raw)
        yield (name, reference, body, warnings)
    else:
        warnings = []
        if len(raw) > MAX_FILE_BYTES:
            raw = raw[:MAX_FILE_BYTES]
            warnings.append("file_truncated_at_%d_bytes" % MAX_FILE_BYTES)
        yield (name, None, raw.decode("utf-8", errors="replace"), warnings)


def parse_reference(value: str) -> date:
    """Parse a --reference-date value strictly (YYYY-MM-DD)."""
    return datetime.strptime(value, "%Y-%m-%d").date()
