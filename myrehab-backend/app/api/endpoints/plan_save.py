"""
Legacy RehabPlan readers and clinician field editors.

POST /save is retired (S4, 410): plans are generated and approved through
/api/plans/jobs, the one plan-approval authority.
"""

import json
import logging

from datetime import datetime, timezone
from typing import Optional
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field, field_validator
from sqlalchemy.orm import Session

from app.db.database import get_db
from app.api.deps import require_verified_doctor, get_current_clinic_id
from app.models.user import User
from app.models.patient import Patient
from app.models.rehab_plan import RehabPlan
from app.models.plan_exercise import PlanExercise
from app.models.doctor_patient import DoctorPatient, active_assignment_filter
from app.core.plan_normalizer import normalize_ai_plan_response, extract_phases_from_plan
from app.core.messages import get_message, MessageKey

logger = logging.getLogger(__name__)
from app.schemas.responses import FullPlanResponse, ClinicalSummaryResponse

router = APIRouter()


# ONE PLAN-APPROVAL AUTHORITY (S4). POST /api/plans/save created a RehabPlan
# draft from a client-supplied plan body, outside every v2 gate: no three-call
# generation, no verification, no findings, no approval readiness. It derived
# `fall_risk` / `bleeding_risk` by keyword ("fall" / "bleed" / "anticoagul" in
# the posted text) - hardcoded clinical inference the product principle forbids
# - and those flags reached the next generation's ASSESS through the patient
# snapshot. No web caller exists (apps/web calls /plans/jobs) and the mobile
# service never mounted it (app/bootstrap/mobile_routes.py). Plans are
# generated, reviewed and approved through /api/plans/jobs; this answers 410.
@router.post("/save", status_code=410)
def save_generated_plan(
    current_user: User = Depends(require_verified_doctor()),
):
    raise HTTPException(
        status_code=410,
        detail={
            "code": "LEGACY_PLAN_SAVE_RETIRED",
            "message": "Plans are generated and approved through /api/plans/jobs.",
        },
    )


@router.get("/{plan_id}/full", response_model=FullPlanResponse)
def get_full_plan(
    plan_id: int,
    current_user: User = Depends(require_verified_doctor()),
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
) -> dict:
    """Get full plan details - SECURED with ownership check."""
    plan = (
        db.query(RehabPlan)
        .filter(RehabPlan.id == plan_id, RehabPlan.clinic_id == clinic_id)
        .first()
    )
    if not plan:
        raise HTTPException(status_code=404, detail=get_message(MessageKey.PLAN_NOT_FOUND))

    # SECURITY FIX: Verify doctor has access to this plan (no admin exemption:
    # require_verified_doctor admits doctors only, and a plan is clinical content)
    # Check if doctor owns the plan OR is assigned to the patient
    is_owner = plan.doctor_id == current_user.id
    is_assigned = (
        db.query(DoctorPatient)
        .filter(
            active_assignment_filter(
                doctor_id=current_user.id, patient_id=plan.patient_id, clinic_id=clinic_id
            ),
        )
        .first()
        is not None
    )

    if not is_owner and not is_assigned:
        raise HTTPException(status_code=403, detail=get_message(MessageKey.NOT_AUTHORIZED_PLAN))

    exercises = (
        db.query(PlanExercise)
        .filter(PlanExercise.plan_id == plan_id, PlanExercise.is_active == True)
        .all()
    )
    # Identity index over the LIVE prescription rows, so the phase projection
    # below can report the dose the doctor actually last set rather than the one
    # frozen into the generation artifact. Keyed by registry id where there is
    # one, and by case-folded name otherwise -- an invented exercise has no
    # registry id, and its name is the only identity it has.
    _live_by_identity: dict[str, PlanExercise] = {}
    for _row in exercises:
        _rid = str(getattr(_row, "exercise_id", "") or "").strip()
        if _rid:
            _live_by_identity.setdefault(_rid, _row)
        _rname = str(getattr(_row, "exercise_name", "") or "").strip().casefold()
        if _rname:
            _live_by_identity.setdefault(_rname, _row)

    # Normalize ai_raw_response so frontend gets phases at top level, without the
    # operator data its `__meta` stores (model, provider, tokens, cost; I2).
    from app.features.plan_generation.api.routes import operator_free_result

    normalized_plan = operator_free_result(normalize_ai_plan_response(plan.ai_raw_response or {}))

    # Frontend (`DoctorPlanDetailsResponse`) expects a flat shape with goals,
    # clinical_context, red_flags, safety_warnings, totals. Surface them from
    # the `rehab_plans` columns + AI output.
    def _as_list(v):
        if v is None:
            return []
        if isinstance(v, list):
            return v
        if isinstance(v, str):
            return [v]
        return list(v) if hasattr(v, "__iter__") else [v]

    raw_ai: dict = plan.ai_raw_response if isinstance(plan.ai_raw_response, dict) else {}

    # Goals: DB columns first, then per-phase `goal` fallback.
    short_term_goals = _as_list(getattr(plan, "short_term_goals", None))
    long_term_goals = _as_list(getattr(plan, "long_term_goals", None))
    if not short_term_goals and not long_term_goals:
        # The doctor's own goals first (review screen `goals`), else the phases.
        from app.features.plan_generation.domain.plan_goals import projected_goals

        short_term_goals, long_term_goals = projected_goals(raw_ai)

    # Red flags: DB column first, then `safety_alerts[*].alert` fallback.
    red_flag_list = _as_list(getattr(plan, "red_flags", None))
    if not red_flag_list:
        alerts = raw_ai.get("safety_alerts") or []
        if isinstance(alerts, list):
            red_flag_list = [
                a.get("alert") for a in alerts if isinstance(a, dict) and a.get("alert")
            ]

    # Current meds: `clinical_context.current_medications`, else
    # `medication_schedule[*].medication`.
    raw_ctx = (
        raw_ai.get("clinical_context") if isinstance(raw_ai.get("clinical_context"), dict) else {}
    )
    current_meds = _as_list(raw_ctx.get("current_medications"))
    if not current_meds:
        meds_sched = raw_ai.get("medication_schedule") or []
        if isinstance(meds_sched, list):
            current_meds = [
                m.get("medication")
                for m in meds_sched
                if isinstance(m, dict) and m.get("medication")
            ]

    # Comorbidities live at the plan-JSON root (set by the clinical-context
    # editor) or under clinical_context; surface as plain strings.
    comorbidities = _as_list(raw_ai.get("comorbidities") or raw_ctx.get("comorbidities"))
    comorbidities = [
        c if isinstance(c, str) else (c.get("name") if isinstance(c, dict) else str(c))
        for c in comorbidities
    ]

    safety_verdict = getattr(plan, "safety_verdict", None)
    safety_warnings = raw_ai.get("safety_warnings")
    if not isinstance(safety_warnings, list):
        # Fall back to safety_alerts shape so frontend gets warnings list.
        safety_warnings = []
        for a in raw_ai.get("safety_alerts") or []:
            if isinstance(a, dict):
                safety_warnings.append(
                    {
                        "severity": a.get("severity") or "high",
                        "message": a.get("alert") or a.get("detail") or "",
                    }
                )

    # Surface phases at top of plan with frontend-expected field names.
    raw_phases = (
        (normalized_plan or raw_ai).get("phases")
        if isinstance((normalized_plan or raw_ai), dict)
        else []
    )
    if not isinstance(raw_phases, list):
        raw_phases = []
    flat_phases = []
    for idx, ph in enumerate(raw_phases):
        if not isinstance(ph, dict):
            continue
        ph_exercises = []
        for ex_idx, ex in enumerate(ph.get("exercises") or []):
            if not isinstance(ex, dict):
                continue
            # THE LIVE ROW OWNS THE DOSE.
            #
            # `ai_raw_response` is the generation artifact: it is frozen at
            # authoring time and never rewritten. `plan_exercises` is the
            # prescription the doctor edits and the patient's daily tasks are
            # built from. This projection read the FROZEN blob while the flat
            # `exercises` list a few lines above reads the LIVE rows -- so after
            # any post-delivery edit this endpoint returned the old dose and the
            # new dose in the SAME response, and the patient was already on the
            # new one while the doctor's own review screen still showed the old.
            #
            # The blob still supplies what the row does not carry (evidence
            # citation, contraindications); the row supplies everything it owns.
            live = _live_by_identity.get(
                str(ex.get("exercise_id") or "").strip()
            ) or _live_by_identity.get(str(ex.get("name") or "").strip().casefold())
            ph_exercises.append(
                {
                    "exercise_id": ex.get("exercise_id") or ex.get("id") or f"{idx}-{ex_idx}",
                    "name": (getattr(live, "exercise_name", None) if live else None)
                    or ex.get("name")
                    or "",
                    "sets": (getattr(live, "sets", None) if live else None) or ex.get("sets"),
                    "reps": (getattr(live, "reps", None) if live else None) or ex.get("reps"),
                    "hold_time": (getattr(live, "hold_seconds", None) if live else None)
                    or ex.get("hold_time")
                    or ex.get("duration_minutes"),
                    "frequency_per_day": (getattr(live, "frequency", None) if live else None)
                    or ex.get("frequency_per_day")
                    or ex.get("frequency"),
                    "notes": ex.get("notes"),
                    # F2/F4: carry the registry guideline citation + safety context so the
                    # doctor's saved-plan view (patient360 → getPlanFull) renders the
                    # References & Sources control, not only the generation-time composer.
                    "evidence_source": ex.get("evidence_source"),
                    "evidence_level": ex.get("evidence_level"),
                    "contraindications": ex.get("contraindications"),
                    "precautions": ex.get("precautions"),
                }
            )
        flat_phases.append(
            {
                "phase_number": ph.get("phase_number") or idx + 1,
                "name": ph.get("phase_name") or ph.get("name") or f"Phase {idx + 1}",
                "duration_weeks": ph.get("duration_weeks") or ph.get("duration"),
                "goal": ph.get("goal"),
                "clinical_goals": ph.get("clinical_goals"),
                "focus": ph.get("focus"),
                "exercises": ph_exercises,
            }
        )

    return {
        "plan": {
            "plan_id": plan.id,
            "patient_id": plan.patient_id,
            "status": plan.status,
            "diagnosis": plan.diagnosis,
            "clinical_interpretation": plan.clinical_interpretation,
            "ai_generated_plan": normalized_plan,
            "phases": flat_phases,
            "exercises": [
                {"id": e.id, "name": e.exercise_name, "sets": e.sets, "reps": e.reps}
                for e in exercises
            ],
            "goals": {
                "short_term": short_term_goals,
                "long_term": long_term_goals,
            },
            "clinical_context": {
                "current_medications": current_meds,
                "comorbidities": comorbidities,
            },
            "red_flags": {
                "red_flags": red_flag_list,
            },
            "safety_warnings": safety_warnings,
            "safety_verdict": safety_verdict,
            "requires_doctor_approval": not bool(getattr(plan, "is_approved", False)),
            "total_phases": getattr(plan, "total_phases", None) or 1,
            "total_exercises": len(exercises),
            "duration_weeks": getattr(plan, "duration_weeks", None),
            "created_at": plan.created_at.isoformat()
            if getattr(plan, "created_at", None)
            else None,
            "updated_at": plan.updated_at.isoformat()
            if getattr(plan, "updated_at", None)
            else None,
        }
    }


@router.get("/{plan_id}/clinical-summary", response_model=ClinicalSummaryResponse)
def get_clinical_summary(
    plan_id: int,
    current_user: User = Depends(require_verified_doctor()),
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """Generate structured clinical summary for handoff/referral/export."""
    plan = (
        db.query(RehabPlan)
        .filter(RehabPlan.id == plan_id, RehabPlan.clinic_id == clinic_id)
        .first()
    )
    if not plan:
        raise HTTPException(status_code=404, detail=get_message(MessageKey.PLAN_NOT_FOUND))
    is_owner = plan.doctor_id == current_user.id
    is_assigned = (
        db.query(DoctorPatient)
        .filter(
            active_assignment_filter(
                doctor_id=current_user.id, patient_id=plan.patient_id, clinic_id=clinic_id
            ),
        )
        .first()
        is not None
    )
    if not is_owner and not is_assigned:
        raise HTTPException(status_code=403, detail=get_message(MessageKey.NOT_AUTHORIZED_PLAN))

    patient = (
        db.query(Patient)
        .filter(Patient.id == plan.patient_id, Patient.clinic_id == clinic_id)
        .first()
    )
    exercises = (
        db.query(PlanExercise)
        .filter(PlanExercise.plan_id == plan_id, PlanExercise.is_active == True)
        .all()
    )

    rehab = normalize_ai_plan_response(plan.ai_raw_response or {})
    phases = extract_phases_from_plan(rehab) or extract_phases_from_plan(plan.ai_raw_response or {})
    total_weeks = sum(p.get("duration_weeks", 4) for p in phases) if phases else 0

    patient_name = "Unknown"
    if patient:
        patient_name = getattr(patient, "name", None) or "Unknown"

    return {
        "plan_id": plan.id,
        "summary": {
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "generated_by": current_user.full_name or str(current_user.id),
            "patient": {
                "name": patient_name,
                "id": patient.id if patient else None,
                "date_of_birth": str(patient.date_of_birth)
                if patient and patient.date_of_birth
                else None,
            },
            "plan_overview": {
                "diagnosis": plan.diagnosis,
                "status": plan.status,
                "created_at": plan.created_at.isoformat() if plan.created_at else None,
                "total_phases": len(phases),
                "total_weeks": total_weeks,
                "total_exercises": len(exercises),
                "clinical_interpretation": plan.clinical_interpretation or "",
            },
            "patient_summary": rehab.get("patient_summary", ""),
            "comorbidities": rehab.get("comorbidities", []),
            "medications": rehab.get("medications", []),
            "rehab_implications": rehab.get("rehab_implications", []),
            "phases": [
                {
                    "phase_number": p.get("phase_number", idx + 1),
                    "title": p.get("title", f"Phase {idx + 1}"),
                    "duration_weeks": p.get("duration_weeks", 4),
                    "focus": p.get("focus", ""),
                    "clinical_goals": p.get("clinical_goals", []),
                    "exercises_count": len(p.get("exercises", [])),
                }
                for idx, p in enumerate(phases)
            ],
            "exercises": [
                {
                    "name": e.exercise_name,
                    "sets": e.sets,
                    "reps": e.reps,
                }
                for e in exercises
            ],
            "red_flags": rehab.get("red_flags", []),
            "guideline_references": rehab.get("guideline_references", []),
            "outcome_measurement_scales": rehab.get("outcome_measurement_scales", []),
            "follow_up_schedule": rehab.get("follow_up_schedule", ""),
            "equipment_needed": rehab.get("equipment_needed", []),
        },
    }


# ─── Plan Metadata PATCH ──────────────────────────────────────────────────────


class PlanRedFlagsPatch(BaseModel):
    red_flags: list[str]


class PlanGoalsPatch(BaseModel):
    short_term_goals: Optional[list[str]] = None
    long_term_goals: Optional[list[str]] = None


class PlanPhasePatch(BaseModel):
    phase_number: int
    phase_name: Optional[str] = None
    clinical_goals: Optional[list[str]] = None
    entry_criteria: Optional[str] = None
    expected_duration_days: Optional[int] = None


class PlanClinicalNotesPatch(BaseModel):
    clinical_notes: Optional[str] = None
    clinical_interpretation: Optional[str] = None


class PlanClinicalContextPatch(BaseModel):
    # Bounded free-text — defense-in-depth against oversized/abusive payloads on
    # clinical fields that feed drug-safety analysis and the evidence ledger.
    comorbidities: Optional[list[str]] = Field(default=None, max_length=50)
    medications: Optional[list[str]] = Field(default=None, max_length=50)

    @field_validator("comorbidities", "medications")
    @classmethod
    def _bound_entries(cls, v: Optional[list[str]]) -> Optional[list[str]]:
        if v is None:
            return v
        cleaned: list[str] = []
        for item in v:
            text_val = (item or "").strip()
            if not text_val:
                continue
            if len(text_val) > 200:
                text_val = text_val[:200]
            cleaned.append(text_val)
        return cleaned


# ONE WRITE AUTHORITY FOR A PLAN'S CONTENT (edit audit D5, 2026-10-07). These
# routes rewrote an approved or delivered generated plan in place - no lock, no
# version, no re-approval - and delivery then signed the patched content. A plan
# is written here only while it is a mutable manual draft, under the row lock
# that serialises against approval (plan_exercises._writable_manual_plan); a
# generated or approved plan changes only through the versioned review edit.
def _writable_plan(plan_id: int, current_user: User, clinic_id: int, db: Session) -> RehabPlan:
    from app.api.endpoints.plan_exercises import _writable_manual_plan

    return _writable_manual_plan(db, current_user, plan_id, clinic_id)


@router.patch("/{plan_id}/red-flags")
def patch_plan_red_flags(
    plan_id: int,
    body: PlanRedFlagsPatch,
    current_user: User = Depends(require_verified_doctor()),
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """Update red flags list for a manual draft plan."""
    plan = _writable_plan(plan_id, current_user, clinic_id, db)
    plan.red_flags = body.red_flags
    db.commit()
    return {"success": True, "plan_id": plan_id, "red_flags": body.red_flags}


@router.patch("/{plan_id}/clinical-context")
def patch_plan_clinical_context(
    plan_id: int,
    body: PlanClinicalContextPatch,
    current_user: User = Depends(require_verified_doctor()),
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """A generated plan's clinical context changes only through the versioned review edit.

    This route edited the plan's AI JSON in place; a plan that has one is never
    writable here, and a manual draft has none to edit (writing one would turn
    it into a forged generated plan)."""
    _writable_plan(plan_id, current_user, clinic_id, db)
    raise HTTPException(status_code=409, detail=get_message(MessageKey.PLAN_VERSION_REVIEW_REQUIRED))


@router.patch("/{plan_id}/goals")
def patch_plan_goals(
    plan_id: int,
    body: PlanGoalsPatch,
    current_user: User = Depends(require_verified_doctor()),
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """Update short/long-term goals for a manual draft plan."""
    plan = _writable_plan(plan_id, current_user, clinic_id, db)
    if body.short_term_goals is not None:
        plan.short_term_goals = json.dumps(body.short_term_goals)
    if body.long_term_goals is not None:
        plan.long_term_goals = json.dumps(body.long_term_goals)
    db.commit()
    return {
        "success": True,
        "plan_id": plan_id,
        "short_term_goals": json.loads(plan.short_term_goals) if plan.short_term_goals else [],
        "long_term_goals": json.loads(plan.long_term_goals) if plan.long_term_goals else [],
    }


@router.patch("/{plan_id}/phase")
def patch_plan_phase(
    plan_id: int,
    body: PlanPhasePatch,
    current_user: User = Depends(require_verified_doctor()),
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """A generated plan's phases change only through the versioned review edit (see clinical-context)."""
    _writable_plan(plan_id, current_user, clinic_id, db)
    raise HTTPException(status_code=409, detail=get_message(MessageKey.PLAN_VERSION_REVIEW_REQUIRED))


@router.patch("/{plan_id}/clinical-notes")
def patch_plan_clinical_notes(
    plan_id: int,
    body: PlanClinicalNotesPatch,
    current_user: User = Depends(require_verified_doctor()),
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """Update doctor clinical notes / clinical interpretation on a manual draft plan."""
    plan = _writable_plan(plan_id, current_user, clinic_id, db)
    if body.clinical_notes is not None:
        plan.plan_text = body.clinical_notes
    if body.clinical_interpretation is not None:
        plan.clinical_interpretation = body.clinical_interpretation
    db.commit()
    return {"success": True, "plan_id": plan_id}
