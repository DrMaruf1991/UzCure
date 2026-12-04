"""Lossless timing projections: parse exact syntax, never choose a prescription."""

from __future__ import annotations

import re

# Numerals written as words, in the four plan languages, 1-8 (ledger DC-3). Moved here unchanged from the
# deleted app/domain/exercise_frequency.py (SPEC-X8), whose exercise-frequency reader was its other user;
# medication cadence still reads them. This module's word tables are a language reader the owner spec
# forbids; the independence guard holds them as NEW-prescription-time, unassigned (strict xfail).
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

_WEEK = r"(?:weeks?|w|неделя|недели|недель|неделю|нед\.?|hafta|ҳафта|хафта)"
_DAY = r"(?:days?|d|день|дня|дней|дни|сутки|суток|kun|кун)"


def exact_duration_days(value: str | None, *, ordinal_span: bool = False) -> int | None:
    """Return exact day/week counts in supported scripts, or unknown.

    Calendar months, qualified/ranged lengths and narrative reassessment gates
    have no single day count. A phase's explicit ``Weeks 3-4`` is an inclusive
    ordinal span. The phase wire contract also permits localized unit-last
    spans; medication callers never enable ordinal parsing, so their ranged
    lengths remain unknown.
    The caller retains the original text separately in the approved plan.
    """
    if not isinstance(value, str) or not value.strip():
        return None
    value = " ".join(value.split())
    for unit, multiplier in ((_WEEK, 7), (_DAY, 1)):
        match = re.fullmatch(rf"([0-9]+)\s*{unit}", value, re.IGNORECASE)
        if match:
            result = int(match.group(1)) * multiplier
            return result if 0 < result <= 2_147_483_647 else None
        if ordinal_span:
            for pattern in (
                rf"{unit}\s*:?[ ]*([0-9]+)\s*[-–—]\s*([0-9]+)",
                rf"([0-9]+)\s*[-–—]\s*([0-9]+)\s*{unit}",
            ):
                match = re.fullmatch(pattern, value, re.IGNORECASE)
                if match:
                    start, end = map(int, match.groups())
                    result = (end - start + 1) * multiplier
                    return result if 0 < start <= end and result <= 2_147_483_647 else None
            # A named ordinal such as Week12 is one week, not twelve weeks.
            match = re.fullmatch(rf"{unit}\s+([0-9]+)", value, re.IGNORECASE)
            if match:
                return multiplier if int(match.group(1)) > 0 else None
    return None


_CLOCK = re.compile(r"([0-9]{1,2}):([0-9]{2})(?:\s*([ap])\.?m\.?)?", re.IGNORECASE)
_LIST_SEPARATOR = re.compile(r"\s*(?:[,;]|\band\b|\bи\b|\bva\b|\bва\b)\s*", re.IGNORECASE)


def exact_clock(value: object) -> str | None:
    """A complete 24-hour or explicit AM/PM clock; no narrative substring."""
    if not isinstance(value, str):
        return None
    match = _CLOCK.fullmatch(value.strip())
    if not match:
        return None
    hour, minute = int(match.group(1)), int(match.group(2))
    meridiem = match.group(3)
    if minute > 59 or (meridiem and not 1 <= hour <= 12) or (not meridiem and hour > 23):
        return None
    if meridiem:
        hour = hour % 12 + (12 if meridiem.lower() == "p" else 0)
    return f"{hour:02d}:{minute:02d}"


def exact_clock_list(value: str | None) -> list[str]:
    """All expressions must be clocks; partial narrative schedules stay unknown."""
    if not isinstance(value, str) or not value.strip():
        return []
    slots = [exact_clock(part) for part in _LIST_SEPARATOR.split(value.strip())]
    return sorted(set(slots)) if slots and all(slot is not None for slot in slots) else []


_DAILY_COUNTS = {
    "once daily": 1,
    "once a day": 1,
    "twice daily": 2,
    "twice a day": 2,
    "three times daily": 3,
    "three times a day": 3,
    "bid": 2,
    "tid": 3,
    "qid": 4,
}
# Counts written as words. "once"/"twice"/"thrice" do not take "times", so they
# live in _DAILY_COUNTS above; these are the ones that do.
# The four plan languages' numerals (ledger DC-3), defined above.
_WORD_NUMBERS = NUMERALS
# A time of day is not a frequency. "once daily at night" is one dose, exactly as
# "once daily" is; refusing to read it dropped a nightly statin out of the day.
# Only qualifiers that cannot change the count are stripped -- never a condition
# ("as needed"), never a range ("one to two times daily").
_DOSE_QUALIFIER = re.compile(
    r"\s+(?:at night|at bedtime|nightly|at noon|in the morning|in the evening|"
    r"with meals|with food|before food|after food|before meals|after meals)$"
)
_DAILY = {"daily", "every day", "everyday", "ежедневно", "каждый день", "har kuni", "ҳар куни"}
_WEEKDAYS = {
    word: index
    for index, words in enumerate(
        (
            ("monday", "понедельник", "dushanba", "душанба"),
            ("tuesday", "вторник", "seshanba", "сешанба"),
            ("wednesday", "среда", "chorshanba", "чоршанба"),
            ("thursday", "четверг", "payshanba", "пайшанба"),
            ("friday", "пятница", "juma", "жума"),
            ("saturday", "суббота", "shanba", "шанба"),
            ("sunday", "воскресенье", "yakshanba", "якшанба"),
        )
    )
    for word in words
}


def _normalized(value: str | None) -> str:
    return " ".join(value.lower().split()) if isinstance(value, str) else ""


def daily_dose_count(value: str | None) -> int | None:
    """Only an explicitly written daily count; unknown never means one dose."""
    value = _DOSE_QUALIFIER.sub("", _normalized(value).translate(_APOSTROPHES))
    if value in _DAILY_COUNTS:
        return _DAILY_COUNTS[value]
    count = "(%s)" % "|".join([r"[1-9][0-9]*", *map(re.escape, _WORD_NUMBERS)])
    for pattern in (
        # A count spelled out is the same prescription as its digit or its
        # abbreviation: "four times daily" == "4 times daily" == "qid".
        count + r"\s*(?:times?|x|×)\s*(?:daily|a day|per day)",
        # "в сутки" is Russian for per 24 hours, the same unit as "в день".
        count + r"\s*раз(?:а)?\s*в\s*(?:день|сутки)",
        r"kuniga\s*" + count + r"\s*marta",
        r"кунига\s*" + count + r"\s*марта",
    ):
        match = re.fullmatch(pattern, value)
        if match:
            token = match.group(1)
            return _WORD_NUMBERS.get(token, 0) or int(token)
    return None


def exact_cadence(value: str | None) -> tuple[str, int | frozenset[int]] | None:
    """Explicit daily, anchored N-day interval, or named weekdays.

    A weekly count alone does not name weekdays. PRN, ranges, conditions and
    unrecognized wording stay unconfigured; an exercise weekday heuristic is
    never used to decide when a medication should be taken.
    """
    value = _normalized(value)
    if value in _DAILY or daily_dose_count(value) is not None:
        return "interval", 1
    if value in {"every other day", "через день", "kunora", "кунора"}:
        return "interval", 2
    for pattern in (
        r"every ([1-9][0-9]*) days?",
        r"каждые ([1-9][0-9]*) (?:дня|дней|суток)",
        r"har ([1-9][0-9]*) kunda",
        r"ҳар ([1-9][0-9]*) кунда",
    ):
        match = re.fullmatch(pattern, value)
        if match:
            return "interval", int(match.group(1))
    names = _LIST_SEPARATOR.split(value)
    if names and all(name in _WEEKDAYS for name in names):
        return "weekdays", frozenset(_WEEKDAYS[name] for name in names)
    return None


# Apostrophe stand-ins for the Uzbek turned comma / tutuq belgisi. A generated
# plan carries the canonical U+02BB ("kerak boʻlganda"); a doctor typing the
# same phrase uses a plain quote. Both name the same prescription.
_APOSTROPHES = str.maketrans({c: "'" for c in "'‘’ʻʼ`"})

# Explicit PRN wording. A conditional dose is NOT an unconfigured schedule
# waiting for a clinician to supply clocks: it is a complete prescription that
# has no clock, because the condition -- not the hour -- is what triggers it.
# Same rule as everything else in this module: only wording that is written,
# never wording that is inferred.
_AS_NEEDED = {
    "as needed",
    "as required",
    "when needed",
    "when required",
    "if needed",
    "if required",
    "on demand",
    "prn",
    "pro re nata",
    "kerak bo'lganda",
    "kerak bo'lsa",
    "zarurat bo'lganda",
    "zaruratda",
    "заруратда",
    "ehtiyoj bo'lganda",
    "керак бўлганда",
    "керак бўлса",
    "зарурат бўлганда",
    "по требованию",
    "при необходимости",
    "по мере необходимости",
}


def as_needed(value: str | None) -> bool:
    """Only explicit PRN wording; unknown never means as-needed."""
    return _normalized(value).translate(_APOSTROPHES) in _AS_NEEDED


def explicit_open_course(value: str | None) -> bool:
    """Only explicit open-ended duration wording; qualified prose is unknown."""
    return _normalized(value) in {
        "ongoing",
        "long-term",
        "long term",
        "indefinite",
        "chronic",
        "continuous",
        "davomiy",
        "doimiy",
        "uzoq muddat",
        "surunkali",
        "давомий",
        "доимий",
        "узоқ муддат",
        "сурункали",
        "постоянно",
        "длительно",
        "бессрочно",
    }

# ── THE ENGINE'S READERS (B2B, NEW-prescription-time) ─────────────────────────────────────────────
# Everything above this line is the HOST reminder parser, kept byte-identical for the host's
# existing doctor-entered medication rows (medication_schedule, patient_medications, patient_settings,
# plan_save in the host backend). It is exempt from the language guard as "host reminder parser for
# existing doctor-entered labels; outside the generation path", and no plan_generation module calls it
# (tests/independence/test_host_features_stay_outside_the_engine.py). The generation engine reads only
# what follows: exact clock syntax and the author's structured timing fields, never a word.

from dataclasses import dataclass  # noqa: E402
from typing import Any, Mapping  # noqa: E402

TIMING_FIELDS = ("doses_per_day", "interval_days", "weekdays", "as_needed", "course_days", "open_course")
# Clocks in one string are separated by punctuation only: a conjunction is a word.
_CLOCK_SEPARATOR = re.compile(r"\s*[,;]\s*")


def punctuated_clock_list(value: str | None) -> list[str]:
    """All expressions must be clocks, split on punctuation only; anything else is unknown."""
    if not isinstance(value, str) or not value.strip():
        return []
    slots = [exact_clock(part) for part in _CLOCK_SEPARATOR.split(value.strip())]
    return sorted(set(slots)) if slots and all(slot is not None for slot in slots) else []


def structured_dose_times(explicit: Any, frequency: str | None = None, *, doses_per_day: int | None = None) -> list[str]:
    """An entirely explicit clock schedule whose count agrees with the structured daily count, or []."""
    if explicit is not None:
        if isinstance(explicit, (str, bytes)):
            return []
        slots = [exact_clock(slot) for slot in explicit]
        resolved = sorted(set(slots)) if slots and all(slot is not None for slot in slots) else []
    else:
        resolved = punctuated_clock_list(frequency)
    if doses_per_day is not None and len(resolved) != doses_per_day:
        return []
    return resolved


@dataclass(frozen=True)
class StructuredTiming:
    """A medicine's timing as stated numbers; None / False / () is "not stated"."""

    doses_per_day: int | None = None
    interval_days: int | None = None
    weekdays: tuple[int, ...] = ()  # ISO weekday numbers, Monday = 1
    as_needed: bool = False
    course_days: int | None = None
    open_course: bool = False


_BOUNDS = {"doses_per_day": (1, 12), "interval_days": (1, 366), "course_days": (1, 3650)}


def _bounded(value: Any, low: int, high: int) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return value if low <= value <= high else None


def structured_timing(*rows: Mapping[str, Any] | None) -> StructuredTiming:
    """The structured timing fields of one or more rows, later rows overriding earlier ones.

    A value outside its contract (a string, a boolean for a count, a weekday
    outside 1-7) is not stated: it never becomes a schedule.
    """
    merged: dict[str, Any] = {}
    for row in rows:
        if not isinstance(row, Mapping):
            continue
        for name, (low, high) in _BOUNDS.items():
            if name in row:
                merged[name] = _bounded(row.get(name), low, high)
        if "weekdays" in row:
            days = row.get("weekdays")
            merged["weekdays"] = (
                tuple(sorted({d for d in days if _bounded(d, 1, 7) is not None}))
                if isinstance(days, (list, tuple))
                and all(_bounded(d, 1, 7) is not None for d in days)
                else ()
            )
        for flag in ("as_needed", "open_course"):
            if flag in row:
                merged[flag] = row.get(flag) is True
    return StructuredTiming(**merged)


def structured_cadence(timing: StructuredTiming) -> tuple[str, int | frozenset[int]] | None:
    """("weekdays", Python weekday indexes) or ("interval", days), or None when not stated.

    As-needed has no cadence. Weekdays and an interval stated together
    contradict each other and schedule nothing until the doctor configures it.
    """
    if timing.as_needed:
        return None
    if timing.weekdays and timing.interval_days is None:
        return "weekdays", frozenset(day - 1 for day in timing.weekdays)
    if timing.interval_days is not None and not timing.weekdays:
        return "interval", timing.interval_days
    return None
