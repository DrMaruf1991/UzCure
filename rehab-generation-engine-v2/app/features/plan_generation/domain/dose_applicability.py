"""FITT-VP applicability: what each dose field's absence MEANS.

A blank dose cell on the doctor's review screen was one of three different
facts wearing the same face:

  * the field does not apply to this prescription (a hold on a dynamic
    repetition exercise; a rest interval on a single continuous walk);
  * the field is supplied by something else (a single set when sets are
    unstated);
  * the field is genuinely missing and the doctor should state it.

The clinician could not tell them apart, so every gap read as either "fine"
or "sloppy" depending on mood (design board, Part 6 round 4 D2; Part 7
cycle-3 order item 4). This module states it per field, deterministically,
from the prescription itself. It is a PROJECTION: computed when a job is
read, never stored, never authored by the model, and stripped on the way
back in by the entity's ``extra="ignore"`` when the doctor saves an edit.

States (review contract plan-review/1.1.0)
    stated          the field carries a value
    not_applicable  the prescription's own shape rules the field out
    not_stated_ok   blank, and the authoring schema allows the blank for this
                    exercise (domain/entities.Exercise): rest "(if any)", a
                    progression "Null when the exercise is not progressed", a
                    regression "Null when there is nothing to scale back", an
                    intensity only as a cited source states it, sets unstated
                    beside a stated repetition or hold. Not a doctor task.
    missing         applicable, unsupplied, and the plan cannot be delivered
                    as written without it: no amount of the exercise at all,
                    or no days per week (delivery refuses an unstated cadence,
                    plan_writer CADENCE_NOT_STATED). An editable field, never
                    an approval blocker.

MISSING IS THE SCHEMA'S WORD, NOT A TEMPLATE'S (owner rule 2026-10-11, UI-R2).
Every blank intensity, progression, regression and multi-set rest was projected
as "missing" for every exercise: a fixed FITT template applied to every plan,
against the authoring schema that allows those blanks. Staging (4 plans, 24
exercises): 42 of 70 "missing" cells were schema-allowed blanks, each turned
into a separate task button on the review screen. The engine never fills a
blank with a default value here either: a blank stays blank (value null).

Reasons and sources are machine codes; the client localises them.

A PAIN LIMIT IS THE EXERCISE'S OWN (owner decision, 2026-10-01).
``stop_if_pain_exceeds`` is ``stated`` when the exercise carries a value and
the key is ABSENT otherwise: no plan-level value stands in for it and no
"missing" marker asks the doctor for one, so the screen shows a pain limit
only where the exercise has one.
"""

from __future__ import annotations

from typing import Any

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

# THE UNIT EACH DOSE FIELD IS STATED IN, as the plan entity declares it
# (domain/entities.Exercise: `hold_seconds` "in seconds", `duration_minutes`,
# `rest_seconds`, `days_per_week` 1-7, `stop_if_pain_exceeds` "0-10 NRS"; sets
# and reps are counts; the text fields carry their own words). Measurement
# bookkeeping of the schema, not a clinical value: the review screen labels a
# column with it instead of guessing from the key (design prompt section 2,
# "Field semantics"). tests/features/plan_generation/domain/
# test_every_dose_field_states_its_unit.py ties it to DOSE_FIELDS and the entity.
DOSE_FIELD_UNITS: dict[str, str] = {
    "sets": "count",
    "reps": "count",
    "hold_seconds": "second",
    "duration_minutes": "minute",
    "rest_seconds": "second",
    "days_per_week": "days_per_week",
    "stop_if_pain_exceeds": "nrs_0_10",
    "intensity": "text",
    "progression": "text",
    "regression": "text",
}

# A MEDIA STATE IS NOT A PRESCRIPTION TYPE (ledger A06-3). `not_required`
# comes from the registry's video_status — "this movement needs no
# demonstration" — and a walk, a breathing or a pacing task needs none while
# still having an intensity and a progression. Reading it as "education item"
# marked those blanks not_applicable and hid them from the missing-dose count.
# The plan carries no item-type field, so a blank text dose field is missing
# for every item and the doctor decides.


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


def _not_stated_ok(reason: str) -> dict[str, Any]:
    return {"state": "not_stated_ok", "reason": reason}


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
    out: dict[str, dict[str, Any]] = {}

    # sets
    if _has(exercise.get("sets")):
        out["sets"] = _stated()
    elif time_based:
        out["sets"] = _na("time_based")
    else:
        # The schema never requires sets (a single set is how a stated
        # repetition or hold reads; with no amount at all, the gap is named
        # once, under reps and duration, never a third time here).
        out["sets"] = _not_stated_ok("schema_optional")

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
        out["rest_seconds"] = _not_stated_ok("schema_optional")
    else:
        out["rest_seconds"] = _na("single_set")

    # days a week: the stated integer or not stated. The localized `frequency`
    # label is never read for it and no scheduler default stands in (SPEC-X8);
    # delivery refuses an unstated cadence, so the doctor states it here.
    out["days_per_week"] = _stated() if _has(exercise.get("days_per_week")) else _missing()

    # pain limit: the exercise's own, or no entry at all
    if _has(exercise.get("stop_if_pain_exceeds")):
        out["stop_if_pain_exceeds"] = _stated()

    # intensity, progression, regression: text the schema lets the author
    # leave blank (stated only from a cited source, null when not progressed or
    # nothing scales back): stated, or a blank the schema allows.
    for field in ("intensity", "progression", "regression"):
        out[field] = _stated() if _text(exercise.get(field)) else _not_stated_ok("schema_optional")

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
