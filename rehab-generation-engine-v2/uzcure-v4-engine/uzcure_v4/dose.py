"""Registry dose normalization (code only, no LLM, no guessing) -> `dose_v1` per row.

Copied from the lab (lab/dataset/normalize.py, measured 2026-11-17). A value is filled only when the registry row
states it; unparsed -> null + pattern "unknown". A dose object shared verbatim by >=20 rows across >=5 specialties
is a fill-in template ("template_suspect") and is never offered as an exercise-specific range.
"""
from __future__ import annotations

import json
import math
import re
from collections import defaultdict
from decimal import Decimal, InvalidOperation
from fractions import Fraction
from .prescription_authority import prescribing_row

# A dose object shared verbatim by many rows across many specialties is a fill-in template, not a prescription.
TEMPLATE_MIN_ROWS = 20
TEMPLATE_MIN_SPECIALTIES = 5

_R = r"(\d+(?:\.\d+)?)(?:\s*[-–]\s*(\d+(?:\.\d+)?))?"


def rng(a, b=None) -> list[float] | None:
    if a is None:
        return None
    lo = float(a)
    hi = float(b) if b is not None else lo
    if lo > hi:
        return None  # '12-8' states no range; the two numbers are not swapped into one
    return [int(x) if x == int(x) else x for x in (lo, hi)]


_FREQ_INTERVAL_RE = re.compile(r"\b(?:hourly|every\s+(?:\d+(?:-\d+)?\s*)?(?:hours?|minutes?|min)|every\s+hour|q\d+h)\b")
_FREQ_OPEN_BOUND_RE = re.compile(r"\b(?:minimum|at\s+least|maximum|at\s+most|up\s+to)\b")
_FREQ_QUALIFIED_RE = re.compile(r"\b(?:as\s+needed|as\s+tolerated|as\s+desired|prn|if\s+indicated)\b")


def _parse_single_frequency(raw: str | None, *, allow_compound: bool = True) -> dict:
    s = (raw or "").strip()
    out = {"pattern": "unknown", "sessions_per_day": None, "days_per_week": None, "weeks": None,
           "trigger": None, "raw": s or None}
    if not s or s.lower() in ("na", "progressive"):
        return out
    t = s.lower().replace("_", " ")

    m = re.search(r"for\s+" + _R + r"\s*\+?\s*weeks?", t) or re.search(r"over\s+" + _R + r"\s*weeks?", t)
    if m:
        out["weeks"] = rng(m.group(1), m.group(2))

    # Disjoint alternatives ("daily (Alfredson) or 3x/week (HSR)", "Daily or 5x/week", "daily or 2x daily",
    # "1-2x daily or as needed"): preserve each branch scoped without flattening into one uniform cadence.
    if allow_compound and re.search(r"\bor\b", t):
        parts = [p.strip() for p in re.split(r"\s+\bor\b\s+", s, flags=re.I) if p.strip()]
        if len(parts) >= 2:
            out["pattern"] = "protocol"
            out["trigger"] = s
            out["alternatives"] = [_parse_single_frequency(p, allow_compound=False) for p in parts]
            return out

    # Compound multi-component schedules ("3x/week resistance + daily walking", "daily + PRN"):
    # never drop one component or flatten into a single cadence.
    if allow_compound and re.search(r"\s+(?:\+|&)\s+", s):
        parts = [p.strip() for p in re.split(r"\s+(?:\+|&)\s+", s) if p.strip()]
        if len(parts) >= 2:
            out["pattern"] = "protocol"
            out["trigger"] = s
            out["components"] = [_parse_single_frequency(p, allow_compound=False) for p in parts]
            return out

    # Workday-scoped schedules ("3x/workday", "daily workdays", "daily_workday"): workdays/week varies by
    # patient (4, 5, 6, shift schedules) — never fabricate 5 or 7 days/week.
    if re.search(r"\bworkdays?\b", t):
        out["pattern"] = "protocol"
        out["trigger"] = s
        return out

    # Interval-based (hourly / q2h / every N hours|min, including "daily_hourly" and "every 2 hours while awake"):
    # checked BEFORE `^daily` so `daily` never overrides `hourly` into 1x/day, and temporal qualifiers stay verbatim.
    if _FREQ_INTERVAL_RE.search(t):
        out["pattern"] = "continuous"
        out["trigger"] = s
        out["days_per_week"] = [7, 7]
        return out

    # Qualitative or open-ended cadence bounds ("most days", "3x per week minimum", "at least 3x/week"):
    # never fabricate a closed [low, high] bound from an open-ended or qualitative phrase.
    if re.search(r"\bmost\s+days\b", t) or _FREQ_OPEN_BOUND_RE.search(t):
        out["pattern"] = "protocol"
        out["trigger"] = s
        return out

    # PRN / tolerance / conditional qualifiers ("daily_as_needed", "daily as tolerated", "2-3x daily if indicated"):
    # preserve the qualifier verbatim rather than emitting a mandatory uniform scheduled cadence.
    if _FREQ_QUALIFIED_RE.search(t):
        out["pattern"] = "prn" if re.search(r"\b(?:as\s+needed|prn)\b", t) else "protocol"
        out["trigger"] = s
        return out

    # per-day counts
    m = re.search(_R + r"\s*(?:x|×|times|(?:(?:brief|gentle|calming|supervised)\s+)?sessions?)\s*(?:/|per\s*|a\s*)?\s*(?:day|daily)\b", t)
    if m:
        out["sessions_per_day"] = rng(m.group(1), m.group(2))
        out["days_per_week"] = [7, 7]
    elif re.match(r"^(daily|1x daily|once daily|nightly|evening daily|daily application|daily habits|"
                  r"daily initially|daily progression)\b", t) or re.match(r"^daily\b", t):
        out["sessions_per_day"] = [1, 1]
        out["days_per_week"] = [7, 7]
    elif re.match(r"^(twice daily|2x/day)", t):
        out["sessions_per_day"] = [2, 2]
        out["days_per_week"] = [7, 7]
    elif re.search(r"multiple (times )?daily|multiple times daily", t):
        out["days_per_week"] = [7, 7]  # count not stated -> sessions_per_day stays null

    # per-week counts (only if not already per day, or explicit second clause "2x/day, 5x/week")
    m = re.search(_R + r"\s*(?:x|×|times|days?)\s*(?:/|per\s*|a\s*)?\s*(?:week|weekly|wk)\b", t)
    if m:
        out["days_per_week"] = rng(m.group(1), m.group(2))
        if out["days_per_week"] and out["sessions_per_day"] is None:
            out["sessions_per_day"] = [1, 1]
    elif re.match(r"^weekly\b", t) and out["days_per_week"] is None:
        out["days_per_week"] = [1, 1]
        out["sessions_per_day"] = [1, 1]
    elif re.match(r"^every other day", t):
        out["days_per_week"] = [3, 4]
        out["sessions_per_day"] = [1, 1]

    if out["sessions_per_day"] or out["days_per_week"]:
        out["pattern"] = "scheduled"
        return out

    if re.search(r"reapply", t):
        out["pattern"] = "prn"
    elif re.search(r"continuous|ongoing|all day|throughout|24/7|all waking|hours?/day|every awake|"
                   r"continuous awareness|apply during all", t):
        out["pattern"] = "continuous"
    elif re.search(r"\bevery\b|\beach\b|\bwith\b|\bafter\b|\bbefore\b|\bduring\b|\buntil\b|all meals|practice with", t):
        out["pattern"] = "event"
        out["trigger"] = s
    elif re.search(r"per |protocol|risk assessment|specialist|as scheduled|sessions?\b|assessment|diagnostic|"
                   r"monitoring|review|booster|stage|\bfirst\s+" + _R + r"\s*(?:hours?|hrs?|days?)\b", t):
        out["pattern"] = "protocol"
        out["trigger"] = s
    return out


def parse_frequency(raw: str | None) -> dict:
    return _parse_single_frequency(raw, allow_compound=True)


def _plain_number(v) -> bool:
    """A stored amount: a finite, non-negative JSON number. True/False are flags, not 1 and 0."""
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) and v >= 0


def num_range(d: dict, lo_key: str, hi_key: str | None = None, flat_key: str | None = None):
    """[low, high] of one count stated under these keys, or None. The reading is `_read_statements` (below)."""
    stated = {"q_min": d.get(lo_key), "q_max": d.get(hi_key) if hi_key else None,
              "q": d.get(flat_key) if flat_key else None}
    return _read_statements(stated, (("q", None),))["range"]


# ── DURATION: ONE WHOLE TIME QUANTITY, OR NO NUMBER ──────────────────────────────────────────────────────────────
# Root (live probe 2026-11-29, ACTION_OBS_001): the text was SEARCHED for the first "<number> <time unit>", so
# 'observe 3 min then practice 2 min' became a whole-exercise duration of 3 minutes, '150 min/week aerobic + 2x
# strength' 150 minutes, 'break every 30 min sitting' 30 minutes and '10-12 stretches x 30 sec' half a minute.
# A duration is now read only when the WHOLE field is one quantity: "<number>[-<number>] <time unit>[ session]".
# This is the platform's own grammar (registry_dose_support._exact_seconds_interval with explicit_unit=True; this
# standalone service cannot import it). A component, a per-item time, a weekly target, an interval, a count x time
# product, mixed units and any free-text qualifier state no number here: nothing is summed, multiplied or picked.
# The text itself is kept verbatim in `duration_withheld`. Conversions only; none of this is a recommended dose.
_NUMBER = r"[0-9]+(?:[.,][0-9]+)?"
_QUANTITY = re.compile(rf"\s*({_NUMBER})(?:\s*[-–—]\s*({_NUMBER}))?\s*(.*?)\s*")
_SECONDS_PER_UNIT = {"s": 1, "sec": 1, "second": 1, "seconds": 1, "min": 60, "minute": 60, "minutes": 60,
                     "h": 3600, "hour": 3600, "hours": 3600}
# Used only to keep the source text of a statement that is NOT read: a digit followed by a time word.
_NAMES_TIME = re.compile(r"[0-9]\s*\+?\s*(?:s|secs?|seconds?|mins?|minutes?|h|hrs?|hours?)(?![a-z])")
NOT_WHOLE_QUANTITY = "not_a_whole_quantity"
NOT_POSITIVE_INTERVAL = "not_a_positive_interval"
CONFLICTING_STATEMENTS = "conflicting_statements"
# Final reviews 2026-11-29 (E2-E5). A number is offered only when EVERY duration statement on the row was read and
# they agree; otherwise each statement, read or not, is kept verbatim with the reason it gave no number.
OTHER_STATEMENT_NOT_READ = "other_statement_not_read"    # this one was read, another statement on the row was not
ONE_SIDED_BOUND = "one_sided_bound"                      # only a minimum or only a maximum: the other side is not made up
MINIMUM_OR_EXACT_NOT_STATED = "minimum_or_exact_not_stated"  # duration_min with no duration_max (see read_duration)
UNIT_NOT_STATED = "unit_not_stated"                      # a bare number under the bare `duration` key
UNIT_CONFLICTS_WITH_KEY = "unit_conflicts_with_key"      # 'duration_minutes': '30 sec'
EXCEEDS_EXACT_CONTRACT = "exceeds_exact_contract"        # more digits than exact_duration.canonical_seconds accepts
_MAX_SECONDS_DIGITS = 64                                 # exact_duration.MAX_DIGITS (parity is tested)
# The keys the platform reads for a total duration (registry_dose_support.exact_duration_bounds), with the seconds
# in one unit of the key. The bare `duration` family is in minutes there; here that holds for duration_min/_max
# (the reading they always had) but a bare number under `duration` itself names no unit and is not given one.
_DURATION_KEYS = (("duration", 60), ("duration_minutes", 60), ("duration_seconds", 1))


def _exact(v) -> Fraction | None:
    """The number as written. A JSON float is read by its shortest spelling, never by its binary expansion."""
    if isinstance(v, str):
        text = v.strip().replace(",", ".")
    elif _plain_number(v):
        text = repr(v)
    else:
        return None
    try:
        number = Decimal(text)
    except InvalidOperation:
        return None
    return Fraction(number) if number.is_finite() and number >= 0 else None


def _quantity(v):
    """(low, high, seconds per unit) of a whole-field time quantity with an explicit unit, else None."""
    if not isinstance(v, str):
        return None
    m = _QUANTITY.fullmatch(v)
    if not m:
        return None
    factor = _SECONDS_PER_UNIT.get(re.sub(r"\s+session$", "", m.group(3).strip().casefold()))
    low, high = _exact(m.group(1)), _exact(m.group(2) or m.group(1))
    if factor is None or low is None or high is None:
        return None
    return low, high, factor


def duration_from_text(v) -> tuple[Fraction, Fraction] | None:
    """Exact (low, high) seconds of '20-30 min session', '30-60 seconds', '1,5 min'; None for anything else."""
    q = _quantity(v)
    if q is None or not 0 < q[0] <= q[1]:
        return None
    return q[0] * q[2], q[1] * q[2]


def _shown(x: Fraction, as_float: bool = False):
    return float(x) if as_float or x.denominator != 1 else int(x)


def _seconds_text(x: Fraction) -> str:
    """Canonical decimal string, the form of exact_duration.canonical_seconds. Always terminates: every value is
    a written decimal times 1, 60 or 3600."""
    places = 0
    while x.denominator != 1:
        x *= 10
        places += 1
    digits = str(x.numerator).rjust(places + 1, "0")
    return digits[:-places] + "." + digits[-places:] if places else digits


def time_from_text(v) -> list | None:
    """'20-30 min session' -> [20, 30]; '30-60 seconds' -> [0.5, 1.0] (minutes). Whole field only."""
    q = _quantity(v)
    seconds = duration_from_text(v)
    if seconds is None:
        return None
    return [_shown(x / 60, q[2] == 1) for x in seconds]


def _key_number(v) -> Fraction | None:
    """The amount under a range key: a JSON number, or text that is wholly one plain decimal number."""
    if isinstance(v, str):
        return _exact(v) if re.fullmatch(rf"\s*{_NUMBER}\s*", v) else None
    return _exact(v) if _plain_number(v) else None


def _fits_exact_contract(x: Fraction) -> bool:
    return len(_seconds_text(x).replace(".", "").lstrip("0")) <= _MAX_SECONDS_DIGITS


def read_duration(r: dict) -> dict:
    """Every place the row states a total duration, read once.

    `minutes`/`seconds`/`source` are set only when at least one statement is a closed positive interval, all such
    statements agree exactly, every one-sided bound contains it, and no duration statement was left unread.
    `withheld` lists, verbatim, each statement that gave no number - including the statements that were read
    whenever the row as a whole gives none. Nothing is summed, intersected or completed.

    Against the platform (exact_duration_bounds) this reading is never wider: where a number is offered here the
    platform has a bound containing it or reads no bound at all (it does not read dosage_ranges.reps text).
    It is narrower in that a one-sided bound gives no number here (the platform keeps the other side open), a
    disagreement gives none (the platform intersects ranges and ignores scalars beside a range), and a bare number
    under `duration` gives none (the platform reads minutes).
    """
    d = r.get("dosage_ranges")
    d = d if isinstance(d, dict) else {}
    read, withheld = [], []  # read: {field, text, low, high (seconds, None = open), unit, kind}

    def keep(field, text, reason):
        withheld.append({"field": field, "text": text, "reason": reason})

    def statement(field, text, low, high, unit, kind="closed"):
        if any(x is not None and not _fits_exact_contract(x) for x in (low, high)):
            keep(field, text, EXCEEDS_EXACT_CONTRACT)
        else:
            read.append({"field": field, "text": text, "low": low, "high": high, "unit": unit, "kind": kind})

    def range_keys(alias, unit):
        keys = {k: d[k] for k in (alias + "_min", alias + "_max") if d.get(k) is not None}
        if not keys:
            return
        field = f"dosage_ranges.{alias}_min/{alias}_max"
        text = json.dumps(keys, ensure_ascii=False, sort_keys=True)
        # Standalone `duration_min` holding a whole-field interval WITH an explicit minute unit
        # (e.g. V1259_W14_* '15-25 min', no `duration_max`): unambiguously "duration (in minutes)", not an
        # open lower bound. A single value ('20 min', '20', 20) remains ambiguous between "minimum 20 min"
        # and "exact 20 min" and stays `minimum_or_exact_not_stated`.
        if alias == "duration" and len(keys) == 1 and isinstance(keys.get("duration_min"), str):
            raw_val = keys["duration_min"]
            m = _QUANTITY.fullmatch(raw_val)
            suffix = re.sub(r"\s+session$", "", m.group(3).strip().casefold()) if m else ""
            if m and suffix:
                if suffix not in _SECONDS_PER_UNIT:
                    return keep(field, text, NOT_WHOLE_QUANTITY)
                if _SECONDS_PER_UNIT[suffix] != unit:
                    return keep(field, text, UNIT_CONFLICTS_WITH_KEY)
                low, high = _exact(m.group(1)), _exact(m.group(2) or m.group(1))
                if low is None or high is None or not 0 < low <= high:
                    return keep(field, text, NOT_POSITIVE_INTERVAL)
                kind = "closed" if m.group(2) is not None else "minimum_or_exact"
                return statement(field, text, low * unit, high * unit, unit, kind)
        numbers = {k: _key_number(v) for k, v in keys.items()}
        low, high = numbers.get(alias + "_min"), numbers.get(alias + "_max")
        if any(n is None or n <= 0 for n in numbers.values()) or (len(numbers) == 2 and low > high):
            keep(field, text, NOT_POSITIVE_INTERVAL)
        elif len(numbers) == 2:
            statement(field, text, low * unit, high * unit, unit)
        elif low is not None and alias == "duration":
            # duration_min with no duration_max. This file read it as exactly that many minutes; the platform
            # reads an open minimum. The key does not say which, so alone it gives no number. It is compared as
            # the exact value: only an equal statement satisfies both readings.
            statement(field, text, low * unit, low * unit, unit, "minimum_or_exact")
        elif low is not None:
            statement(field, text, low * unit, None, unit, "lower")
        else:
            statement(field, text, None, high * unit, unit, "upper")

    def scalar_key(alias, key_unit):
        v = d.get(alias)
        if v is None:
            return
        field, text = f"dosage_ranges.{alias}", json.dumps({alias: v}, ensure_ascii=False, sort_keys=True)
        unit_in_key = alias != "duration"
        if isinstance(v, bool) or not isinstance(v, (int, float, str)):
            return keep(field, text, NOT_POSITIVE_INTERVAL if isinstance(v, bool) else NOT_WHOLE_QUANTITY)
        if isinstance(v, str):
            # The platform's grammar for these keys: one quantity; a bare number is in the unit of the key.
            m = _QUANTITY.fullmatch(v)
            if not m:
                return keep(field, text, NOT_WHOLE_QUANTITY)
            suffix = re.sub(r"\s+session$", "", m.group(3).strip().casefold())
            low, high = _exact(m.group(1)), _exact(m.group(2) or m.group(1))
            if suffix and suffix not in _SECONDS_PER_UNIT:
                return keep(field, text, NOT_WHOLE_QUANTITY)
            unit = _SECONDS_PER_UNIT[suffix] if suffix else key_unit
            if suffix and unit_in_key and unit != key_unit:
                return keep(field, text, UNIT_CONFLICTS_WITH_KEY)
        else:
            low = high = _exact(v) if _plain_number(v) else None
            suffix, unit = "", key_unit
        if low is None or high is None or not 0 < low <= high:
            return keep(field, text, NOT_POSITIVE_INTERVAL)
        if not suffix and not unit_in_key:
            return keep(field, text, UNIT_NOT_STATED)
        statement(field, text, low * unit, high * unit, unit)

    # 1. The duration keys, in the order they were always read: minutes (duration_min/_max, duration_minutes),
    #    then seconds. A key is read or kept verbatim; none is skipped.
    for alias, unit in _DURATION_KEYS:
        range_keys(alias, unit)
        scalar_key(alias, unit)
    # 2. A repetitions field that explicitly holds a time.
    for field, v in (("dosage_ranges.reps", d.get("reps")), ("default_reps", r.get("default_reps"))):
        if not isinstance(v, str):
            continue
        q, seconds = _quantity(v), duration_from_text(v)
        if seconds is not None:
            statement(field, v, seconds[0], seconds[1], q[2])
        elif q is not None:
            keep(field, v, NOT_POSITIVE_INTERVAL)
        elif _NAMES_TIME.search(v.casefold()):
            keep(field, v, NOT_WHOLE_QUANTITY)

    out = {"minutes": None, "seconds": None, "source": None, "withheld": withheld}
    if not read:
        return out
    intervals = [s for s in read if s["kind"] in ("closed", "minimum_or_exact")]
    lower = [s["low"] for s in read if s["kind"] == "lower"]
    upper = [s["high"] for s in read if s["kind"] == "upper"]
    if intervals:
        low, high = intervals[0]["low"], intervals[0]["high"]
        conflict = (any((s["low"], s["high"]) != (low, high) for s in intervals)
                    or any(low < x for x in lower) or any(high > x for x in upper))
    else:
        conflict = bool(lower and upper) and max(lower) > min(upper)
    stated_whole = any(s["kind"] == "closed" for s in read)
    if not conflict and not withheld and stated_whole:
        first = intervals[0]
        as_float = first["unit"] == 1
        out.update(minutes=[_shown(low / 60, as_float), _shown(high / 60, as_float)],
                   seconds=[_seconds_text(low), _seconds_text(high)], source=first["field"])
        return out

    def reason(s):
        if conflict:
            return CONFLICTING_STATEMENTS
        if s["kind"] in ("lower", "upper"):
            return ONE_SIDED_BOUND
        if s["kind"] == "minimum_or_exact" and not stated_whole:
            return MINIMUM_OR_EXACT_NOT_STATED
        return OTHER_STATEMENT_NOT_READ

    out["withheld"] = sorted(withheld + [{"field": s["field"], "text": s["text"], "reason": reason(s)} for s in read],
                             key=lambda w: w["field"])
    return out


# ── SETS, REPETITIONS, HOLD: A CLOSED STATEMENT, ONE STATED SIDE, OR NO NUMBER ───────────────────────────────────
# Root (2026-11-29, same class as the duration gaps): `num_range` took the first bound it found as the whole
# quantity. `hold_max` alone became an exact hold (72 mounted, 532 production rows), `reps_min` alone an exact count,
# `hold_min` was never read, a reversed pair was swapped, a malformed second bound was skipped and a flat value that
# disagreed with the pair was ignored. The platform (registry_dose_support._bounds) reads one bound as one side
# with the other side open.
# Now: a [low, high] comes only from a statement that is closed by itself - an explicit _min/_max pair, or a whole
# flat number or range. A single bound stays that one side, in `quantity_limits`. A malformed, reversed or
# disagreeing statement gives no number, and every statement of that dimension is kept verbatim in
# `quantity_withheld`. No side is made up; nothing is swapped, intersected, converted against its key or defaulted.
NOT_VALID_BOUND = "not_a_valid_bound"                    # a _min/_max key holding something that is not an amount
REVERSED_BOUNDS = "reversed_bounds"                      # minimum above maximum
NOT_POSITIVE_QUANTITY = "not_a_positive_quantity"        # a count of exactly zero, or "at most zero"
TIME_STATED_IN_REPS = "time_stated_in_reps"              # count keys beside a `reps` text that is a time quantity
# The keys the platform reads for each dimension (_bounds: FIELDS and its aliases), with the seconds in one unit of
# the key; None marks a count. hold_min/hold_max are seconds, the reading hold_max always had here.
_QUANTITY_KEYS = {"sets": (("sets", None),), "reps": (("reps", None),),
                  "hold_s": (("hold", 1), ("hold_sec", 1), ("hold_seconds", 1), ("hold_minutes", 60))}
_COUNT_TEXT = re.compile(r"\s*" + _R + r"\s*")           # the flat count grammar this file always had: '10', '8-12'


def _read_statements(d: dict, aliases, time_text_is_duration: bool = False, zero_is_none: bool = False) -> dict:
    """One dimension, every key that states it, read once.

    `range`: [low, high] when at least one statement is closed, all closed statements are the same interval and
    every single bound contains it. `limit`: the stated side(s) when there are only single bounds that do not
    contradict each other. `withheld`: verbatim, each statement that gave neither - and, when one of them is
    malformed or they disagree, all of them. Text that is not a quantity at all ('as tolerated', 'multiple') states
    no competing number: it is kept verbatim and an explicit pair beside it stays.
    """
    read, kept = [], []

    def keep(field, text, reason, blocks=True):
        kept.append({"field": field, "text": text, "reason": reason, "blocks": blocks})

    for alias, unit in aliases:
        scale = unit or 1
        keys = {k: d[k] for k in (alias + "_min", alias + "_max") if d.get(k) is not None}
        if keys:
            field = f"dosage_ranges.{alias}_min/{alias}_max"
            text = json.dumps(keys, ensure_ascii=False, sort_keys=True)
            numbers = {k: _key_number(v) for k, v in keys.items()}
            low, high = numbers.get(alias + "_min"), numbers.get(alias + "_max")
            if any(n is None for n in numbers.values()):
                keep(field, text, NOT_VALID_BOUND)
            elif len(numbers) == 2 and low > high:
                keep(field, text, REVERSED_BOUNDS)
            else:
                read.append({"field": field, "text": text, "low": None if low is None else low * scale,
                             "high": None if high is None else high * scale})
        v = d.get(alias)
        if v is None:
            continue
        field, text = f"dosage_ranges.{alias}", json.dumps({alias: v}, ensure_ascii=False, sort_keys=True)
        suffix = ""
        if isinstance(v, str):
            m = (_COUNT_TEXT if unit is None else _QUANTITY).fullmatch(v)
            suffix = m.group(3).strip().casefold() if m and unit is not None else ""
            if not m or (suffix and suffix not in _SECONDS_PER_UNIT):
                if time_text_is_duration and (_quantity(v) is not None or _NAMES_TIME.search(v.casefold())):
                    continue  # a time written in `reps`: read_duration reads it or keeps it, once
                keep(field, text, NOT_WHOLE_QUANTITY, blocks=False)
                continue
            low, high = _exact(m.group(1)), _exact(m.group(2) or m.group(1))
            if suffix and alias != "hold" and _SECONDS_PER_UNIT[suffix] != unit:
                keep(field, text, UNIT_CONFLICTS_WITH_KEY)  # 'hold_seconds': '10-15 minutes' is not converted
                continue
            if suffix:
                scale = _SECONDS_PER_UNIT[suffix]
        elif _plain_number(v):
            low = high = _exact(v)
        else:
            keep(field, text, NOT_WHOLE_QUANTITY)
            continue
        if low is None or high is None:
            keep(field, text, NOT_WHOLE_QUANTITY)
        elif low > high:
            keep(field, text, REVERSED_BOUNDS)
        elif alias == "hold" and not suffix and high > 0:
            keep(field, text, UNIT_NOT_STATED)  # as with `duration`: a bare number under the bare key names no unit
        else:
            read.append({"field": field, "text": text, "low": low * scale, "high": high * scale})

    out = {"range": None, "limit": None, "withheld": [{k: w[k] for k in ("field", "text", "reason")} for w in kept],
           "read": [{"field": s["field"], "text": s["text"]} for s in read]}
    if not read:
        return out

    def give_none(reason):
        out["withheld"] = sorted(out["withheld"] + [{"field": s["field"], "text": s["text"], "reason": reason}
                                                    for s in read], key=lambda w: w["field"])
        return out

    if any(w["blocks"] for w in kept):
        return give_none(OTHER_STATEMENT_NOT_READ)
    closed = [(s["low"], s["high"]) for s in read if s["low"] is not None and s["high"] is not None]
    lower = {s["low"] for s in read if s["high"] is None}
    upper = {s["high"] for s in read if s["low"] is None}
    if closed:
        low, high = closed[0]
        conflict = any(c != closed[0] for c in closed) or any(low < x for x in lower) or any(high > x for x in upper)
    else:
        # Single bounds only. Two different bounds for the same side are two statements, not one tighter bound.
        low, high = max(lower, default=None), min(upper, default=None)
        conflict = len(lower) > 1 or len(upper) > 1 or (low is not None and high is not None and low > high)
    if conflict:
        return give_none(CONFLICTING_STATEMENTS)
    if high is not None and high == 0:
        # Nothing above zero is stated. For a hold that is the stored "no hold" (hold_max 0, hold_seconds 0).
        return out if zero_is_none else give_none(NOT_POSITIVE_QUANTITY)
    if closed:
        out["range"] = [_shown(low), _shown(high)]
    else:
        out["limit"] = {"min": None if low is None else _shown(low), "max": None if high is None else _shown(high),
                        "source": ", ".join(s["field"] for s in read)}
    return out


def read_quantity(d: dict, name: str) -> dict:
    """`sets`, `reps` or `hold_s` (seconds) of a dosage_ranges object: {range, limit, withheld}."""
    return _read_statements(d if isinstance(d, dict) else {}, _QUANTITY_KEYS[name],
                            time_text_is_duration=name == "reps", zero_is_none=name == "hold_s")


def build_dose(r: dict, template_keys: set[str]) -> dict:
    r = prescribing_row(r)
    d = r.get("dosage_ranges") or {}
    key = json.dumps(d, sort_keys=True)
    quantity = {name: read_quantity(d, name) for name in _QUANTITY_KEYS}
    sets, reps, hold = (quantity[name]["range"] for name in ("sets", "reps", "hold_s"))
    duration = read_duration(r)
    dur = duration["minutes"]
    counted = quantity["reps"]
    if (reps or counted["limit"]) and _quantity(d.get("reps")) is not None:
        # "30-60 seconds" is a time, not reps - also when the duration itself is withheld (conflict, unread
        # statement, "0 min"): the count keys beside it must not stand in as the dose. They are kept verbatim.
        counted["withheld"] = counted["withheld"] + [{**s, "reason": TIME_STATED_IN_REPS} for s in counted["read"]]
        reps = counted["limit"] = None
    inten = None
    rpe_max, rpe_min = d.get("rpe_max"), d.get("rpe_min")
    explicit_scale = next((str(d[k]).strip() for k in ("rpe_scale", "intensity_scale", "scale")
                           if isinstance(d.get(k), str) and d[k].strip()), None)
    if (_plain_number(rpe_max) and 0 < rpe_max <= 20
            and not (_plain_number(rpe_min) and rpe_min > rpe_max)):
        # Borg 6-20 and CR10 (0-10) overlap on [6, 10]: an explicit range inside [6, 10] with no named scale
        # cannot distinguish "very light (6-9/20)" from "near-maximal (6-9/10)" -> withhold intensity.
        ambiguous_scale = (explicit_scale is None and _plain_number(rpe_min)
                           and 6 <= rpe_min <= rpe_max <= 10)
        if not ambiguous_scale:
            scale = explicit_scale or ("Borg6-20" if rpe_max > 10 else "RPE0-10")
            inten = {"scale": scale, "max": rpe_max}
    sched = parse_frequency(d.get("frequency") or r.get("default_frequency"))
    dtype = "time" if dur and not reps else "reps" if reps else "unknown"
    if dtype == "reps" and reps == [1, 1] and not sets:
        dtype = "task"

    if key in template_keys:
        quality = "template_suspect"
    elif dtype == "unknown" or sched["pattern"] == "unknown":
        quality = "incomplete" if (sets or reps or dur or sched["pattern"] != "unknown") else "unknown"
    elif sched["pattern"] == "scheduled" and not sched["days_per_week"]:
        quality = "incomplete"
    else:
        quality = "ok"
    out = {"type": dtype, "sets": sets, "reps": reps, "duration_min": dur, "hold_s": hold, "intensity": inten,
            "schedule": sched, "quality": quality, "provenance": "code_normalized:v1",
            # The same duration in exact seconds (decimal strings), where it was read, and what was not read.
            "duration_seconds": duration["seconds"], "duration_source": duration["source"],
            "duration_withheld": duration["withheld"],
            # sets / reps / hold_s above are closed [low, high] statements only. A single stated bound is here as
            # {min, max, source} with the unstated side null; a statement that gave neither is kept verbatim.
            "quantity_limits": {name: q["limit"] for name, q in quantity.items() if q["limit"]},
            "quantity_withheld": [{"dimension": name, **w} for name, q in quantity.items() for w in q["withheld"]]}
    from .quantity_scope import infer_quantity_scope
    if scope := infer_quantity_scope(r, duration):
        out["quantity_scope"] = scope
    return out


def explicit_default_bounds(row: dict) -> dict:
    """Read independently recorded defaults, never numbers from a suspect range.

    Only whole-field numeric expressions are interpreted. Conditional text,
    protocol descriptions and unknown units remain unparsed. The platform's
    default_hold column is seconds unless the stored text states another unit.
    """
    row = prescribing_row(row)
    out = {}
    for field, key, units in (
        ("default_sets", "sets", r"sets?"),
        ("default_reps", "reps", r"reps?|repetitions?"),
        ("default_hold", "hold_s", r"s|sec|seconds?"),
    ):
        value = str(row.get(field) or "").strip().lower()
        match = re.fullmatch(_R + rf"\s*(?:{units})?", value)
        if match:
            interval = rng(match.group(1), match.group(2))
            if interval and interval[0] > 0:
                out[key] = interval
    # The one whole-quantity reading (above) for a default that states a time unit.
    minutes = time_from_text(row.get("default_reps"))
    if minutes:
        out["duration_min"] = minutes
    hold = duration_from_text(row.get("default_hold"))
    if hold:
        out["hold_s"] = [_shown(x) for x in hold]
    return out


def find_templates(rows: list[dict]) -> dict[str, dict]:
    by = defaultdict(list)
    for r in rows:
        by[json.dumps(r.get("dosage_ranges") or {}, sort_keys=True)].append(r)
    out = {}
    for k, rs in by.items():
        specs = {x["specialty"] for x in rs}
        if len(rs) >= TEMPLATE_MIN_ROWS and len(specs) >= TEMPLATE_MIN_SPECIALTIES:
            out[k] = {"rows": len(rs), "specialties": len(specs)}
    return out


def normalize_rows(rows: list[dict]) -> list[dict]:
    """Return copies of the rows with `dose_v1` attached."""
    templates = set(find_templates(rows))
    out = []
    for r in rows:
        r = dict(r)
        r["dose_v1"] = build_dose(r, templates)
        out.append(r)
    return out
