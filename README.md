# Maildue — never silently guess

**Discipline: Precision** · Code Olympics Winter Championship 2026

Maildue turns messy real input — forwarded mail (`.eml` / `.mbox`), pasted
text, and English/Japanese natural-language notes — into a schedule and
deadline ledger where **every entry carries its evidence** and **nothing
ambiguous is silently guessed**.

Each extracted item records:

- the **source span** (document, character offsets, exact excerpt),
- the **rule** that fired (`iso_date`, `weekday_next`, `numeric_slash_ambiguous`, …),
- a **confidence** score, and
- machine-readable **reasons** for anything flagged.

Anything a careful human would have to guess at is separated into
**needs_review** with the candidates a human would choose between:

| Input | What Maildue does |
|---|---|
| `Meet 03/04/2027` | needs_review — candidates `2027-03-04`, `2027-04-03` |
| `Review Friday` (bare weekday) | needs_review — candidate offered |
| `Call 2026-12-25 15:00` (no timezone) | needs_review, unless you pass `--tz` explicitly |
| `Call 2026-03-08 02:30 EST` (DST gap) | needs_review — that wall time does not exist |
| `Call 2026-11-01 01:30 EST` (DST fold) | needs_review — that wall time happens twice |
| `Offsite next week` / `来月 旅行` | needs_review — vague period, candidate offered |
| `Party 2026-02-29` | needs_review — invalid date (2026 is not a leap year) |
| `Shift 2026-12-22 17:00-24:00 JST` | confirmed — `24:00` rolls to next midnight |

Duplicates are merged (keeping every source), near-duplicates are reported
but **not** merged, and overlapping timed events are reported as conflicts.
Outputs: human digest, JSON, iCalendar (`.ics`, confirmed entries only), and
a self-contained static HTML page.

## Run it

Python 3.9+ standard library only — zero dependencies, no API key, no network.

```sh
# Demo on the bundled sample inbox (reproducible: fixed reference date)
python3 -m maildue --demo --tz Asia/Tokyo --reference-date 2026-12-19

# Your own mail / notes
python3 -m maildue inbox.mbox notes.txt --tz Asia/Tokyo
python3 -m maildue mail.eml --format ics --out calendar.ics
python3 -m maildue notes.txt --format json
cat notes.txt | python3 -m maildue - --reference-date 2026-12-19

# Regenerate the static HTML demo (demo/index.html is a prebuilt copy)
python3 -m maildue --demo --tz Asia/Tokyo --reference-date 2026-12-19 \
    --format html --out demo/index.html
```

Relative dates (`tomorrow`, `明日`, `next Friday`, `来週金曜`) are anchored to
each email's `Date` header when present, else `--reference-date`, else today.
Times with no timezone are flagged needs_review unless you explicitly pass
`--tz <IANA name>`; assumed-timezone entries say so in their `reasons` and
carry reduced confidence.

**See it without running anything:** open [`demo/index.html`](demo/index.html)
— a static build generated from the bundled sample inbox.

## Tests (one command)

```sh
python3 -m unittest
```

151 tests, standard library `unittest`, no fixtures to download.

### Edge cases covered (each has a named test)

- **Calendar:** leap day valid/invalid (`2028-02-29` vs `2026-02-29`),
  April 31, month 13, day 0, implausible year, month-end candidate,
  year inference for month/day with no year (future = confirmed + flagged,
  past/rolled = needs_review), leap day with no year.
- **Ambiguity:** `03/04/2027` both candidates; `25/12` and `12/25`
  unambiguous; `13/14` invalid; bare weekday EN/JP; vague `next week`,
  `来月`, `月末`; `this Friday` already past.
- **Times & timezones:** no-timezone flagging, explicit `--tz` assumption
  flagged, ambiguous abbreviations (`CST`/`IST`), negative UTC offset
  (space-separated) vs hyphen time range (`10:00-11:00` is a range),
  range-end timezone inheritance, end ≤ start, `24:00` roll, `24:30` and
  `25:00`/`15:60` invalid, am/pm incl. 12 AM/PM, Japanese `午後3時30分`,
  `15時半`, duration `3時間` is **not** a time.
- **DST:** spring-forward gap and fall-back fold for IANA names
  (`America/New_York`) detected via `zoneinfo` round-trip. Abbreviations
  are fixed offsets (`EST` is UTC-5 even in July); `UTC+9` forms and
  lowercase abbreviations work; invalid offsets (`+12:99`, `+23:00`) and
  an ambiguous end-of-range timezone are flagged.
- **Review regressions:** am/pm inheritance across ranges
  (`3:00-5:00 PM`, `午後3時〜5時`), month-only mentions are vague,
  long numbers are not sliced into dates, Japanese era years
  (令和7年 = 2025), `12月25日の15時` joins up, weekday mismatch
  (`2026年12月25日（月）`), cancelled / approximate / alternative /
  moved-from markers, abbreviated ranges (`December 25-27, 2026`,
  `12月25日〜27日`), bare hour (`at 3`) and `13pm` flagged, ICS never
  invents an end time, CRLF source spans stay exact, and the same
  instant in different timezones deduplicates.
- **Hostile input:** empty/`None`/bytes/invalid-UTF-8 input, 2M-char input
  capped with a truncation flag, 5,000 lines, emoji/RTL/control characters,
  regex-bait parentheses, CRLF endings, over-long titles capped.
- **Mail:** broken `.eml` variants never crash, base64 body, HTML-only body
  (scripts stripped), unknown charset, relative dates anchored to the
  `Date` header, mbox splitting, empty mbox.
- **Ledger:** exact duplicates merged with all sources kept,
  near-duplicates reported not merged, conflicts on overlap only
  (touching events, deadlines and all-day entries do not conflict),
  needs_review separation, chronological sort.
- **Output:** JSON round-trip, digest shows review reasons, ICS CRLF
  structure, all-day `DTEND` next day, needs_review excluded from ICS,
  **CRLF injection in titles escaped** (cannot forge a `VEVENT`),
  `;`/`,`/`\` escaping, 75-octet UTF-8-safe line folding, stable UIDs,
  HTML escaping of user text, self-contained HTML (no external URLs).
- **CLI:** demo run, stdin, missing file / bad timezone / bad reference
  date / no args all exit 2 with a message.

### Known limitations (not handled, deliberately or for scope)

- No recurrence expansion (`every Friday`, `毎週金曜` are not expanded).
- No ISO week dates (`2026-W52-5`), epoch timestamps, or spelled-out
  numbers (`in three days`).
- One date expression per match; a range split across two lines, or a time
  written before its date (`15:00 on Dec 25`), is not joined up.
- Slash dates without a year are still flagged ambiguous when both orders
  are possible — by design.
- Negative UTC offsets must be space-separated (`15:00 -05:00`);
  `15:00-05:00` reads as a time range — by design, documented here.
- Title extraction is heuristic (the line minus the date expression);
  it never invents text, but it is not a summariser.
- No live mailbox (OAuth/IMAP) integration and no LLM calls: judges must
  be able to reproduce everything offline, for free.

## Design decisions

1. **Precision over recall.** A wrong confirmed entry is worse than a
   flagged one. Every guessing point (day/month order, bare weekday,
   missing timezone, DST gap/fold, vague period, inferred year that rolls)
   becomes needs_review with reasons + candidates instead of a guess.
2. **Evidence first.** Source span + rule + confidence on every entry, so a
   human (or a judge) can audit exactly why each item exists.
3. **Zero dependencies.** Python standard library only (`email`, `zoneinfo`,
   `re`, `unittest`), so a clean checkout runs immediately.
4. **Hostile input is normal input.** Broken mail, huge text, invalid
   dates and ICS/HTML injection attempts are handled and tested, not
   crashed on. Input is capped (1M chars / 5MB per file / 1,000 mbox
   messages) with the truncation itself reported.
5. **Weekday semantics are stated, not implied:** `next Friday` = Friday of
   next week; `this Friday` = Friday of this week (flagged if past);
   bare `Friday` = ambiguous.
6. **Deterministic demo.** Fixed sample inbox + `--reference-date` gives
   byte-stable output; the committed `demo/index.html` is that build.

## How AI tools were used

Built during the 72-hour window by an AI agent (Muse, Meta's personal
agent, model Muse Spark) working from a plan written before kickoff
(discipline, idea and stack only — no project code existed before the
window). The agent wrote the implementation and tests, ran them, and fixed
what the demo and tests exposed (e.g. hyphen time ranges being misread as
negative UTC offsets). An independent adversarial review pass was then run by a separate agent
(Codex was attempted first but its tooling was unavailable in this
environment): it statically traced the parser for silent-guess bugs —
season-dependent `EST`, `3:00-5:00 PM` am/pm inheritance, `UTC+9`,
`December 2026` inventing a day, Japanese era years being ignored,
cancelled/alternative dates, ICS inventing a +1h end, CRLF span drift —
and those findings were fixed and covered by regression tests
(`tests/test_review_regressions.py`) before submission. The human entrant directed the entry (lane, idea,
standing permission) and can explain the design; every rule above is
documented in code comments and this README.

## Layout

```
maildue/
  dates.py    EN/JP date-time extraction; ambiguity -> needs_review
  ingest.py   .eml / .mbox / text ingestion; broken mail never crashes
  ledger.py   dedupe, possible duplicates, conflicts
  output.py   digest / JSON / ICS (RFC 5545) / static HTML
  cli.py      command line interface
  model.py    Entry / Ledger / Source dataclasses
samples/      sample inbox (.mbox) + Japanese notes used by --demo
demo/         prebuilt static HTML demo
tests/        151 unittest tests
```
