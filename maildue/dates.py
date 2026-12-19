"""Natural-language date/time extraction (English + Japanese).

Design rule: *never silently guess*. Anything a careful human would have
to guess at -- an ambiguous ``03/04``, a bare weekday, a time with no
timezone, a local time that does not exist during a DST jump -- is returned
as ``needs_review`` with machine-readable ``reasons`` and, where possible,
the ``candidates`` a human would choose between.
"""

from __future__ import annotations

import calendar
import re
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

from .model import Entry, Source

MAX_TEXT_CHARS = 1_000_000
MIN_YEAR, MAX_YEAR = 1970, 2100

# Abbreviations with exactly one common meaning. CST (China/Central) and
# IST (India/Ireland/Israel) are deliberately absent: they are ambiguous.
def _fixed(hours):
    return timezone(timedelta(hours=hours))


# Abbreviations denote fixed offsets: EST is UTC-5 even in July.  Use an
# IANA name (America/New_York) when DST semantics are intended.
TZ_ABBREV = {
    "UTC": timezone.utc, "GMT": timezone.utc, "Z": timezone.utc,
    "JST": _fixed(9), "KST": _fixed(9),
    "EST": _fixed(-5), "EDT": _fixed(-4),
    "PST": _fixed(-8), "PDT": _fixed(-7),
    "CET": _fixed(1), "CEST": _fixed(2),
}
TZ_ABBREV_NAMES = {"JST": "Asia/Tokyo", "KST": "Asia/Seoul"}
AMBIGUOUS_TZ = {"CST", "IST", "BST", "AST"}

MONTHS = {
    m.lower(): i
    for i, m in enumerate(
        ["January", "February", "March", "April", "May", "June", "July",
         "August", "September", "October", "November", "December"], start=1)
}
MONTHS.update({m[:3].lower(): i for m, i in list(MONTHS.items())})
MONTHS["sept"] = 9

WEEKDAYS_EN = {
    "monday": 0, "tuesday": 1, "wednesday": 2, "thursday": 3,
    "friday": 4, "saturday": 5, "sunday": 6,
    "mon": 0, "tue": 1, "tues": 1, "wed": 2, "thu": 3, "thur": 3,
    "thurs": 3, "fri": 4, "sat": 5, "sun": 6,
}
WEEKDAYS_JP = {"月": 0, "火": 1, "水": 2, "木": 3, "金": 4, "土": 5, "日": 6}

DEADLINE_RE = re.compile(
    r"\b(by|due|deadline|submit by|no later than)\b|までに|(?:日|月)まで|締め?切り?|期限|必着",
    re.IGNORECASE,
)

_TIME = (
    r"(?:(?P<h>\d{1,2}):(?P<mi>\d{2})(?::(?P<sec>\d{2}))?\s*(?P<ampm>[AaPp]\.?[Mm]\.?(?![A-Za-z]))?"
    r"|(?P<h2>\d{1,2})\s*(?P<ampm2>[AaPp]\.?[Mm]\.?(?![A-Za-z]))"
    r"|at\s+(?P<h3>\d{1,2})(?![\d:])"
    r"|(?P<jp_ampm>午前|午後)?\s*(?P<jph>\d{1,2})時(?![間])"
    r"(?:(?P<jpmi>\d{1,2})分|(?P<half>半))?)"
)
_TZ = (r"(?P<tz>[A-Za-z_]+/[A-Za-z_]+|(?:UTC|GMT)[+-]\d{1,2}(?::?\d{2})?"
       r"|Z|UTC|GMT|JST|KST|EST|EDT|PST|PDT|CET|CEST|CST|IST|BST|AST"
       r"|\+\d{2}:?\d{2}|(?<=\s)-\d{2}:?\d{2})")
# Optional trailing " [time] [tz] [range-sep time [tz]]" after a date.
_TAIL = (
    r"(?:[ T,、の]*(?:[（(][月火水木金土日][）)])?\s*(?:at\s+)?" + _TIME + r")?"
    r"(?:\s*" + _TZ + r")?"
    r"(?:\s*(?:[-–—~〜]|から)\s*(?:(?P<end_next_day>翌日)\s*)?"
    + _TIME.replace("(?P<", "(?P<e_")
    + r"(?:\s*(?P<etz>[A-Za-z_]+/[A-Za-z_]+|(?:UTC|GMT)[+-]\d{1,2}(?::?\d{2})?"
      r"|Z|UTC|GMT|JST|KST|EST|EDT|PST|PDT|CET|CEST|CST|IST"
      r"|BST|AST|\+\d{2}:?\d{2}|(?<=\s)-\d{2}:?\d{2}))?"
    r"(?:\s*まで)?)?"
)


class _Match:
    __slots__ = ("start", "end", "priority", "build")

    def __init__(self, start, end, priority, build):
        self.start, self.end = start, end
        self.priority, self.build = priority, build


def _time_from_groups(g, prefix=""):
    """Return (hour, minute, second) or raise ValueError for invalid times.

    24:00 is accepted (common in Japanese schedules) and means midnight at
    the end of the day; the caller rolls the date forward.
    """
    def get(name):
        return g.get(prefix + name)

    if get("h3") is not None:
        raise ValueError("hour without minutes or am/pm")
    if get("jph") is not None:
        hour, minute, second = int(get("jph")), int(get("jpmi") or 0), 0
        if get("jp_ampm") and not 1 <= hour <= 12:
            raise ValueError("hour out of range for 午前/午後")
        if get("half"):
            minute = 30
        if get("jp_ampm") == "午後" and hour < 12:
            hour += 12
        elif get("jp_ampm") == "午前" and hour == 12:
            hour = 0
    elif get("h2") is not None:
        hour, minute, second = int(get("h2")), 0, 0
        if not 1 <= hour <= 12:
            raise ValueError("hour out of range for am/pm")
        ampm = get("ampm2").lower().replace(".", "")
        if ampm == "pm" and hour < 12:
            hour += 12
        elif ampm == "am" and hour == 12:
            hour = 0
    elif get("h") is not None:
        hour, minute = int(get("h")), int(get("mi"))
        second = int(get("sec") or 0)
        ampm = (get("ampm") or "").lower().replace(".", "")
        if ampm == "pm" and hour < 12:
            hour += 12
        elif ampm == "am" and hour == 12:
            hour = 0
        elif ampm and hour > 12:
            raise ValueError("hour > 12 with am/pm")
    else:
        return None
    if minute > 59 or second > 59:
        raise ValueError("minute/second out of range")
    if hour == 24 and minute == 0 and second == 0:
        return (24, 0, 0)
    if hour > 23:
        raise ValueError("hour out of range")
    return (hour, minute, second)


def _tz_from_token(tok):
    """Return (tzinfo, name) or (None, reason) for ambiguous tokens."""
    if tok is None:
        return None, None
    tok = tok.strip()
    if tok.upper() in AMBIGUOUS_TZ:
        return None, "ambiguous_timezone_abbreviation:" + tok
    if tok.upper() in TZ_ABBREV:
        tz = TZ_ABBREV[tok.upper()]
        return tz, TZ_ABBREV_NAMES.get(tok.upper(), tok.upper())
    if "/" in tok:  # IANA name, e.g. America/New_York (DST-aware)
        try:
            tz = ZoneInfo(tok)
        except Exception:
            return None, "unknown_timezone:" + tok
        return tz, tok
    m = re.fullmatch(r"(?:UTC|GMT)([+-])(\d{1,2})(?::?(\d{2}))?", tok,
                     re.IGNORECASE)
    if m:
        sign = 1 if m.group(1) == "+" else -1
        hours, minutes = int(m.group(2)), int(m.group(3) or 0)
        if hours > 14 or minutes > 59 or (hours == 14 and minutes):
            return None, "invalid_utc_offset:" + tok
        return timezone(sign * timedelta(hours=hours, minutes=minutes)), tok
    m = re.fullmatch(r"([+-])(\d{2}):?(\d{2})", tok)
    if m:
        sign = 1 if m.group(1) == "+" else -1
        hours, minutes = int(m.group(2)), int(m.group(3))
        if hours > 14 or minutes > 59 or (hours == 14 and minutes):
            return None, "invalid_utc_offset:" + tok
        offset = timedelta(hours=hours, minutes=minutes)
        return timezone(sign * offset), tok
    return None, "unknown_timezone:" + tok


def _localize(d, t, tz):
    """Attach tz to a naive date+time, detecting DST gaps and folds."""
    naive = datetime.combine(d, t)
    aware0 = naive.replace(tzinfo=tz, fold=0)
    aware1 = naive.replace(tzinfo=tz, fold=1)
    if aware0.utcoffset() != aware1.utcoffset():
        round_trip = aware0.astimezone(timezone.utc).astimezone(tz)
        if round_trip.replace(tzinfo=None) != naive:
            return aware0, "nonexistent_local_time_dst_gap"
        return aware0, "ambiguous_local_time_dst_fold"
    return aware0, None


def _roll(t):
    """(24, 0, 0) -> next day 00:00; anything else stays."""
    if t[0] == 24:
        return 1, time(0, 0)
    return 0, time(t[0], t[1], t[2])


def _clean_title(line, span, title_hint, all_spans=None):
    spans = sorted(all_spans or [span])
    pieces, pos = [], 0
    for a, b in spans:
        pieces.append(line[pos:a])
        pos = max(pos, b)
    pieces.append(line[pos:])
    text = " ".join(pieces)
    text = DEADLINE_RE.sub(" ", text)
    text = re.sub(r"^\s*[-*•>・#\d.)\]]+\s*", "", text)
    text = re.sub(r"\s+", " ", text).strip(" .。・-—:：,、()（）[]【】")
    text = re.sub(r"^(also|and|resending|reminder)[:,]?\s+", "", text,
                  flags=re.IGNORECASE)
    text = re.sub(r"^(から|に|は|が|を)\s*", "", text)
    for _ in range(3):
        cleaned = re.sub(
            r"(は|が|を|に|の|で|と|から|まで|on|at|by|due|is|are|the)$",
            "", text).strip(" .。・-—:：,、")
        if cleaned == text:
            break
        text = cleaned
    if not text:
        text = (title_hint or "Untitled").strip()
    return text[:200]


def _make_entry(line, line_offset, document, title_hint, kind, span, *,
                rule, confidence, start_date=None, end_date=None,
                start_time=None, end_time=None, tz_token=None,
                end_tz_token=None, end_next_day=False, default_tz=None,
                reasons=None, candidates=None, force_review=False,
                all_spans=None):
    reasons = list(reasons or [])
    title = _clean_title(line, span, title_hint, all_spans)
    src = Source(document, line_offset + span[0], line_offset + span[1],
                 line[span[0]:span[1]])
    entry = Entry(title=title, kind=kind, status="confirmed", rule=rule,
                  confidence=confidence, source=src,
                  candidates=list(candidates or []))
    if start_date is None:
        entry.status = "needs_review"
        entry.reasons = reasons or ["no_exact_date"]
        return entry
    if not (MIN_YEAR <= start_date.year <= MAX_YEAR):
        reasons.append("implausible_year")
        force_review = True
    if start_time is None:
        entry.start_date = start_date
        entry.end_date = end_date
        entry.reasons = reasons
        if force_review:
            entry.status = "needs_review"
        return entry
    # Timed entry: timezone from text or explicit default, never assumed.
    if tz_token is None and end_tz_token is not None:
        tz_token = end_tz_token
        reasons.append("timezone_from_range_end")
    tz, tz_name_or_reason = _tz_from_token(tz_token)
    tz_name = None
    if tz is not None:
        tz_name = tz_name_or_reason
    elif tz_token is not None:
        reasons.append(tz_name_or_reason)
        force_review = True
    elif default_tz is not None:
        tz = default_tz
        tz_name = getattr(default_tz, "key", str(default_tz))
        reasons.append("timezone_assumed_from_option")
        confidence = min(confidence, 0.82)
    else:
        reasons.append("time_without_timezone")
        entry.candidates = entry.candidates or [
            datetime.combine(start_date, _roll(start_time)[1]).isoformat()]
        entry.start_date = start_date
        entry.status = "needs_review"
        entry.reasons = reasons
        entry.confidence = min(confidence, 0.5)
        return entry
    if tz is None:  # ambiguous abbreviation: keep wall-clock candidate
        entry.candidates = entry.candidates or [
            datetime.combine(start_date, _roll(start_time)[1]).isoformat()]
        entry.start_date = start_date
        entry.status = "needs_review"
        entry.reasons = reasons
        entry.confidence = min(confidence, 0.5)
        return entry
    day_shift, wall = _roll(start_time)
    aware, dst_reason = _localize(
        start_date + timedelta(days=day_shift), wall, tz)
    if dst_reason:
        reasons.append(dst_reason)
        force_review = True
        entry.candidates = entry.candidates or [aware.isoformat()]
    entry.start = aware
    entry.timezone_name = tz_name
    if end_date is not None and end_time is None and start_time is not None:
        reasons.append("time_ambiguous_across_date_range")
        force_review = True
    if end_time is not None:
        etz, etz_reason = _tz_from_token(end_tz_token)
        if end_tz_token is not None and etz is None:
            reasons.append(etz_reason)
            force_review = True
        etz = etz or tz
        eday = end_date or start_date
        if end_next_day:
            eday = eday + timedelta(days=1)
        eshift, ewall = _roll(end_time)
        eaware, ereason = _localize(eday + timedelta(days=eshift), ewall, etz)
        if ereason:
            reasons.append(ereason)
            force_review = True
        entry.end = eaware
        if eaware <= aware:
            reasons.append("end_not_after_start")
            force_review = True
    elif end_date is not None:
        entry.end_date = end_date
    entry.reasons = reasons
    entry.confidence = confidence
    if force_review:
        entry.status = "needs_review"
    return entry


def _safe_date(y, m, d):
    try:
        return date(y, m, d)
    except ValueError:
        return None


def _infer_year(month, day, reference):
    """Month/day with no year. Returns (date, reasons, force_review)."""
    cand = _safe_date(reference.year, month, day)
    if cand is None:
        for y in range(reference.year, reference.year + 5):
            cand = _safe_date(y, month, day)
            if cand:
                return cand, ["year_inferred", "leap_day_without_year"], True
        return None, ["invalid_date"], True
    if cand >= reference:
        return cand, ["year_inferred"], False
    nxt = _safe_date(reference.year + 1, month, day)
    if nxt is None:
        return cand, ["year_inferred", "date_in_past"], True
    return nxt, ["year_inferred", "rolled_to_next_year"], True


def _tail_parts(g):
    """Extract (start_time, end_time, tz, end_tz, end_next_day, error)."""
    _inherit_ampm(None, g)
    try:
        start_time = _time_from_groups(g)
        end_time = _time_from_groups(g, "e_")
    except ValueError as exc:
        return None, None, None, None, False, "invalid_time:" + str(exc)
    return (start_time, end_time, g.get("tz"), g.get("etz"),
            bool(g.get("end_next_day")), None)


def _inherit_ampm(line, g):
    """'3:00-5:00 PM' / '午後3時〜5時': share the am/pm marker, flagged.

    Returns a reason string when inheritance was applied by rewriting the
    group dict before _tail_parts reads it, else None.
    """
    start_ampm = g.get("ampm") or g.get("ampm2") or g.get("jp_ampm")
    end_ampm = g.get("e_ampm") or g.get("e_ampm2") or g.get("e_jp_ampm")
    if end_ampm and not start_ampm and (g.get("h") or g.get("jph")):
        if g.get("h"):
            g["ampm"] = end_ampm
        else:
            g["jp_ampm"] = end_ampm
        return "ampm_inherited_from_range_end"
    if start_ampm and not end_ampm and (g.get("e_h") or g.get("e_jph")):
        if g.get("e_h"):
            g["e_ampm"] = start_ampm
        else:
            g["e_jp_ampm"] = start_ampm
        return "ampm_inherited_from_range_start"
    return None


def _collect_matches(line, reference):
    matches = []

    def add(pattern, priority, builder, flags=re.IGNORECASE):
        for m in re.finditer(pattern, line, flags):
            matches.append(_Match(m.start(), m.end(), priority,
                                  lambda m=m, b=builder: b(m)))

    # 1. ISO / YMD dates: 2026-12-25, 2026/12/25, 2026年12月25日
    def iso(m):
        g = m.groupdict()
        d = _safe_date(int(g["y"]), int(g["mo"]), int(g["d"]))
        st, et, tz, etz, nd, err = _tail_parts(g)
        if d is None:
            return dict(rule="iso_date", confidence=0.1, start_date=None,
                        reasons=["invalid_date"], force_review=True)
        if err:
            return dict(rule="iso_date", confidence=0.1, start_date=d,
                        reasons=[err], force_review=True)
        end_d = None
        if g.get("ey"):
            end_d = _safe_date(int(g["ey"]), int(g["emo"]), int(g["ed"]))
            if end_d is None or end_d < d:
                return dict(rule="iso_date_range", confidence=0.2,
                            start_date=d, reasons=["invalid_date_range"],
                            force_review=True)
        return dict(rule="iso_date", confidence=0.97, start_date=d,
                    end_date=end_d, start_time=st, end_time=et, tz_token=tz,
                    end_tz_token=etz, end_next_day=nd)

    add(r"(?<!\d)(?P<y>\d{4})[-/](?P<mo>\d{1,2})[-/](?P<d>\d{1,2})(?!\d)"
        r"(?:\s*(?:[-–—~〜]|から)\s*(?P<ey>\d{4})[-/](?P<emo>\d{1,2})"
        r"[-/](?P<ed>\d{1,2}))?" + _TAIL, 1, iso)
    add(r"(?<!\d)(?P<y>\d{4})年(?P<mo>\d{1,2})月(?P<d>\d{1,2})日"
        r"(?:\s*(?:[-–—~〜]|から)\s*(?:(?P<ey>\d{4})年)?"
        r"(?:(?P<emo>\d{1,2})月)?(?P<ed>\d{1,2})日)?" + _TAIL, 1, _jp_ymd)

    # 2. English month names: December 25, 2026 / 25 Dec 2026 / Dec 25
    mon = (r"(?P<mon>January|February|March|April|May|June|July|August"
           r"|September|October|November|December|Jan|Feb|Mar|Apr|Jun|Jul"
           r"|Aug|Sept|Sep|Oct|Nov|Dec)\.?")

    def en_month(m):
        g = m.groupdict()
        month = MONTHS[g["mon"].lower().rstrip(".")]
        day = int(g["d"])
        st, et, tz, etz, nd, err = _tail_parts(g)
        if g.get("y"):
            d = _safe_date(int(g["y"]), month, day)
            if d is None:
                return dict(rule="english_month_date", confidence=0.1,
                            start_date=None, reasons=["invalid_date"],
                            force_review=True)
            reasons, review, conf = [], False, 0.95
        else:
            d, reasons, review = _infer_year(month, day, reference)
            conf = 0.8
            if d is None:
                return dict(rule="english_month_date", confidence=0.1,
                            start_date=None, reasons=reasons,
                            force_review=True)
        if err:
            return dict(rule="english_month_date", confidence=0.1,
                        start_date=d, reasons=[err], force_review=True)
        end_d = None
        if g.get("ed"):
            end_d = _safe_date(d.year, month, int(g["ed"]))
            if end_d is None or end_d < d:
                return dict(rule="english_month_date", confidence=0.2,
                            start_date=d, reasons=["invalid_date_range"],
                            force_review=True)
        return dict(rule="english_month_date", confidence=conf, start_date=d,
                    end_date=end_d,
                    start_time=st, end_time=et, tz_token=tz,
                    end_tz_token=etz, end_next_day=nd, reasons=reasons,
                    force_review=review)

    add(mon + r"\s+(?P<d>\d{1,2})(?!\d)(?:st|nd|rd|th)?"
        r"(?:\s*[-–—~〜]\s*(?P<ed>\d{1,2})(?!\d)(?:st|nd|rd|th)?)?"
        r"(?:,?\s+(?P<y>\d{4})(?!\d))?" + _TAIL, 2, en_month)
    add(r"(?<!\d)(?P<d>\d{1,2})(?!\d)(?:st|nd|rd|th)?\s+" + mon
        + r"(?:,?\s+(?P<y>\d{4})(?!\d))?" + _TAIL, 2, en_month)

    # 3. Japanese month/day without year: 12月25日
    def jp_md(m):
        g = m.groupdict()
        d, reasons, review = _infer_year(int(g["mo"]), int(g["d"]), reference)
        st, et, tz, etz, nd, err = _tail_parts(g)
        if d is None:
            return dict(rule="japanese_month_day", confidence=0.1,
                        start_date=None, reasons=reasons, force_review=True)
        if err:
            return dict(rule="japanese_month_day", confidence=0.1,
                        start_date=d, reasons=[err], force_review=True)
        end_d = None
        if g.get("ed"):
            end_d = _safe_date(d.year, int(g.get("emo") or g["mo"]),
                               int(g["ed"]))
            if end_d is None or end_d < d:
                return dict(rule="japanese_month_day", confidence=0.2,
                            start_date=d, reasons=["invalid_date_range"],
                            force_review=True)
        return dict(rule="japanese_month_day", confidence=0.8, start_date=d,
                    end_date=end_d,
                    start_time=st, end_time=et, tz_token=tz,
                    end_tz_token=etz, end_next_day=nd, reasons=reasons,
                    force_review=review)

    add(r"(?P<mo>\d{1,2})月(?P<d>\d{1,2})日"
        r"(?:\s*[-–—~〜から]+\s*(?:(?P<emo>\d{1,2})月)?(?P<ed>\d{1,2})日)?"
        + _TAIL, 3, jp_md)

    # 4. Numeric slash dates: 03/04/2026 is ambiguous; 25/12/2026 is not.
    def slash(m):
        g = m.groupdict()
        a, b = int(g["a"]), int(g["b"])
        year = int(g["y"]) if g.get("y") else None
        st, et, tz, etz, nd, err = _tail_parts(g)
        if a > 12 and b <= 12:
            month, day, rule = b, a, "numeric_dmy_unambiguous"
        elif b > 12 and a <= 12:
            month, day, rule = a, b, "numeric_mdy_unambiguous"
        elif a <= 12 and b <= 12:
            cands = []
            for mo, da in ((a, b), (b, a)):
                if year:
                    d = _safe_date(year, mo, da)
                else:
                    d, _, _ = _infer_year(mo, da, reference)
                if d and d.isoformat() not in cands:
                    cands.append(d.isoformat())
            return dict(rule="numeric_slash_ambiguous", confidence=0.4,
                        start_date=None,
                        reasons=["ambiguous_day_month_order"],
                        candidates=cands, force_review=True)
        else:
            return dict(rule="numeric_slash", confidence=0.1, start_date=None,
                        reasons=["invalid_date"], force_review=True)
        if year:
            d = _safe_date(year, month, day)
            reasons, review, conf = [], False, 0.85
        else:
            d, reasons, review = _infer_year(month, day, reference)
            conf = 0.75
        if d is None:
            return dict(rule=rule, confidence=0.1, start_date=None,
                        reasons=["invalid_date"], force_review=True)
        if err:
            return dict(rule=rule, confidence=0.1, start_date=d,
                        reasons=[err], force_review=True)
        return dict(rule=rule, confidence=conf, start_date=d, start_time=st,
                    end_time=et, tz_token=tz, end_tz_token=etz,
                    end_next_day=nd, reasons=reasons, force_review=review)

    add(r"(?<![\d/])(?P<a>\d{1,2})/(?P<b>\d{1,2})(?:/(?P<y>\d{4}))?(?![\d/])"
        + _TAIL, 4, slash)


    # 4b. Japanese era years: 令和7年12月25日 = 2025-12-25.
    def era(m):
        g = m.groupdict()
        base = {"令和": 2018, "平成": 1988, "昭和": 1925}[g["era"]]
        d = _safe_date(base + int(g["ey2"]), int(g["mo"]), int(g["d"]))
        st, et, tz, etz, nd, err = _tail_parts(g)
        if d is None:
            return dict(rule="japanese_era_date", confidence=0.1,
                        start_date=None, reasons=["invalid_date"],
                        force_review=True)
        if err:
            return dict(rule="japanese_era_date", confidence=0.1,
                        start_date=d, reasons=[err], force_review=True)
        return dict(rule="japanese_era_date", confidence=0.95, start_date=d,
                    start_time=st, end_time=et, tz_token=tz,
                    end_tz_token=etz, end_next_day=nd,
                    reasons=["era_year_converted"])

    add(r"(?P<era>令和|平成|昭和)(?P<ey2>\d{1,2})年(?P<mo>\d{1,2})月"
        r"(?P<d>\d{1,2})日" + _TAIL, 1, era)

    # 4c. Month-only mentions are vague, never a guessed day.
    def month_only(m):
        return dict(rule="month_only", confidence=0.3, start_date=None,
                    reasons=["vague_period"], candidates=[],
                    force_review=True)

    add(mon + r"\s+(?P<y>\d{4})(?!\d)", 8, month_only)
    add(r"(?<!\d)\d{4}年\d{1,2}月(?!\d)", 8, month_only)
    add(r"(?<!\d)\d{4}-\d{2}(?![-\d])", 8, month_only)

    # 5. Relative days, English and Japanese.
    rel = [
        (r"\bday after tomorrow\b|明後日", 2),
        (r"\btomorrow\b|明日", 1),
        (r"\btoday\b|今日|本日", 0),
        (r"\byesterday\b|昨日", -1),
        (r"\bday before yesterday\b|一昨日", -2),
    ]
    for pat, delta in rel:
        add(r"(?:" + pat + r")" + _TAIL, 5,
            lambda m, delta=delta: _relative(m, reference, delta,
                                              "relative_day"))

    def in_n(m):
        g = m.groupdict()
        n = int(g.get("n") or g.get("jn"))
        unit = g.get("unit") or g.get("junit")
        days = n * (7 if unit in ("week", "weeks", "週間") else 1)
        if days > 3650:
            return dict(rule="relative_offset", confidence=0.1,
                        start_date=None, reasons=["implausible_offset"],
                        force_review=True)
        return _relative(m, reference, days, "relative_offset")

    add(r"\bin\s+(?P<n>\d{1,4})\s+(?P<unit>days?|weeks?)\b" + _TAIL, 5, in_n)
    add(r"(?P<jn>\d{1,4})(?P<junit>日|週間)後" + _TAIL, 5, in_n)

    # 6. Weekday references.
    wd_en = (r"(?P<wd>Monday|Tuesday|Wednesday|Thursday|Friday|Saturday"
             r"|Sunday|Mon|Tue|Tues|Wed|Thu|Thur|Thurs|Fri|Sat|Sun)\b")

    def weekday_en(m, which):
        g = m.groupdict()
        target = WEEKDAYS_EN[g["wd"].lower()]
        d, reasons, review = _weekday_date(reference, target, which)
        st, et, tz, etz, nd, err = _tail_parts(g)
        if err:
            return dict(rule="weekday", confidence=0.1, start_date=d,
                        reasons=[err], force_review=True)
        return dict(rule="weekday_" + which,
                    confidence=0.45 if review else 0.88, start_date=d,
                    start_time=st, end_time=et, tz_token=tz,
                    end_tz_token=etz, end_next_day=nd, reasons=reasons,
                    candidates=[d.isoformat()] if review else [],
                    force_review=review)

    add(r"\b(?P<which>next|this|last)\s+" + wd_en + _TAIL, 6,
        lambda m: weekday_en(m, m.group("which").lower()))
    add(r"(?<![\w])" + wd_en + _TAIL, 9,
        lambda m: weekday_en(m, "bare"))

    def weekday_jp(m, which):
        g = m.groupdict()
        target = WEEKDAYS_JP[g["wd"]]
        d, reasons, review = _weekday_date(reference, target, which)
        st, et, tz, etz, nd, err = _tail_parts(g)
        if err:
            return dict(rule="weekday", confidence=0.1, start_date=d,
                        reasons=[err], force_review=True)
        return dict(rule="weekday_" + which,
                    confidence=0.45 if review else 0.88, start_date=d,
                    start_time=st, end_time=et, tz_token=tz,
                    end_tz_token=etz, end_next_day=nd, reasons=reasons,
                    candidates=[d.isoformat()] if review else [],
                    force_review=review)

    add(r"(?P<which>再来週|来週|今週|先週)の?(?P<wd>[月火水木金土日])曜(?:日)?"
        + _TAIL, 6,
        lambda m: weekday_jp(m, {"来週": "next", "再来週": "next_next",
                                 "今週": "this", "先週": "last"}
                             [m.group("which")]))
    add(r"(?<![月火水木金土日週])(?P<wd>[月火水木金土日])曜日" + _TAIL, 9,
        lambda m: weekday_jp(m, "bare"))

    # 7. Vague periods: never confirmed, candidate offered.
    def vague(rule, candidate):
        return dict(rule=rule, confidence=0.35, start_date=None,
                    reasons=["vague_period"],
                    candidates=[candidate.isoformat()], force_review=True)

    add(r"\bnext week\b|来週(?![月火水木金土日])", 7,
        lambda m: vague("vague_next_week", reference + timedelta(days=7)))
    add(r"\bend of (?:the )?month\b|月末", 7,
        lambda m: _month_end(reference))
    add(r"\bnext month\b|来月(?!\d)", 7,
        lambda m: vague("vague_next_month",
                        _add_months(reference.replace(day=1), 1)))

    # 8. Time only (no date anywhere in the expression).
    def time_only(m):
        g = m.groupdict()
        try:
            t = _time_from_groups(g)
        except ValueError as exc:
            return dict(rule="time_only", confidence=0.1, start_date=None,
                        reasons=["invalid_time:" + str(exc)],
                        force_review=True)
        cand = datetime.combine(reference, _roll(t)[1]).isoformat()
        return dict(rule="time_only", confidence=0.3, start_date=None,
                    reasons=["time_without_date"], candidates=[cand],
                    force_review=True)

    add(r"(?<![\d:])" + _TIME + r"(?:\s*" + _TZ + r")?(?![\d:])", 10, time_only)
    return matches


def _jp_ymd(m):
    g = m.groupdict()
    d = _safe_date(int(g["y"]), int(g["mo"]), int(g["d"]))
    st, et, tz, etz, nd, err = _tail_parts(g)
    if d is None:
        return dict(rule="japanese_ymd", confidence=0.1, start_date=None,
                    reasons=["invalid_date"], force_review=True)
    end_d = None
    if g.get("ed"):
        ey = int(g["ey"]) if g.get("ey") else int(g["y"])
        emo = int(g["emo"]) if g.get("emo") else int(g["mo"])
        end_d = _safe_date(ey, emo, int(g["ed"]))
        if end_d is None or end_d < d:
            return dict(rule="japanese_ymd_range", confidence=0.2,
                        start_date=d, reasons=["invalid_date_range"],
                        force_review=True)
    if err:
        return dict(rule="japanese_ymd", confidence=0.1, start_date=d,
                    reasons=[err], force_review=True)
    return dict(rule="japanese_ymd", confidence=0.95, start_date=d,
                end_date=end_d, start_time=st, end_time=et, tz_token=tz,
                end_tz_token=etz, end_next_day=nd)


def _relative(m, reference, delta, rule):
    g = m.groupdict()
    d = reference + timedelta(days=delta)
    st, et, tz, etz, nd, err = _tail_parts(g)
    if err:
        return dict(rule=rule, confidence=0.1, start_date=d, reasons=[err],
                    force_review=True)
    return dict(rule=rule, confidence=0.9, start_date=d, start_time=st,
                end_time=et, tz_token=tz, end_tz_token=etz, end_next_day=nd,
                reasons=["anchored_to_reference_date"])


def _weekday_date(reference, target, which):
    """Weekday semantics, stated plainly:

    next X  = the X of next week (strictly after this week's X)
    this X  = the X of the current week (flagged if already past)
    last X  = the X of last week
    bare X  = ambiguous; candidate is the next occurrence, needs review
    """
    monday = reference - timedelta(days=reference.weekday())
    this = monday + timedelta(days=target)
    if which == "next":
        return (this + timedelta(days=7),
                ["next_weekday_means_next_week"], False)
    if which == "next_next":
        return this + timedelta(days=14), [], False
    if which == "this":
        if this < reference:
            return this, ["this_weekday_already_past"], True
        return this, [], False
    if which == "last":
        return this - timedelta(days=7), [], False
    nxt = this if this > reference else this + timedelta(days=7)
    return nxt, ["bare_weekday_ambiguous"], True


def _month_end(reference):
    last = calendar.monthrange(reference.year, reference.month)[1]
    d = reference.replace(day=last)
    return dict(rule="month_end", confidence=0.6, start_date=None,
                reasons=["vague_period"], candidates=[d.isoformat()],
                force_review=True)


def _add_months(d, n):
    month = d.month - 1 + n
    year = d.year + month // 12
    month = month % 12 + 1
    day = min(d.day, calendar.monthrange(year, month)[1])
    return date(year, month, day)


_CANCEL_RE = re.compile(r"\bcancell?ed\b|中止|キャンセル|取り消し",
                        re.IGNORECASE)
_APPROX_RE = re.compile(r"\b(around|approx\w*|about)\b|頃|あたり|くらい",
                        re.IGNORECASE)
_MOVED_RE = re.compile(r"\b(moved|rescheduled|postponed) from\b|変更前",
                       re.IGNORECASE)
_WEEKDAY_PAREN_RE = re.compile(r"[（(]([月火水木金土日])[）)]")


def _flag(entry, reason):
    if reason not in entry.reasons:
        entry.reasons.append(reason)
    entry.status = "needs_review"


def _apply_line_markers(line, line_entries):
    """Cancelled / approximate / alternative / moved / weekday mismatch."""
    if not line_entries:
        return
    if _CANCEL_RE.search(line):
        for e in line_entries:
            _flag(e, "cancelled_marker")
    if _APPROX_RE.search(line):
        for e in line_entries:
            _flag(e, "approximate_marker")
    if len(line_entries) >= 2:
        between = line[line_entries[0].source.excerpt and 0:]
        spans = [(e.source.span_start, e.source.span_end)
                 for e in line_entries]
        # spans are document offsets; compare within the line by excerpt
        if re.search(r"\bor\b|または", line, re.IGNORECASE):
            for e in line_entries:
                _flag(e, "alternative_dates")
        if _MOVED_RE.search(line):
            _flag(line_entries[0], "superseded_by_move")
    for e in line_entries:
        d = e.start.date() if e.start else e.start_date
        if d is None:
            continue
        m = _WEEKDAY_PAREN_RE.search(line)
        if m and WEEKDAYS_JP[m.group(1)] != d.weekday():
            _flag(e, "weekday_mismatch")


def extract_entries(text, document="text", reference=None, default_tz=None,
                    title_hint=None):
    """Extract entries from plain text. Never raises on hostile input."""
    if reference is None:
        reference = date.today()
    if text is None:
        text = ""
    if isinstance(text, bytes):
        text = text.decode("utf-8", errors="replace")
    truncated = len(text) > MAX_TEXT_CHARS
    text = text[:MAX_TEXT_CHARS]

    entries = []
    offset = 0
    for raw_line in text.splitlines(True):
        line = raw_line.rstrip("\r\n")
        line_offset = offset
        offset += len(raw_line)
        stripped = line.strip()
        if not stripped or stripped == "--":
            continue
        kind = "deadline" if DEADLINE_RE.search(line) else "event"
        matches = _collect_matches(line, reference)
        # Earliest first; on ties the more specific (lower priority) wins,
        # then the longer span.
        matches.sort(key=lambda m: (m.start, m.priority, -(m.end - m.start)))
        taken = []
        accepted = []
        for match in matches:
            if any(match.start < e and match.end > s for s, e in taken):
                continue
            taken.append((match.start, match.end))
            accepted.append(match)
        line_entries = []
        for match in accepted:
            try:
                spec = match.build()
            except Exception:  # a parser bug must not crash the ledger
                spec = dict(rule="unparsed", confidence=0.0, start_date=None,
                            reasons=["parser_error"], force_review=True)
            entry = _make_entry(
                line, line_offset, document, title_hint, kind,
                (match.start, match.end), default_tz=default_tz,
                all_spans=taken, **spec)
            line_entries.append(entry)
            entries.append(entry)
        _apply_line_markers(line, line_entries)
    if truncated:
        entries.append(_make_entry(
            "(input truncated)", 0, document, title_hint, "event", (0, 0),
            rule="input_cap", confidence=0.0, start_date=None,
            reasons=["input_truncated_at_%d_chars" % MAX_TEXT_CHARS],
            force_review=True))
    return entries
