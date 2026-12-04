"""What the patient receives from a plan: one mapping for approval and preview (2026-09-26).

`plan_writer` writes the approved plan's phases and exercises as rows
(`rehab_phases`, `plan_exercises`), and every patient surface (today's tasks,
the patient's plan, stop rules) reads those rows. The mapping from the plan's
JSON to those rows lived inline in the approval SQL. It is here now so the
doctor's "what the patient will receive" preview uses exactly the rows approval
would write, and the two cannot drift.

Pure: no database. Registry media lookup stays in `plan_writer` and is passed in.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from typing import Any

from app.services.exercise_schedule import clamp_days_per_week


def phase_days(phase: dict[str, Any]) -> int | None:
    from app.features.plan_generation.infrastructure.plan_writer import _phase_days

    return _phase_days(phase)


def patient_phase_row(phase: dict[str, Any], *, phase_number: int) -> dict[str, Any]:
    """The `rehab_phases` row a phase becomes."""
    return {
        "phase_number": phase_number,
        "phase_name": (phase.get("phase_name") or ""),
        "is_current": phase_number == 1,
        "expected_duration_days": phase_days(phase),
        "goal": (phase.get("goal") or ""),
        # Preserve the exact clinician-reviewed generation gates.
        # Phase progression reads `exit_criteria`; dropping these
        # values at approval turned objective model output into an
        # ungated manual phase advance after delivery.
        "entry_criteria": (phase.get("entry_criteria") or "") or None,
        "exit_criteria": (phase.get("progression_criteria") or "") or None,
        # `phase_progression` READS this column to decide whether
        # a patient should be stepped back, and nothing in the
        # system had ever written it: no slot in the LLM schema,
        # no field on the entity, no column in this INSERT. So it
        # was NULL for every phase of every plan ever delivered,
        # `_parse_criteria(None)` returned empty, and the
        # regression decision could not fire for any patient. A
        # plan could say how to advance and had no way to say
        # when to stop.
        "regression_criteria": (phase.get("regression_criteria") or "") or None,
    }


def patient_exercise_row(
    exercise: dict[str, Any],
    *,
    phase_number: int,
    ex_index: int,
    exercise_id: str,
    video_url: str | None,
    thumbnail_url: str | None,
    video_source: str | None,
    bound_restrictions: Sequence[str] = (),
) -> dict[str, Any]:
    """The `plan_exercises` row an exercise becomes (the patient's exercise card).

    `bound_restrictions` are the plan's safety alerts that bind every exercise
    (application/case_restrictions.binding_alert_texts): each is appended to
    the card's precautions, the column the patient's stop rules are built from.
    """
    from .case_restrictions import with_bound_restrictions
    return {
        "phase_number": phase_number,
        "exercise_name": (exercise.get("name") or ""),
        # "doctor_added" | "registry" | None — see plan_writer.
        "video_source": video_source,
        "exercise_id": exercise_id,
        "sets": exercise.get("sets"),
        "reps": exercise.get("reps"),
        "duration_minutes": exercise.get("duration_minutes"),
        # Structured isometric hold (P1). The patient task view
        # renders it (today_tasks); the full structured slot set
        # survives in rehab_plans.ai_raw_response.
        "hold_seconds": exercise.get("hold_seconds"),
        # Eight readers, zero writers on this path until now.
        # The delivery copier already carries it onto
        # daily_tasks; it was copying NULL because nothing
        # ever put a value in the source column.
        "stop_if_pain_exceeds": exercise.get("stop_if_pain_exceeds"),
        "frequency": (exercise.get("frequency") or ""),
        # Structured, language-independent scheduling truth
        # (1-7), exactly as the author or the doctor stated it.
        # NULL when not stated: the localized `frequency` label
        # is never read for a cadence and nothing fills a default
        # (SPEC-X8); delivery refuses an unstated cadence.
        "days_per_week": clamp_days_per_week(exercise.get("days_per_week")),
        # THE PATIENT'S STOP RULES COME OUT OF THIS COLUMN.
        #
        # It was bound to `:notes`. `today_tasks` builds the
        # patient's stop rules with
        # `generate_stop_rules_simple(exercise.precautions)`,
        # so the model's general remarks were being presented
        # to the patient as safety instructions -- while
        # `Exercise.precautions`, the real safety field, was
        # never persisted at all. There is no `notes` column;
        # the precautions column had simply been borrowed as
        # one.
        #
        # `notes` is not lost: the doctor's plan view renders
        # it from `ai_raw_response`, which keeps the full
        # authored object.
        "precautions": with_bound_restrictions(exercise.get("precautions") or "", bound_restrictions) or None,
        # WHAT THIS FIELD IS (OM-71). The plan exercise's own
        # `contraindications`: prose the author writes in the plan's
        # language, verified as one Call 3 leaf with the exercise and
        # withheld when the exercise stays a doctor's draft
        # (pipeline/registry_binding.EXERCISE_DRAFT_WITHHELD_FIELDS). It is
        # NOT copied from the registry row: the registry's list is English-
        # only and is read by the author as source context. A comment here
        # used to claim the registry filled it, through a function that no
        # longer exists.
        "contraindications": (exercise.get("contraindications") or "") or None,
        # HOW TO PERFORM IT, ON THE ROW THE PATIENT READS.
        #
        # `today_tasks` builds the patient's exercise card
        # from the plan_exercises row and reads this column
        # for the movement instruction
        # (today_tasks.py: `simple_instruction =
        # exercise.exercise_description or ""`), and
        # `plan_validator._validate_exercises` warns
        # NO_EXERCISE_GUIDANCE when an exercise has neither a
        # video nor this description. Nothing on the generated
        # path had ever written it, so every AI-authored
        # exercise reached the patient with an empty
        # instruction and tripped that warning -- while the
        # manual composer HAS always written it
        # (plan_save.py, from the same `instructions` key).
        # Preserve the full reviewed instruction on the
        # patient-facing TEXT column.
        "exercise_description": (exercise.get("instructions") or "") or None,
        "evidence_source": (exercise.get("evidence_source") or "") or None,
        "evidence_level": (exercise.get("evidence_level") or "") or None,
        "video_url": video_url,
        "thumbnail_url": thumbnail_url,
        # Per-phase ordinal so task_scheduler's sort_order phase
        # bands select the right phase's exercises (mirrors the
        # manual builder plan_save.py). Without it every exercise
        # defaulted to NULL/0 and the bands collapsed to "all".
        "sort_order": (phase_number * 100) + ex_index,
    }


MediaFor = Callable[[str, str, dict[str, Any]], tuple[str | None, str | None, str | None]]
ExerciseIdFor = Callable[[int, int, dict[str, Any]], str]


def patient_preview(
    result: dict[str, Any],
    *,
    media_for: MediaFor,
    exercise_id_for: ExerciseIdFor,
    active_medications: set[str],
) -> dict[str, Any]:
    """What the patient receives if this plan is approved and delivered now.

    The current phase is the first (approval marks phase 1 current and the
    patient sees only the current phase's exercises); its exercise cards are the
    rows approval would write. Goals and nutrition are what the patient's plan
    view serves from the approved plan. Medicines are not on
    the patient's plan: approval proposes them to the patient's record as
    pending, inactive rows (no reminders) that the doctor reconciles, and a drug
    already active there is not proposed again.
    """
    from app.features.plan_generation.domain.plan_goals import projected_goals

    from .case_restrictions import binding_alert_texts

    bound = binding_alert_texts(result)
    phases = [phase for phase in (result.get("phases") or []) if isinstance(phase, dict)]
    current_index = 0
    phase = phases[current_index] if phases else {}
    phase_number = int(phase.get("phase_number") or 1) if phase else 1
    exercises = []
    for ex_index, exercise in enumerate(phase.get("exercises") or []):
        if not isinstance(exercise, dict):
            continue
        exercise_id = exercise_id_for(phase_number, ex_index, exercise)
        video_url, thumbnail_url, video_source = media_for(
            f"phases.{current_index}.exercises.{ex_index}", exercise_id, exercise
        )
        exercises.append(
            patient_exercise_row(
                exercise,
                phase_number=phase_number,
                ex_index=ex_index,
                exercise_id=exercise_id,
                video_url=video_url,
                thumbnail_url=thumbnail_url,
                video_source=video_source,
                bound_restrictions=bound,
            )
        )
    short_goals, long_goals = projected_goals(result)
    medications = [
        {
            "medication": str(med.get("medication") or "").strip(),
            "dose": str(med.get("dose") or ""),
            "state": "already_in_record"
            if str(med.get("medication") or "").strip().casefold() in active_medications
            else "pending_reconciliation",
        }
        for med in (result.get("medication_schedule") or [])
        if isinstance(med, dict) and str(med.get("medication") or "").strip()
    ]
    return {
        "phase": patient_phase_row(phase, phase_number=phase_number) if phase else None,
        "later_phases": max(0, len(phases) - 1),
        "exercises": exercises,
        "short_term_goals": short_goals,
        "long_term_goals": long_goals,
        "diet": result.get("diet_plan") or {},
        "medications": medications,
        "medications_shown_to_patient": False,
    }
