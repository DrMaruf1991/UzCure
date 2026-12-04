"""Pure interpretation of legacy exercise frequency labels.

Shared by schedule services and plan-domain projections without importing
service-layer dependencies. Parsing behavior is retained from exercise_schedule.
"""

from __future__ import annotations

import re

# Tokens meaning "every day" across uz (latin+common), ru (translit + cyrillic
# folded to latin by the app's normalizer), en.
_DAILY_TOKENS = (
    "daily",
    "every day",
    "everyday",
    "each day",
    "har kuni",
    "kunlik",
    "kuniga",  # "kuniga N marta" = N times PER day -> still every day
    " each day",
    "ежедневно",
    "каждый день",
    "kazhdiy den",
    "ezhednevno",
    "raza v den",
    "raz v den",
    "times a day",
    "times per day",
    "x/day",
    "x per day",
)

_ALTERNATE_TOKENS = (
    "alternate",
    "every other day",
    "every second day",
    "kun ora",
    "kun oralab",
    "через день",
    "cherez den",
)

_WEEKDAYS_TOKENS = ("weekdays", "ish kunlari", "budnie", "будням", "po budnyam")
_MON_WED_FRI = ("mon_wed_fri", "mon,wed,fri")
_TUE_THU_SAT = ("tue_thu_sat", "tue,thu,sat")

# Unit markers. "hafta"/"ҳафта"/"нед"/"ned" = week; "kun"/"кун"/"day"/"ден"/"den"
# = day (the Uzbek units in both of its scripts). These decide whether an "N" is
# per-week (reduce days) or per-day (still every day).
#
# Matched at the START OF A WORD (ledger DC-4). As substrings, "assigned" held
# the week stem "ned" and "Daily, with the assigned supervision" read as once a
# week.
_WEEK_UNIT_RE = re.compile(r"(?<![^\W\d_])(?:week|hafta|ҳафта|нед|ned)")
_DAY_UNIT_RE = re.compile(r"(?<![^\W\d_])(?:day|kun|кун|ден|den)")

# Numerals written as words, in the four plan languages, 1-8 (ledger DC-3/DC-4).
# Grammar, not vocabulary: a count spelled out is the same count as its digit,
# and without the Russian and Uzbek forms "три дня в неделю" and "haftada uch
# marta" were read as once a week. Shared with medication cadence
# (app/services/prescription_time.py) so both readers know the same numbers.
NUMERALS: dict[str, int] = {
    "one": 1, "two": 2, "three": 3, "four": 4,
    "five": 5, "six": 6, "seven": 7, "eight": 8,
    "один": 1, "два": 2, "три": 3, "четыре": 4,
    "пять": 5, "шесть": 6, "семь": 7, "восемь": 8,
    "bir": 1, "ikki": 2, "uch": 3, "to'rt": 4,
    "besh": 5, "olti": 6, "yetti": 7, "sakkiz": 8,
    "бир": 1, "икки": 2, "уч": 3, "тўрт": 4,
    "беш": 5, "олти": 6, "етти": 7, "саккиз": 8,
}

# Word-numbers -> digits so "twice a week"/"three times a day" parse.
_WORD_NUM = {
    "once": "1",
    "twice": "2",
    "thrice": "3",
    **{word: str(value) for word, value in NUMERALS.items()},
}
_APOSTROPHES = str.maketrans({c: "'" for c in "‘’ʻʼ`"})
_INDEFINITE = re.compile(r"(?<![^\W\d_])(?:bir|бир)\s+(?:necha|неча)(?![^\W\d_])")


def parse_days_per_week(frequency: str | None) -> int | None:
    """Deterministically map a free-text frequency label to days/week (1-7), or
    None when it genuinely cannot be parsed. Multilingual (uz/ru/en). Per-DAY
    frequencies ("twice a day", "kuniga 2 marta") map to 7 (every day) — the
    per-day count is dosing, not a day-of-week reduction."""
    if not frequency:
        return None
    f = frequency.strip().lower().translate(_APOSTROPHES)
    if not f:
        return None
    # "bir necha" / "бир неча" is the Uzbek indefinite "several", not the
    # numeral one: an unstated count, never once.
    if _INDEFINITE.search(f):
        return None
    # Normalize word-numbers to digits ("twice a week" -> "2 a week").
    for word, digit in _WORD_NUM.items():
        f = re.sub(rf"(?<![^\W\d_]){re.escape(word)}(?![^\W\d_])", digit, f)

    # Named cadences that CONTAIN a unit word must be checked before the unit
    # heuristic (e.g. "weekdays" contains "week"; "ish kunlari" contains "kun").
    if any(t in f for t in _WEEKDAYS_TOKENS):
        return 5
    if any(t in f for t in _ALTERNATE_TOKENS):
        return 4  # every-other-day ≈ 3–4/week; 4 keeps it non-under-dosed
    if any(t in f for t in _MON_WED_FRI):
        return 3
    if any(t in f for t in _TUE_THU_SAT):
        return 2

    numbers = list(re.finditer(r"\d+", f))
    weeks = list(_WEEK_UNIT_RE.finditer(f))
    has_day = bool(_DAY_UNIT_RE.search(f))

    # Per-WEEK: a week unit is present -> the number that belongs to it. With
    # several numbers ("twice a day, 5 days a week", "kuniga 2 marta, haftada 5
    # kun") the one nearest the week unit, on either side, because Uzbek writes
    # it after the unit ("haftada 3 marta") and English before. The first
    # number used to win, so the per-day count became the weekly one.
    if weeks:
        if numbers:
            unit = weeks[-1]
            nearest = min(
                numbers,
                key=lambda n: min(abs(n.start() - unit.end()), abs(unit.start() - n.end())),
            )
            return max(1, min(7, int(nearest.group())))
        # A week unit with no number read is ONE only when the label says so.
        # "три дня в неделю" and "haftada uch marta" carry a count this parser
        # does not read; they were scheduled once a week. Unknown stays None:
        # the caller discloses it instead of inventing a cadence.
        return 1 if re.fullmatch(r"\s*weekly\s*", f) else None

    # Per-DAY or explicitly-daily -> every day (7). Per-day count is dosing.
    if has_day or any(t in f for t in _DAILY_TOKENS):
        return 7

    return None
