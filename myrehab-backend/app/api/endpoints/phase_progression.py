# app/api/endpoints/phase_progression.py
"""
Phase Progression API
=====================
Endpoints to evaluate patient readiness for phase advancement.
Uses universal_progression.py - works with ANY condition.
"""

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session
from typing import Dict, Any, List, Optional
from pydantic import BaseModel, Field

from app.db.database import get_db
from app.api.deps import require_verified_doctor, get_current_clinic_id
from app.models.user import User
from app.models.rehab_plan import RehabPlan
from app.models.rehab_phase import RehabPhase
from app.models.doctor_patient import DoctorPatient, active_assignment_filter
from app.models.plan_visibility import PlanVisibilityRule
from app.services.universal_progression import evaluate_phase_readiness, get_missing_measurements
from app.core.messages import get_message, MessageKey

from app.schemas.responses import PhaseActionResponse

router = APIRouter()


def _require_approved_plan(plan: RehabPlan) -> None:
    if not plan.is_approved or plan.status != "active":
        raise HTTPException(
            status_code=409,
            detail="An approved active plan is required for phase progression.",
        )


class RegressPhaseBody(BaseModel):
    """Regress reason in the body keeps clinical free text out of URL logs."""

    reason: Optional[str] = None


class PatientMetricsInput(BaseModel):
    """Current patient measurements for progression evaluation"""

    pain_score: Optional[float] = Field(None, ge=0, le=10)  # NRS 0-10
    sitting_balance_seconds: Optional[float] = None
    standing_balance_seconds: Optional[float] = None
    walking_distance_meters: Optional[float] = None
    rom_degrees: Optional[float] = None
    berg_balance_scale: Optional[float] = Field(None, ge=0, le=56)  # Berg 0-56
    timed_up_and_go: Optional[float] = None
    transfer_level: Optional[float] = (
        None  # 1=dependent, 2=max assist, 3=mod assist, 4=min assist, 5=supervision, 6=independent
    )
    barthel_index: Optional[float] = Field(None, ge=0, le=100)  # Mahoney 1965
    modified_ashworth_scale: Optional[float] = Field(None, ge=0, le=4)  # Bohannon 1987
    rpe_score: Optional[float] = Field(None, ge=6, le=20)  # Borg RPE 6-20
    blood_pressure_systolic: Optional[float] = Field(None, ge=40, le=300)  # AHA 2017
    blood_glucose: Optional[float] = Field(None, ge=10, le=700)  # mg/dL ADA 2024
    spo2: Optional[float] = Field(None, ge=0, le=100)  # SpO2 %
    heart_rate: Optional[float] = Field(None, ge=20, le=300)  # bpm
    # Add more as needed - system is flexible
    additional_metrics: Optional[Dict[str, float]] = None


class ProgressionEvaluationResponse(BaseModel):
    """Response from progression evaluation"""

    current_phase: int
    phase_name: str
    recommended_action: str  # advance, regress, hold, escalate
    ready_to_advance: bool
    needs_regression: bool
    confidence: float
    met_count: int
    total_count: int
    summary: str
    warnings: List[str]
    criteria_details: List[Dict[str, Any]]
    missing_measurements: List[str]
    next_phase_name: Optional[str] = None


@router.post("/plans/{plan_id}/evaluate-progression", response_model=ProgressionEvaluationResponse)
def evaluate_progression(
    plan_id: int,
    metrics: PatientMetricsInput,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_verified_doctor()),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """
    Evaluate if patient is ready to advance to next phase.

    Free-text criteria are surfaced for clinician review but never interpreted as
    executable clinical rules. Automated recommendations remain fail-closed until
    a clinician-approved structured evaluation policy is persisted.
    """
    # Get plan
    plan = (
        db.query(RehabPlan)
        .filter(RehabPlan.id == plan_id, RehabPlan.clinic_id == clinic_id)
        .first()
    )
    if not plan:
        raise HTTPException(status_code=404, detail=get_message(MessageKey.PLAN_NOT_FOUND))
    # Verify doctor owns this patient's plan
    rel = (
        db.query(DoctorPatient)
        .filter(
            active_assignment_filter(
                doctor_id=current_user.id, patient_id=plan.patient_id, clinic_id=clinic_id
            ),
        )
        .first()
    )
    if not rel:
        raise HTTPException(status_code=403, detail=get_message(MessageKey.PATIENT_NOT_FOUND))
    _require_approved_plan(plan)

    # Get current phase
    current_phase = (
        db.query(RehabPhase)
        .filter(RehabPhase.plan_id == plan_id, RehabPhase.is_current == True)
        .first()
    )

    if not current_phase:
        # Try to get phase 1
        current_phase = (
            db.query(RehabPhase)
            .filter(RehabPhase.plan_id == plan_id, RehabPhase.phase_number == 1)
            .first()
        )

    if not current_phase:
        raise HTTPException(status_code=404, detail=get_message(MessageKey.NO_PHASES_FOUND))

    # Get next phase (if exists)
    next_phase = (
        db.query(RehabPhase)
        .filter(
            RehabPhase.plan_id == plan_id, RehabPhase.phase_number == current_phase.phase_number + 1
        )
        .first()
    )

    # Parse criteria from phase (stored as JSON or comma-separated)
    progress_criteria = _parse_criteria(current_phase.exit_criteria)
    regress_criteria = _parse_criteria(current_phase.regression_criteria)

    # Build patient metrics dict
    patient_metrics = {
        k: v for k, v in metrics.model_dump().items() if v is not None and k != "additional_metrics"
    }

    # Add any additional metrics
    if metrics.additional_metrics:
        patient_metrics.update(metrics.additional_metrics)

    # Evaluate progression
    result = evaluate_phase_readiness(
        current_phase=current_phase.phase_number,
        progress_criteria=progress_criteria,
        regress_criteria=regress_criteria,
        patient_metrics=patient_metrics,
    )

    # Get missing measurements
    missing = get_missing_measurements(progress_criteria, patient_metrics)

    return ProgressionEvaluationResponse(
        current_phase=current_phase.phase_number,
        phase_name=current_phase.phase_name,
        recommended_action=result["recommended_action"],
        ready_to_advance=result["ready_to_advance"],
        needs_regression=result["needs_regression"],
        confidence=result["confidence"],
        met_count=result["met_count"],
        total_count=result["total_count"],
        summary=result["summary"],
        warnings=result["warnings"],
        criteria_details=result["criteria_details"],
        missing_measurements=missing,
        next_phase_name=next_phase.phase_name if next_phase else None,
    )


@router.post("/plans/{plan_id}/advance-phase", response_model=PhaseActionResponse)
def advance_phase(
    plan_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_verified_doctor()),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """
    Advance patient to next phase.
    Doctor must confirm - this is an action, not automatic.
    """
    from datetime import datetime, timezone

    # P1-16 FIX: Verify doctor owns this patient's plan (IDOR prevention)
    plan = (
        db.query(RehabPlan)
        .filter(RehabPlan.id == plan_id, RehabPlan.clinic_id == clinic_id)
        .first()
    )
    if not plan:
        raise HTTPException(status_code=404, detail=get_message(MessageKey.PLAN_NOT_FOUND))
    rel = (
        db.query(DoctorPatient)
        .filter(
            active_assignment_filter(
                doctor_id=current_user.id, patient_id=plan.patient_id, clinic_id=clinic_id
            ),
        )
        .first()
    )
    if not rel:
        raise HTTPException(status_code=403, detail=get_message(MessageKey.PATIENT_NOT_FOUND))
    _require_approved_plan(plan)

    # Get current phase
    current_phase = (
        db.query(RehabPhase)
        .filter(RehabPhase.plan_id == plan_id, RehabPhase.is_current == True)
        .first()
    )

    if not current_phase:
        raise HTTPException(status_code=404, detail=get_message(MessageKey.PHASE_NOT_FOUND))

    # Get next phase
    next_phase = (
        db.query(RehabPhase)
        .filter(
            RehabPhase.plan_id == plan_id, RehabPhase.phase_number == current_phase.phase_number + 1
        )
        .first()
    )

    if not next_phase:
        raise HTTPException(status_code=400, detail=get_message(MessageKey.NO_NEXT_PHASE))

    # Update phases
    current_phase.is_current = False
    current_phase.completed_at = datetime.now(timezone.utc)

    next_phase.is_current = True
    next_phase.started_at = datetime.now(timezone.utc)

    # FIX-31-#16: Sync PlanVisibilityRule so PlanSlicer unlocks the new phase for patient.
    # Previously PlanSlicer and PhaseProgression were two disconnected systems —
    # doctor could advance phase but patient dashboard would still show it locked.
    _visibility = db.query(PlanVisibilityRule).filter(PlanVisibilityRule.plan_id == plan_id).first()
    if _visibility:
        _visibility.current_unlocked_phase = next_phase.phase_number
        # Clear any manual lock that was set during the previous phase
        if (
            _visibility.is_locked
            and _visibility.lock_reason
            and "red_flag" not in (_visibility.lock_reason or "")
        ):
            _visibility.is_locked = False
            _visibility.lock_reason = None
            _visibility.locked_at = None
    else:
        # Create default visibility rule if none exists
        db.add(
            PlanVisibilityRule(
                plan_id=plan_id,
                patient_id=plan.patient_id,
                current_unlocked_phase=next_phase.phase_number,
                preview_days=7,
            )
        )

    # Update plan-level phase tracking
    plan.current_phase_number = next_phase.phase_number

    # Phase state and the patient's replacement instructions are one transaction.
    try:
        from app.services.audit_service import audit_service
        from app.services.task_scheduler import TaskSchedulerService

        audit_service.log(
            db=db,
            action_type="phase_progression",
            patient_id=plan.patient_id,
            user_id=current_user.id,
            input_data={"plan_version": getattr(plan, "version_number", None)},
            output_data={
                "plan_id": plan_id,
                "from_phase": current_phase.phase_number,
                "to_phase": next_phase.phase_number,
            },
            commit=False,
        )
        _sched_result = TaskSchedulerService(db).regenerate_after_phase_change(plan_id)
        db.commit()
    except Exception as _sched_err:
        db.rollback()
        import logging as _logging

        _logging.getLogger(__name__).warning(
            "phase_advance_task_regeneration_failed",
            extra={"plan_id": plan_id, "error": str(_sched_err)[:200]},
        )
        raise HTTPException(
            status_code=503,
            detail="Phase change could not be synchronized with patient instructions.",
        ) from _sched_err

    return {
        "status": "advanced",
        "plan_id": plan_id,
        "new_phase": next_phase.phase_number,
        "message": f"Advanced from Phase {current_phase.phase_number} to Phase {next_phase.phase_number}",
        "previous_phase": current_phase.phase_name,
        "current_phase": next_phase.phase_name,
        "started_at": next_phase.started_at,
        "task_regeneration": _sched_result,
    }


@router.post("/plans/{plan_id}/regress-phase", response_model=PhaseActionResponse)
def regress_phase(
    plan_id: int,
    payload: Optional[RegressPhaseBody] = None,
    reason: Optional[str] = None,  # legacy query fallback; the body wins
    db: Session = Depends(get_db),
    current_user: User = Depends(require_verified_doctor()),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """
    Regress patient to previous phase.
    Requires reason for audit trail (JSON body; query accepted as fallback).
    """
    from datetime import datetime, timezone

    reason = ((payload.reason if payload else None) or reason or "").strip()
    if not reason:
        raise HTTPException(status_code=422, detail="A reason is required to regress a phase.")

    # P1-16 FIX: Verify doctor owns this patient's plan (IDOR prevention)
    plan = (
        db.query(RehabPlan)
        .filter(RehabPlan.id == plan_id, RehabPlan.clinic_id == clinic_id)
        .first()
    )
    if not plan:
        raise HTTPException(status_code=404, detail=get_message(MessageKey.PLAN_NOT_FOUND))
    rel = (
        db.query(DoctorPatient)
        .filter(
            active_assignment_filter(
                doctor_id=current_user.id, patient_id=plan.patient_id, clinic_id=clinic_id
            ),
        )
        .first()
    )
    if not rel:
        raise HTTPException(status_code=403, detail=get_message(MessageKey.PATIENT_NOT_FOUND))
    _require_approved_plan(plan)

    # Get current phase
    current_phase = (
        db.query(RehabPhase)
        .filter(RehabPhase.plan_id == plan_id, RehabPhase.is_current == True)
        .first()
    )

    if not current_phase:
        raise HTTPException(status_code=404, detail=get_message(MessageKey.PHASE_NOT_FOUND))

    if current_phase.phase_number <= 1:
        raise HTTPException(status_code=400, detail=get_message(MessageKey.CANNOT_REGRESS_PHASE1))

    # Get previous phase
    prev_phase = (
        db.query(RehabPhase)
        .filter(
            RehabPhase.plan_id == plan_id, RehabPhase.phase_number == current_phase.phase_number - 1
        )
        .first()
    )

    if not prev_phase:
        raise HTTPException(
            status_code=400, detail=get_message(MessageKey.PREVIOUS_PHASE_NOT_FOUND)
        )

    # Update phases
    current_phase.is_current = False

    prev_phase.is_current = True
    prev_phase.started_at = datetime.now(timezone.utc)  # Restart the phase
    prev_phase.completed_at = None

    # FIX-31-#16: Sync PlanVisibilityRule on regression — lock the regressed-from phase
    _visibility = db.query(PlanVisibilityRule).filter(PlanVisibilityRule.plan_id == plan_id).first()
    if _visibility:
        _visibility.current_unlocked_phase = prev_phase.phase_number
        _visibility.is_locked = True
        _visibility.lock_reason = f"Phase regression: {reason}"
        _visibility.locked_at = datetime.now(timezone.utc)
        _visibility.locked_by = current_user.id

    # Update plan-level phase tracking
    plan.current_phase_number = prev_phase.phase_number

    # Regression, audit evidence, and replacement patient instructions are one
    # transaction. A partial clinical state is never reported as success.
    try:
        from app.services.audit_service import audit_service
        from app.services.task_scheduler import TaskSchedulerService

        audit_service.log(
            db=db,
            action_type="feedback_triggered_regression",
            patient_id=plan.patient_id,
            user_id=current_user.id,
            input_data={"reason": reason},
            output_data={
                "plan_id": plan_id,
                "from_phase": current_phase.phase_number,
                "to_phase": prev_phase.phase_number,
            },
            commit=False,
        )
        _sched_result = TaskSchedulerService(db).regenerate_after_phase_change(plan_id)
        db.commit()
    except Exception as _sched_err:
        db.rollback()
        import logging as _logging

        _logging.getLogger(__name__).warning(
            "phase_regress_task_regeneration_failed",
            extra={"plan_id": plan_id, "error": str(_sched_err)[:200]},
        )
        raise HTTPException(
            status_code=503,
            detail="Phase change could not be synchronized with patient instructions.",
        ) from _sched_err

    return {
        "status": "regressed",
        "plan_id": plan_id,
        "new_phase": prev_phase.phase_number,
        "message": f"Regressed from Phase {current_phase.phase_number} to Phase {prev_phase.phase_number}",
        "reason": reason,
        "current_phase": prev_phase.phase_name,
        "task_regeneration": _sched_result,
    }


def _parse_criteria(criteria_text: str) -> List[Any]:
    """Parse criteria from stored text (JSON array or comma-separated)"""
    if not criteria_text:
        return []

    # Try JSON first
    try:
        import json

        parsed = json.loads(criteria_text)
        if isinstance(parsed, list):
            return parsed
    except (json.JSONDecodeError, TypeError):
        pass  # M-05: Expected — criteria_text may not be JSON, falls through to comma-split

    # Try comma-separated
    if "," in criteria_text:
        return [c.strip() for c in criteria_text.split(",") if c.strip()]

    # Single criterion
    return [criteria_text.strip()] if criteria_text.strip() else []
