"""Compare recorded dose dimensions without treating missing data as permission.

This parses registry quantities, not clinical rules. Unrecognised prose/units are
UNKNOWN; no clinical range, frequency or patient restriction is manufactured.
"""
from __future__ import annotations

import math
import re
from typing import Any, Mapping

from app.features.plan_generation.application.ports import RegistryExercise


FIELDS = {
    "sets": ("sets", "sets", "default_sets"),
    "reps": ("reps", "reps", "default_reps"),
    "hold_seconds": ("hold", "seconds", "default_hold"),
    "duration_minutes": ("duration", "minutes", None),
    "days_per_week": ("days", "days/week", None),
    "rest_seconds": ("rest", "seconds", None),
}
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


def _bounds(row: RegistryExercise, field: str) -> tuple[float | None, float | None, str] | None:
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
        return low, high, ", ".join(v[2] for v in found)
    for alias, factor in aliases:
        if alias in ranges and ranges[alias] not in (None, ""):
            # Scalar keys already declare their dimension; an explicit text unit still wins.
            parsed = _interval(ranges[alias], unit)
            if parsed:
                # Apply key conversion only to bare quantities (text units convert themselves).
                match = _QUANTITY.fullmatch(str(ranges[alias]))
                factor = factor if match and not match[3].strip() else 1.0
                return parsed[0] * factor, parsed[1] * factor, alias
            return None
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


def dose_comparison(exercise: Mapping[str, Any], row: RegistryExercise) -> dict[str, dict[str, Any]]:
    result = {}
    for field in FIELDS:
        raw = exercise.get(field)
        if raw in (None, ""):
            continue
        value = _number(raw)
        bounds = _bounds(row, field)
        if value is None or bounds is None:
            result[field] = {"state": "UNKNOWN", "reason": "no unambiguous comparable registry quantity"}
            continue
        low, high, source = bounds
        outside = (low is not None and value < low) or (high is not None and value > high)
        result[field] = {"state": "CONTRADICTED" if outside else "SUPPORTED", "min": low,
                         "max": high, "unit": FIELDS[field][1], "source": source}
    frequency = str(exercise.get("frequency") or "").strip()
    if frequency:
        ranges = row.dosage_ranges if isinstance(row.dosage_ranges, Mapping) else {}
        recorded = [str(v).strip() for v in (row.default_frequency, ranges.get("frequency")) if v]
        # Arbitrary frequency prose is compared verbatim, never interpreted as a schedule.
        same = any(" ".join(frequency.casefold().split()) == " ".join(v.casefold().split()) for v in recorded)
        result["frequency"] = {"state": "SUPPORTED" if same else "UNKNOWN",
                               "reason": "matches recorded frequency" if same else "frequency not established by registry"}
    return result


def dose_support_state(comparison: Mapping[str, Mapping[str, Any]]) -> str:
    states = {item["state"] for item in comparison.values()}
    if "CONTRADICTED" in states:
        return "CONTRADICTED"
    return "SUPPORTED" if states == {"SUPPORTED"} else "UNKNOWN"
