"""FITT-VP applicability: what each dose field's absence MEANS.

A blank dose cell on the doctor's review screen was one of three different
facts wearing the same face:

  * the field does not apply to this prescription (a hold on a dynamic
    repetition exercise; a rest interval on a single continuous walk);
  * the field is supplied by something else (days a week parsed from the
    frequency label, or the scheduler's daily default);
  * the field is genuinely missing and the doctor should state it.

The clinician could not tell them apart, so every gap read as either "fine"
or "sloppy" depending on mood (design board, Part 6 round 4 D2; Part 7
cycle-3 order item 4). This module states it per field, deterministically,
from the prescription itself. It is a PROJECTION: computed when a job is
read, never stored, never authored by the model, and stripped on the way
back in by the entity's ``extra="ignore"`` when the doctor saves an edit.

States
    stated          the field carries a value
    not_applicable  the prescription's own shape rules the field out
    inherited       the effective value comes from elsewhere; ``value`` says
                    what it is and ``source`` where from
    missing         applicable, unsupplied, and the doctor should decide

Reasons and sources are machine codes; the client localises them.

A PAIN LIMIT IS THE EXERCISE'S OWN (owner decision, 2026-10-01).
``stop_if_pain_exceeds`` is ``stated`` when the exercise carries a value and
the key is ABSENT otherwise: no plan-level value stands in for it and no
"missing" marker asks the doctor for one, so the screen shows a pain limit
only where the exercise has one.
"""

from __future__ import annotations

from typing import Any

from app.domain.exercise_frequency import parse_days_per_week

DOSE_FIELDS: tuple[str, ...] = (
    "sets",
    "reps",
    "hold_seconds",
    "duration_minutes",
    "rest_seconds",
    "days_per_week",
    "stop_if_pain_exceeds",
    "intensity",
    "progression",
    "regression",
)

_EDUCATION_MEDIA_STATE = "not_required"


def _num(value: Any) -> int | float | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return value
    if isinstance(value, str) and value.strip():
        try:
            return float(value)
        except ValueError:
            return None
    return None


def _has(value: Any) -> bool:
    """A dose number counts as stated when present, zero included (a pain
    ceiling of 0 is a real instruction)."""
    return _num(value) is not None


def normalize_hold_seconds(value: Any) -> Any:
    """Legacy zero means no isometric hold; zero rest/pain are separate fields.

    Preserve unparseable dose expressions for their boundary to reject rather
    than extracting a number and inventing an instruction.
    """
    return None if _num(value) == 0 else value


def _text(value: Any) -> str:
    return value.strip() if isinstance(value, str) else ""


def _stated() -> dict[str, Any]:
    return {"state": "stated"}


def _na(reason: str) -> dict[str, Any]:
    return {"state": "not_applicable", "reason": reason}


def _inherited(value: Any, source: str) -> dict[str, Any]:
    return {"state": "inherited", "value": value, "source": source}


def _missing() -> dict[str, Any]:
    return {"state": "missing"}


def applicability_for_exercise(exercise: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """Per-field applicability for one exercise, from its own prescription."""
    sets = _num(exercise.get("sets"))
    reps_stated = _has(exercise.get("reps"))
    hold = _num(normalize_hold_seconds(exercise.get("hold_seconds")))
    hold_stated = hold is not None and hold > 0
    minutes_stated = _has(exercise.get("duration_minutes"))
    repetition_based = reps_stated or hold_stated
    time_based = minutes_stated and not repetition_based
    education = exercise.get("media_state") == _EDUCATION_MEDIA_STATE
    out: dict[str, dict[str, Any]] = {}

    # sets
    if _has(exercise.get("sets")):
        out["sets"] = _stated()
    elif time_based:
        out["sets"] = _na("time_based")
    elif repetition_based:
        out["sets"] = _inherited(1, "single_set_default")
    else:
        out["sets"] = _missing()

    # reps
    if reps_stated:
        out["reps"] = _stated()
    elif time_based:
        out["reps"] = _na("time_based")
    elif hold_stated:
        out["reps"] = _na("hold_based")
    else:
        out["reps"] = _missing()

    # hold
    if hold_stated:
        out["hold_seconds"] = _stated()
    elif time_based:
        out["hold_seconds"] = _na("time_based")
    elif reps_stated:
        out["hold_seconds"] = _na("repetition_based")
    else:
        # nothing states the dose at all: the gap is already named under reps
        out["hold_seconds"] = _na("no_dose_stated")

    # duration
    if minutes_stated:
        out["duration_minutes"] = _stated()
    elif repetition_based:
        out["duration_minutes"] = _na("repetition_based")
    else:
        out["duration_minutes"] = _missing()

    # rest between sets
    if _has(exercise.get("rest_seconds")):
        out["rest_seconds"] = _stated()
    elif time_based:
        out["rest_seconds"] = _na("time_based")
    elif sets is not None and sets > 1:
        out["rest_seconds"] = _missing()
    else:
        out["rest_seconds"] = _na("single_set")

    # days a week: the scheduler's own resolution order, made visible
    if _has(exercise.get("days_per_week")):
        out["days_per_week"] = _stated()
    else:
        parsed = parse_days_per_week(_text(exercise.get("frequency")))
        if parsed is not None:
            out["days_per_week"] = _inherited(parsed, "frequency_label")
        else:
            out["days_per_week"] = _inherited(7, "scheduler_daily_default")

    # pain limit: the exercise's own, or no entry at all
    if _has(exercise.get("stop_if_pain_exceeds")):
        out["stop_if_pain_exceeds"] = _stated()

    # intensity, progression, regression: text; education needs none
    for field in ("intensity", "progression", "regression"):
        if _text(exercise.get(field)):
            out[field] = _stated()
        elif education:
            out[field] = _na("education_item")
        else:
            out[field] = _missing()

    return out


def annotate_dose_applicability(result: dict[str, Any]) -> dict[str, Any]:
    """Return a copy of a job result with ``dose_applicability`` on every
    exercise. Anything that is not a plan with phases is returned unchanged."""
    phases = result.get("phases")
    if not isinstance(phases, list):
        return result
    new_phases: list[Any] = []
    for phase in phases:
        if not isinstance(phase, dict) or not isinstance(phase.get("exercises"), list):
            new_phases.append(phase)
            continue
        exercises = [
            {**ex, "dose_applicability": applicability_for_exercise(ex)}
            if isinstance(ex, dict)
            else ex
            for ex in phase["exercises"]
        ]
        new_phases.append({**phase, "exercises": exercises})
    return {**result, "phases": new_phases}
