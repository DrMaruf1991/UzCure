"""The patient's authoritative rehabilitation plan, as persisted, for Patient 360 (directive §6).

Goals → phases → exercises with dose, frequency, safety limits, the registry's reviewed
instruction in the reader's language and the exercise's media state. Read from the approved,
current, executable plan rows (``app.services.current_plan``) — never from a draft — so a
generated draft can never appear here as the treatment plan. The instruction is the registry's
reviewed four-language text when the exercise is a registry exercise (owner specification: reuse
approved localized registry instructions, never translate them again); otherwise the plan's own
stored description, marked as such.
"""
from __future__ import annotations

from typing import Any

from sqlalchemy.orm import Session

from app.models.exercise_library import ExerciseLibrary
from app.models.plan_exercise import PlanExercise
from app.models.rehab_phase import RehabPhase
from app.services.current_plan import current_executable_plan

# The reader's language → the key the reviewed registry text is stored under.
_REGISTRY_KEYS = {"en": ("en",), "ru": ("ru",), "uz": ("uz", "uz-Latn"), "uz-cyrl": ("uz-Cyrl",), "uz-Cyrl": ("uz-Cyrl",)}


def _registry_text(texts: Any, lang: str) -> str | None:
    """A registry name in the reader's language (display_name keys: en, ru, uz/uz-Latn, uz-Cyrl)."""
    if not isinstance(texts, dict):
        return None
    for key in _REGISTRY_KEYS.get(lang, (lang,)):
        value = texts.get(key)
        if isinstance(value, str) and value.strip():
            return value
    return None


def _registry_instruction(texts: Any, lang: str) -> str | None:
    """The reviewed instruction through the one accessor, which never passes English off as a
    translation (exercise_locale.stored_instruction; Fable P360 F8)."""
    from app.core.exercise_locale import stored_instruction

    return stored_instruction(texts if isinstance(texts, dict) else None, "uz-Cyrl" if lang.lower() == "uz-cyrl" else lang)


def _media_state(db: Session, exercise: PlanExercise, library: ExerciseLibrary | None, clinic_id: int) -> str:
    if exercise.video_url:
        return "doctor_added" if exercise.video_source == "doctor_added" else "available"
    if library is None:
        return "missing"
    from app.models.exercise_library import VIDEO_STATUS_NOT_REQUIRED, VIDEO_STATUS_VERIFIED

    if library.video_status == VIDEO_STATUS_NOT_REQUIRED:
        return "not_required"
    if library.video_status != VIDEO_STATUS_VERIFIED:
        return "missing"
    if library.video_url:
        return "library_unbound"
    # The managed object a clinic may use is resolved by the one scope rule, never read off the row.
    from app.features.plan_generation.infrastructure.source_permission_repo import registered_object_id

    try:
        return "library_unbound" if registered_object_id(db, library.exercise_id, clinic_id) else "missing"
    except Exception:  # an unresolvable scope is no video, never another clinic's
        return "missing"


def build_plan_view(db: Session, patient_id: int, clinic_id: int, *, lang: str = "en") -> dict:
    plan = current_executable_plan(db, patient_id=patient_id, clinic_id=clinic_id)
    if plan is None:
        return {"plan": None}
    phases = db.query(RehabPhase).filter(RehabPhase.plan_id == plan.id).order_by(RehabPhase.phase_number).all()
    exercises = (
        db.query(PlanExercise)
        .filter(PlanExercise.plan_id == plan.id)
        .order_by(PlanExercise.phase_number, PlanExercise.sort_order, PlanExercise.id)
        .all()
    )
    ids = {e.exercise_id for e in exercises if e.exercise_id}
    library = {row.exercise_id: row for row in db.query(ExerciseLibrary).filter(ExerciseLibrary.exercise_id.in_(list(ids))).all()} if ids else {}

    by_phase: dict[int, list[dict]] = {}
    for e in exercises:
        row = library.get(e.exercise_id)
        registry_instruction = _registry_instruction(row.instructions, lang) if row is not None else None
        registry_name = _registry_text(row.display_name, lang) if row is not None else None
        by_phase.setdefault(int(e.phase_number or 1), []).append({
            "plan_exercise_id": e.id,
            "exercise_id": e.exercise_id,
            "name": registry_name or e.exercise_name,
            "name_source": "registry" if registry_name else "plan",
            "instruction": registry_instruction or e.exercise_description,
            "instruction_source": "registry" if registry_instruction else ("plan" if e.exercise_description else "none"),
            "sets": e.sets, "reps": e.reps, "hold_seconds": e.hold_seconds, "duration_minutes": e.duration_minutes,
            "frequency": e.frequency, "days_per_week": e.days_per_week,
            "precautions": e.precautions, "contraindications": e.contraindications,
            "stop_if_pain_exceeds": e.stop_if_pain_exceeds,
            "video_url": e.video_url, "video_source": e.video_source, "thumbnail_url": e.thumbnail_url,
            "media_state": _media_state(db, e, row, clinic_id),
        })
    phase_rows = [
        {
            "phase_number": p.phase_number, "name": p.phase_name, "clinical_goals": p.clinical_goals,
            "expected_duration_days": p.expected_duration_days, "is_current": bool(p.is_current),
            "started_at": p.started_at.isoformat() if p.started_at else None,
            "completed_at": p.completed_at.isoformat() if p.completed_at else None,
            "max_pain_threshold": p.max_pain_threshold,
            "exercises": by_phase.pop(int(p.phase_number), []),
        }
        for p in phases
    ]
    # exercises whose phase has no phase row are still shown, never dropped
    for number, items in sorted(by_phase.items()):
        phase_rows.append({"phase_number": number, "name": None, "clinical_goals": None, "expected_duration_days": None,
                           "is_current": False, "started_at": None, "completed_at": None, "max_pain_threshold": None, "exercises": items})
    return {
        "plan": {
            "plan_id": plan.id, "version_number": plan.version_number, "status": getattr(plan.status, "value", plan.status),
            "diagnosis": plan.diagnosis, "diagnosis_stage": plan.diagnosis_stage,
            "approved_at": plan.approved_at.isoformat() if plan.approved_at else None,
            "current_phase_number": plan.current_phase_number, "total_phases": plan.total_phases,
            "duration_weeks": plan.duration_weeks,
            "short_term_goals": plan.short_term_goals, "long_term_goals": plan.long_term_goals,
            "phases": sorted(phase_rows, key=lambda r: r["phase_number"]),
        }
    }
