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

# Unit markers. "hafta"/"нед"/"ned" = week; "kun"/"day"/"ден"/"den" = day. These
# decide whether an "N" is per-week (reduce days) or per-day (still every day).
_WEEK_UNIT = ("week", "hafta", "нед", "ned")
_DAY_UNIT = ("day", "kun", "ден", "den")

# English word-numbers -> digits so "twice a week"/"three times a day" parse.
_WORD_NUM = {
    "once": "1",
    "twice": "2",
    "thrice": "3",
    "one": "1",
    "two": "2",
    "three": "3",
    "four": "4",
    "five": "5",
    "six": "6",
    "seven": "7",
}


def parse_days_per_week(frequency: str | None) -> int | None:
    """Deterministically map a free-text frequency label to days/week (1-7), or
    None when it genuinely cannot be parsed. Multilingual (uz/ru/en). Per-DAY
    frequencies ("twice a day", "kuniga 2 marta") map to 7 (every day) — the
    per-day count is dosing, not a day-of-week reduction."""
    if not frequency:
        return None
    f = frequency.strip().lower()
    if not f:
        return None
    # Normalize English word-numbers to digits ("twice a week" -> "2 a week").
    for word, digit in _WORD_NUM.items():
        f = re.sub(rf"\b{word}\b", digit, f)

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

    num_match = re.search(r"\d+", f)
    has_week = any(t in f for t in _WEEK_UNIT)
    has_day = any(t in f for t in _DAY_UNIT)

    # Per-WEEK: a week unit is present -> N days/week (or 1 for "weekly"/"once a
    # week"/"раз в неделю" with no number). This reduces the calendar.
    if has_week:
        return max(1, min(7, int(num_match.group()))) if num_match else 1

    # Per-DAY or explicitly-daily -> every day (7). Per-day count is dosing.
    if has_day or any(t in f for t in _DAILY_TOKENS):
        return 7

    return None
