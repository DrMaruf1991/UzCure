"""Compare recorded dose dimensions without treating missing data as permission.

This parses registry quantities, not clinical rules. Unrecognised prose/units are
UNKNOWN; no clinical range, frequency or patient restriction is manufactured.
"""
from __future__ import annotations

import math
import re
from typing import Any, Mapping

from app.domain.exercise_cadence import WEEKLY, read_cadence_text
from app.features.plan_generation.application.ports import RegistryExercise


FIELDS = {
    "sets": ("sets", "sets", "default_sets"),
    "reps": ("reps", "reps", "default_reps"),
    "hold_seconds": ("hold", "seconds", "default_hold"),
    "duration_minutes": ("duration", "minutes", None),
    "days_per_week": ("days", "days/week", None),
    "sessions_per_day_min": ("sessions_per_day", "sessions/day", None),
    "sessions_per_day_max": ("sessions_per_day", "sessions/day", None),
    "sessions_per_week_min": ("sessions_per_week", "sessions/week", None),
    "sessions_per_week_max": ("sessions_per_week", "sessions/week", None),
    "rest_seconds": ("rest", "seconds", None),
}
# Fields a dose candidate names by its dimension, not by one bound (dose_candidates: "sessions_per_day": {min, max}).
_RANGE_DIMENSIONS = frozenset({"sessions_per_day_min", "sessions_per_day_max",
                               "sessions_per_week_min", "sessions_per_week_max"})
_NUMBER = r"\d+(?:[.,]\d+)?"
_QUANTITY = re.compile(rf"^\s*({_NUMBER})(?:\s*[-–—]\s*({_NUMBER}))?\s*(.*?)\s*$")
# Registry unit grammar. These are conversions, not recommended clinical doses.
_TIME_UNITS = {"s": 1.0, "sec": 1.0, "seconds": 1.0,
               "min": 60.0, "minutes": 60.0, "h": 3600.0, "hours": 3600.0}


def _number(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        return None
    try:
        out = float(value.replace(",", ".") if isinstance(value, str) else value)
    except ValueError:
        return None
    return out if math.isfinite(out) and out >= 0 else None


def _interval(value: Any, unit: str, *, explicit_unit: bool = False) -> tuple[float, float] | None:
    match = _QUANTITY.fullmatch(str(value)) if value is not None and not isinstance(value, bool) else None
    if not match:
        return None
    low, high = _number(match[1]), _number(match[2] or match[1])
    suffix = match[3].strip().casefold()
    if low is None or high is None or low > high:
        return None
    factor = 1.0
    if unit in {"seconds", "minutes"}:
        # A legacy repetitions field can explicitly contain a session duration.
        suffix = re.sub(r"\s+session$", "", suffix)
        if suffix:
            if suffix not in _TIME_UNITS:
                return None
            factor = _TIME_UNITS[suffix] / (60 if unit == "minutes" else 1)
        elif explicit_unit:
            return None
    elif suffix and suffix != unit:
        return None
    elif explicit_unit and not suffix:
        return None
    return low * factor, high * factor


# THE ROW'S OWN FREQUENCY TEXT, READ ONLY WHERE IT IS UNAMBIGUOUS (REG-PARSE, 2026-10-23). The comparator never read it,
# so every row stating "daily" or "2x daily" (397 + 371 of 2,452 active rows) compared its cadence as UNKNOWN (no
# comparable numeric quantity), and the server's support row was UNSUPPORTED on that dimension alone (saved jobs
# 61/62/64: 6/4/5 rows). An explicit range or scalar in dosage_ranges stays the registry's quantity: the text is read
# only where neither exists, and a text that disagrees with one gives no bound (_agrees).
# The shared whole-string cadence grammar owns this reading. Daily forms state every day and only an explicit
# daily session count; weekly sessions are not days, and intervals/conditions supply neither daily quantity.
# Unreadable qualifiers and phase limits stay UNKNOWN. Registry unit grammar, not a clinical rule.
_CADENCE_FIELDS = frozenset({"days_per_week", "sessions_per_day_min", "sessions_per_day_max",
                             "sessions_per_week_min", "sessions_per_week_max"})
_WEEKLY_SESSION_FIELDS = frozenset({"sessions_per_week_min", "sessions_per_week_max"})


def frequency_statement(row: RegistryExercise) -> tuple[str, str] | None:
    """(the row's frequency text, the field it is in), or None."""
    default = str(getattr(row, "default_frequency", None) or "").strip()
    if default:
        return default, "default_frequency"
    ranges = row.dosage_ranges if isinstance(row.dosage_ranges, Mapping) else {}
    stated = str(ranges.get("frequency") or "").strip()
    return (stated, "dosage_ranges.frequency") if stated else None


def _frequency_bounds(row: RegistryExercise, field: str) -> tuple[float, float, str] | None:
    statement = frequency_statement(row)
    if statement is None or field not in _CADENCE_FIELDS:
        return None
    text, source = statement
    read = read_cadence_text(text)
    if field in _WEEKLY_SESSION_FIELDS:
        # Sessions a week, read only from a weekly session statement ("2-3x weekly"): never from days or a day count.
        span = read.sessions_per_week if read is not None and read.form == WEEKLY else None
        return (float(span[0]), float(span[1]), source) if span is not None else None
    if read is None or read.form != WEEKLY or read.sessions_per_week is not None:
        return None
    if field == "days_per_week":
        return 7.0, 7.0, source
    span = read.sessions_per_day
    return (float(span[0]), float(span[1]), source) if span is not None else None


def _agrees(stated: tuple[float, float, str] | None, low: float | None, high: float | None) -> bool:
    """No frequency text, or one whose bounds overlap the registry's explicit range or scalar."""
    if stated is None:
        return True
    return not ((low is not None and stated[1] < low) or (high is not None and stated[0] > high))


UNREVIEWED_PLACEHOLDER = "unreviewed_placeholder_range"


def is_unreviewed_placeholder(row: RegistryExercise) -> bool:
    """Whether the row's dose lacks current review because it is pending review or carries a known bulk placeholder.

    Unless the row holds a valid current Source3 dose review receipt (`has_current_dose_review`), it is
    classified as unreviewed if either `exercise_id` has a pending dose review (`has_pending_dose_review`)
    or its stored `dosage_ranges` matches any known bulk-fill placeholder shape from the hash-checked
    review record (`is_known_bulk_placeholder_range`), independent of exercise ID.

    This is read-only generation classification, not write authority. Owner decision 2026-11-12: a dose
    taken from such a row is a labelled proposal, never registry support.
    """
    from app.features.plan_generation.domain.registry_dose_review import has_current_dose_review
    if has_current_dose_review(row):
        return False
    from app.services.registry_metadata_review import has_pending_dose_review, is_known_bulk_placeholder_range

    eid = getattr(row, "exercise_id", "")
    return has_pending_dose_review(eid) or is_known_bulk_placeholder_range(getattr(row, "dosage_ranges", None))


def _bounds(row: RegistryExercise, field: str, *, reviewed_only: bool = True) -> tuple[float | None, float | None, str] | None:
    if reviewed_only and is_unreviewed_placeholder(row):
        return None
    if field == "duration_minutes":
        # ONE READING OF THE ROW'S DURATION (2026-11-12). The minutes bounds are the exact seconds bounds shown in
        # minutes, not a second float reading of the same keys: "111 seconds" read through a 1/60 float factor
        # gave 1.8499999999999999, and a stated 1.85 minutes was CONTRADICTED by its own source (82 of 1,200
        # terminating quantities, executed by root). Display only; the comparison itself is exact (below).
        exact = exact_duration_bounds(row)
        if exact is None:
            return None
        return (float(exact[0] / 60) if exact[0] is not None else None,
                float(exact[1] / 60) if exact[1] is not None else None, exact[2])
    key, unit, default_name = FIELDS[field]
    ranges = row.dosage_ranges if isinstance(row.dosage_ranges, Mapping) else {}
    # A unit in the key is authoritative. Do not read seconds as minutes.
    aliases = [(key, 1.0)]
    if unit in {"seconds", "minutes"}:
        aliases += [(f"{key}_seconds", 1.0 if unit == "seconds" else 1 / 60),
                    (f"{key}_minutes", 60.0 if unit == "seconds" else 1.0)]
    elif field == "days_per_week":
        aliases.append((field, 1.0))
    found = []
    for alias, factor in aliases:
        if any(f"{alias}_{side}" in ranges for side in ("min", "max")):
            raw_low, raw_high = ranges.get(f"{alias}_min"), ranges.get(f"{alias}_max")
            low, high = _number(raw_low), _number(raw_high)
            if (raw_low is not None and low is None) or (raw_high is not None and high is None):
                return None
            if low is None and high is None:
                return None
            found.append((low * factor if low is not None else None,
                          high * factor if high is not None else None, alias))
    if found:
        low = max((v[0] for v in found if v[0] is not None), default=None)
        high = min((v[1] for v in found if v[1] is not None), default=None)
        if low is not None and high is not None and low > high:
            return None
        if not _agrees(_frequency_bounds(row, field), low, high):
            return None  # a range and the row's own frequency text that disagree: no bound
        return low, high, ", ".join(v[2] for v in found)
    for alias, factor in aliases:
        if alias in ranges and ranges[alias] not in (None, ""):
            # Scalar keys already declare their dimension; an explicit text unit still wins.
            parsed = _interval(ranges[alias], unit)
            if parsed:
                # Apply key conversion only to bare quantities (text units convert themselves).
                match = _QUANTITY.fullmatch(str(ranges[alias]))
                factor = factor if match and not match[3].strip() else 1.0
                low, high = parsed[0] * factor, parsed[1] * factor
                if not _agrees(_frequency_bounds(row, field), low, high):
                    return None  # a scalar and the row's own frequency text that disagree: no bound
                return low, high, alias
            return None
    if field in _CADENCE_FIELDS:
        # Neither a range nor a scalar: the row's own unambiguous frequency text, if any.
        stated = _frequency_bounds(row, field)
        return (stated[0], stated[1], stated[2]) if stated is not None else None
    default = getattr(row, default_name, None) if default_name else None
    parsed = _interval(default, unit)
    if parsed:
        return *parsed, str(default_name)
    if field == "duration_minutes":
        # Only an explicit time unit may reclassify a legacy repetitions value.
        parsed = _interval(row.default_reps, unit, explicit_unit=True)
        if parsed:
            return *parsed, "default_reps (explicit time unit)"
    # Sessions per week are not days per week. Do not infer one from the other.
    return None


# ── THE EXACT TOTAL DURATION, IN SECONDS (app/domain/duration_quantity.py) ────────────────────────────────────────
# The float reading above serves the legacy integer-minute field and is unchanged. The exact authority is compared
# exactly: the same registry keys, the same unit grammar and the same precedence as `_bounds` reads for the duration
# dimension, with every quantity a Fraction and every conversion an integer multiplication (1, 60, 3600). No float
# takes part, so "30-60 seconds" has the endpoints 30 and 60, and 0.1 min is 6 seconds, not 6.000000000000001.
_SECONDS_PER_UNIT = {"s": 1, "sec": 1, "seconds": 1, "min": 60, "minutes": 60, "h": 3600, "hours": 3600}
DURATION_SECONDS = "duration_seconds"


def _exact_number(value: Any):
    from decimal import Decimal, InvalidOperation
    from fractions import Fraction

    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        return None
    # A float in the registry's JSON is read by its shortest decimal spelling: the literal the row states.
    text = repr(value) if isinstance(value, float) else str(value).strip().replace(",", ".")
    try:
        number = Decimal(text)
    except InvalidOperation:
        return None
    return Fraction(number) if number.is_finite() and number >= 0 else None


def _exact_seconds_interval(value: Any, bare_unit_seconds: int | None, *, explicit_unit: bool = False):
    """(low, high) in exact seconds of "30", "30-60 seconds", "1,5 min". A bare number is in `bare_unit_seconds`;
    with `explicit_unit` a bare number states no duration."""
    match = _QUANTITY.fullmatch(str(value)) if value is not None and not isinstance(value, bool) else None
    if not match:
        return None
    low, high = _exact_number(match[1]), _exact_number(match[2] or match[1])
    suffix = re.sub(r"\s+session$", "", match[3].strip().casefold())
    if low is None or high is None or low > high:
        return None
    if suffix:
        if suffix not in _SECONDS_PER_UNIT:
            return None
        factor = _SECONDS_PER_UNIT[suffix]
    elif explicit_unit or bare_unit_seconds is None:
        return None
    else:
        factor = bare_unit_seconds
    return low * factor, high * factor


def exact_duration_bounds(row: RegistryExercise):
    """(low, high, source) of the row's total duration in exact seconds (either bound may be None), or None when
    the row records no unambiguous duration. Mirrors `_bounds(row, "duration_minutes")` key for key."""
    ranges = row.dosage_ranges if isinstance(row.dosage_ranges, Mapping) else {}
    # A unit in the key is authoritative; the bare `duration` key is in minutes, as the legacy reading has it.
    aliases = (("duration", 60), ("duration_seconds", 1), ("duration_minutes", 60))
    found = []
    for alias, factor in aliases:
        if any(f"{alias}_{side}" in ranges for side in ("min", "max")):
            raw_low, raw_high = ranges.get(f"{alias}_min"), ranges.get(f"{alias}_max")
            low, high = _exact_number(raw_low), _exact_number(raw_high)
            if (raw_low is not None and low is None) or (raw_high is not None and high is None):
                return None
            if low is None and high is None:
                return None
            found.append((low * factor if low is not None else None,
                          high * factor if high is not None else None, alias))
    if found:
        low = max((v[0] for v in found if v[0] is not None), default=None)
        high = min((v[1] for v in found if v[1] is not None), default=None)
        if low is not None and high is not None and low > high:
            return None
        return low, high, ", ".join(v[2] for v in found)
    for alias, factor in aliases:
        if alias in ranges and ranges[alias] not in (None, ""):
            parsed = _exact_seconds_interval(ranges[alias], factor)
            return (parsed[0], parsed[1], alias) if parsed else None
    # Only an explicit time unit may reclassify a legacy repetitions value.
    parsed = _exact_seconds_interval(getattr(row, "default_reps", None), None, explicit_unit=True)
    return (parsed[0], parsed[1], "default_reps (explicit time unit)") if parsed else None


def _seconds_text(value) -> str | None:
    from app.domain.duration_quantity import DurationRefused, from_fraction

    if value is None:
        return None
    if value == 0:
        return "0"
    try:
        return from_fraction(value)
    except DurationRefused:
        return None


def _exact_duration_comparison(exercise: Mapping[str, Any], row: RegistryExercise) -> dict[str, dict[str, Any]]:
    from app.domain.duration_quantity import DurationRefused, as_fraction

    raw = exercise.get(DURATION_SECONDS)
    if raw in (None, ""):
        return {}
    unknown = {DURATION_SECONDS: {"state": "UNKNOWN", "reason": "no unambiguous comparable registry quantity"}}
    try:
        value = as_fraction(raw)
    except DurationRefused:
        return unknown
    if is_unreviewed_placeholder(row):
        return {DURATION_SECONDS: {"state": "UNKNOWN", "reason": UNREVIEWED_PLACEHOLDER}}
    bounds = exact_duration_bounds(row)
    if bounds is None:
        return unknown
    low, high, source = bounds
    outside = (low is not None and value < low) or (high is not None and value > high)
    # Bounds are stated as canonical decimal strings: exact, JSON-safe and never a float.
    return {DURATION_SECONDS: {"state": "CONTRADICTED" if outside else "SUPPORTED", "min": _seconds_text(low),
                               "max": _seconds_text(high), "unit": "seconds", "source": source}}


def dose_comparison(exercise: Mapping[str, Any], row: RegistryExercise) -> dict[str, dict[str, Any]]:
    from app.domain.amount_requirement import AMOUNT_FIELDS, NOT_REQUIRED, registry_requirement
    requirement = registry_requirement(row)
    result = {}
    unreviewed = is_unreviewed_placeholder(row)
    for field in FIELDS:
        raw = exercise.get(field)
        if raw in (None, ""):
            continue
        value = _number(raw)
        bounds = _bounds(row, field)
        if value is None or bounds is None:
            result[field] = ({"state": "UNKNOWN", "reason": UNREVIEWED_PLACEHOLDER} if unreviewed and value is not None
                             else {"state": "UNKNOWN", "reason": "no unambiguous comparable registry quantity"})
            continue
        low, high, source = bounds
        outside = (low is not None and value < low) or (high is not None and value > high)
        if field == "duration_minutes":
            # Compared exactly, in seconds, against the same exact bounds; no float and no tolerance.
            stated, exact = _exact_number(raw), exact_duration_bounds(row)
            if stated is not None and exact is not None:
                outside = ((exact[0] is not None and stated * 60 < exact[0])
                           or (exact[1] is not None and stated * 60 > exact[1]))
        result[field] = {"state": "CONTRADICTED" if outside else "SUPPORTED", "min": low,
                         "max": high, "unit": FIELDS[field][1], "source": source}
        statement = frequency_statement(row)
        if statement is not None and source == statement[1]:
            result[field]["source_text"] = statement[0]  # what was compared, verbatim
    # The cadence label is rendered by the server from days_per_week
    # (application/cadence_label.py); there is no authored frequency prose to compare.
    result.update(_exact_duration_comparison(exercise, row))
    result.update(_typed_cadence_comparison(exercise, row))
    if requirement == NOT_REQUIRED:
        for field in AMOUNT_FIELDS:
            if exercise.get(field) is not None:
                result[field] = {"state": "CONTRADICTED", "reason": "reviewed_amount_not_required"}
    return result


def _typed_cadence_comparison(exercise: Mapping[str, Any], row: RegistryExercise) -> dict[str, dict[str, Any]]:
    """The stated form and interval against the row's reviewed text, read by the one grammar."""
    result: dict[str, dict[str, Any]] = {}
    statement = frequency_statement(row)
    read = read_cadence_text(statement[0]) if statement else None
    form, interval = exercise.get("cadence_form"), exercise.get("interval_minutes")
    if form is not None:
        if read is None:
            result["cadence_form"] = {"state": "UNKNOWN", "reason": "no typed cadence recorded on the row"}
        else:
            result["cadence_form"] = {"state": "SUPPORTED" if read.form == form else "CONTRADICTED",
                                      "source": statement[1], "source_text": statement[0]}
    if interval is not None:
        span = read.interval_minutes if read else None
        if span is None or isinstance(interval, bool) or not isinstance(interval, int):
            result["interval_minutes"] = {"state": "UNKNOWN", "reason": "no typed interval recorded on the row"}
        else:
            result["interval_minutes"] = {
                "state": "SUPPORTED" if span[0] <= interval <= span[1] else "CONTRADICTED",
                "min": span[0], "max": span[1], "unit": "minutes", "source": statement[1], "source_text": statement[0]}
    return result


def dose_candidates(row: RegistryExercise) -> dict[str, Any]:
    """What this row records for each dose dimension, typed, for the author (P3, R-F3).

    A dimension the row does not record is absent, so a null in the plan is a recorded "no candidate", not
    an input that never arrived. These are the row's values, not this patient's prescription."""
    from app.domain.amount_requirement import registry_requirement
    registry_requirement(row)
    found: dict[str, Any] = {}
    # An unreviewed placeholder range is still offered, labelled, so the author can propose a dose the doctor
    # confirms (owner decision 2026-11-12); the comparison above never counts it as support.
    unreviewed = is_unreviewed_placeholder(row)
    for field, (key, unit, _default) in FIELDS.items():
        bounds = _bounds(row, field, reviewed_only=False)
        if bounds is not None:
            name = key if field in _RANGE_DIMENSIONS else field
            found[name] = {"min": bounds[0], "max": bounds[1], "unit": unit, "source": bounds[2]}
            if unreviewed:
                found[name]["review"] = UNREVIEWED_PLACEHOLDER
    # The same duration, exactly, in seconds: what the author copies into duration_seconds. A row stating 30-60
    # seconds offers "30" and "60" here; the minutes candidate above shows 0.5 and 1, which integer minutes
    # cannot state.
    exact = exact_duration_bounds(row)
    if exact is not None and (exact[0] is None or exact[0] > 0 or (exact[1] is not None and exact[1] > 0)):
        found[DURATION_SECONDS] = {"min": _seconds_text(exact[0]), "max": _seconds_text(exact[1]),
                                   "unit": "seconds", "source": exact[2]}
        if unreviewed:
            found[DURATION_SECONDS]["review"] = UNREVIEWED_PLACEHOLDER
    statement = frequency_statement(row)
    if statement is not None:
        read = read_cadence_text(statement[0])
        cadence: dict[str, Any] = {"form": read.form if read else None, "text": statement[0]}
        if read is not None:
            cadence.update({name: list(value) for name, value in (
                ("sessions_per_day", read.sessions_per_day), ("sessions_per_week", read.sessions_per_week),
                ("interval_minutes", read.interval_minutes)) if value is not None})
        found["cadence"] = cadence
    return found


def dose_support_state(comparison: Mapping[str, Mapping[str, Any]]) -> str:
    states = {item["state"] for item in comparison.values()}
    if "CONTRADICTED" in states:
        return "CONTRADICTED"
    return "SUPPORTED" if states == {"SUPPORTED"} else "UNKNOWN"
