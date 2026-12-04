import logging
import json as _json_compat
from app.api.deps.plan_access import doctor_holds_plan
from app.core.messages import get_message, MessageKey
from app.core.config import get_settings

"""
Plan Approval Endpoints
=======================
Safety validation and approval workflow for rehab plans.
Ensures plans meet safety criteria before reaching patients.
"""

from datetime import datetime, timezone
import uuid
from typing import Annotated, Optional, List
from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, ConfigDict, Field, StringConstraints
from sqlalchemy.orm import Session

from app.db.database import get_db
from app.models.rehab_plan import RehabPlan
from app.models.plan_exercise import PlanExercise
from app.services.task_scheduler import TaskSchedulerService
from app.api.deps.patient_access import system_admin_clinical_denied
from app.api.deps import (
    get_current_user,
    require_verified_doctor,
    get_user_id_as_int,
    get_current_clinic_id,
)
from app.models.patient import Patient
from app.models.ai_audit_log import AIAuditLog
from app.models.doctor_patient import DoctorPatient, active_assignment_filter
from app.domain.plan.lifecycle import PlanStatus, TERMINAL_STATUSES, PENDING_STATUSES


logger = logging.getLogger(__name__)
from app.schemas.responses import PlanPendingResponse

router = APIRouter()


def verify_plan_access(db: Session, user_id: int, user_role: str, plan: RehabPlan, clinic_id: int):
    """Verify user has access to the plan. Raises 403 if not authorized.

    The system admin is refused: a plan is clinical content."""
    if user_role == "admin":
        raise system_admin_clinical_denied()

    # The doctor who treats the patient NOW (app/api/deps/plan_access.py).
    # Authorship is not authority: an author whose assignment ended (transfer,
    # discharge) approved a pending draft for a patient they no longer treat.
    if not doctor_holds_plan(db, user_id, plan, clinic_id):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=get_message(MessageKey.NOT_AUTHORIZED_PLAN),
        )
    return True


# ===== SCHEMAS =====


class ApprovalChecklist(BaseModel):
    """Checklist items for plan approval."""

    videos_verified: bool = Field(
        default=False, description="All exercises have verified video links"
    )
    progression_defined: bool = Field(
        default=False, description="Phase progression criteria defined"
    )
    red_flags_defined: bool = Field(
        default=False,
        description="Retired 2026-10-01 with the clearance section: accepted, not required",
    )
    contraindications_reviewed: bool = Field(
        default=False, description="Patient contraindications reviewed - MANDATORY"
    )
    duration_appropriate: bool = Field(default=False, description="Plan duration is evidence-based")
    goals_measurable: bool = Field(default=False, description="Goals are specific and measurable")
    # P2-06 FIX: Doctor must acknowledge safety warnings before approval.
    # Default=False for backward compat (existing Flutter clients work without change).
    safety_warnings_reviewed: bool = Field(
        default=False, description="Doctor has reviewed all safety warnings"
    )


class ApprovalRequest(BaseModel):
    """Request to approve a plan."""

    plan_id: int
    checklist: ApprovalChecklist
    clinical_notes: Optional[str] = None


class SimpleApprovalRequest(BaseModel):
    """Simple approval request for path-based endpoint."""

    checklist: Optional[ApprovalChecklist] = None
    clinical_notes: Optional[str] = None


class RejectRequest(BaseModel):
    """Request to reject a plan."""

    reason: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
    clinical_notes: Optional[str] = None


class SafetyValidationResult(BaseModel):
    """Result of safety validation check."""

    is_safe: bool
    errors: List[str] = []
    warnings: List[str] = []
    exercises_without_videos: List[str] = []
    missing_red_flags: bool = False


class PlanVersionInfo(BaseModel):
    """Information about plan versions."""

    plan_id: int
    version_number: float
    is_current: bool
    is_approved: bool
    status: str
    created_at: datetime
    approved_at: Optional[datetime] = None

    model_config = ConfigDict(from_attributes=True)


class PendingPlanInfo(BaseModel):
    """Information about a pending plan."""

    id: int
    patient_id: int
    patient_name: Optional[str] = None
    diagnosis: str
    status: str
    version_number: float
    created_at: datetime
    total_phases: int
    current_phase_number: int

    model_config = ConfigDict(from_attributes=True)


# ===== SAFETY VALIDATION =====


def validate_plan_safety(
    plan: RehabPlan, exercises: List[PlanExercise], db: Session
) -> SafetyValidationResult:
    """
    Comprehensive safety validation for a rehab plan.
    Returns detailed validation results.
    """
    errors = []
    warnings = []
    exercises_without_videos = []

    # No hardcoded clinical rule screen runs at approval. Red-flag, drug and
    # contraindication reasoning is the LLM's evidence-grounded plan content, and
    # every plan requires explicit doctor review.
    #
    # Plan-level emergency content (red flags, stop criteria, emergency action)
    # was retired with the clearance section on 2026-10-01 (owner decision): a
    # three-layer plan never carries it, so a [CRITICAL] "no red flags"
    # acknowledgement fired on every plan and carried no signal (ledger L-39).
    # `missing_red_flags` stays in the response, always False, for the clients
    # that read the field.
    missing_red_flags = False

    # Check 2: Exercise videos must be real/verified.
    # Backward compatibility: older PlanExercise rows do not have video_status.
    # In that case we fallback to URL presence with lightweight placeholder filtering.
    for exercise in exercises:
        _video_status = getattr(exercise, "video_status", None)
        _video_url = (getattr(exercise, "video_url", None) or "").strip()
        _has_verified_video = False
        if _video_status is not None:
            _has_verified_video = str(_video_status).lower() == "verified"
        else:
            _lower_url = _video_url.lower()
            _looks_placeholder = any(
                token in _lower_url for token in ("placeholder", "example.com", "todo", "tbd")
            )
            _has_verified_video = bool(_video_url) and not _looks_placeholder

        if not _has_verified_video:
            _status_note = f" (status: {_video_status})" if _video_status is not None else ""
            exercises_without_videos.append(f"{exercise.exercise_name}{_status_note}")

    if exercises_without_videos:
        warnings.append(
            f"{len(exercises_without_videos)} exercises missing video demonstrations - "
            "video upload is pending and should be completed before delivery"
        )

    # Check 4: Duration rationale required
    if not plan.duration_rationale:
        warnings.append("Duration rationale not provided - recommended for evidence-based practice")

    # Check 5: At least one exercise expected (degenerate plan).
    # Warn-Never-Block: surfaced as a warning; the doctor decides.
    if len(exercises) == 0:
        warnings.append(get_message(MessageKey.CANNOT_APPROVE_NO_EXERCISES))

    # No hardcoded condition-specific completeness rules (e.g. keyword-matched
    # "lower limb" diagnoses requiring weight-bearing status). Condition-specific
    # precautions such as weight-bearing limits are part of the LLM's
    # evidence-grounded plan content and the mandatory doctor review — not a
    # hardcoded keyword table that only covers a fixed set of diagnoses.

    is_safe = len(errors) == 0

    return SafetyValidationResult(
        is_safe=is_safe,
        errors=errors,
        warnings=warnings,
        exercises_without_videos=exercises_without_videos,
        missing_red_flags=missing_red_flags,
    )


def _apply_fortress_gating(
    plan: RehabPlan,
    validation: SafetyValidationResult,
    db: Session,
) -> None:
    """
    Surface Fortress safety findings as WARNINGS to the approving doctor.

    Design philosophy (per platform document):
      "The system never blocks plan generation entirely, but it always
       communicates the evidence strength and safety status of every plan
       it produces."

    The doctor is ALWAYS the final authority. This function adds warnings
    with severity tags ([RED], [CRITICAL]) so the UI can render them
    prominently, but NEVER blocks approval. The doctor reviews, decides,
    and takes clinical responsibility.

    Reads _v61_fortress from the plan's AI response and surfaces:
      - Non-compliance warnings (violations, removed exercises)
      - Auto-deliver blocked warnings (low evidence tier)
      - Low confidence score warnings
      - RED violation warnings (most severe — prominently flagged)
      - WITHHELD/REJECTED delivery decision warnings
      - Evidence ledger non-compliance warnings

    This function MUTATES validation.warnings in place. Never touches errors.
    Called by ALL approval endpoints to ensure consistent fortress reporting.
    """
    _raw = plan.ai_raw_response or {}
    if isinstance(_raw, str):
        try:
            _raw = _json_compat.loads(_raw)
        except (ValueError, TypeError):
            _raw = {}
    _fort = _raw.get("_v61_fortress", {})
    if not _fort:
        return

    fortress_warnings = []

    if not _fort.get("is_fully_compliant", True):
        _viol = _fort.get("violation_summary", {}).get("total", 0)
        _removed = len(_fort.get("exercises_removed", []))
        fortress_warnings.append(
            f"Fortress verification: {_viol} violations detected, "
            f"{_removed} exercises removed during safety check"
        )

    if _fort.get("auto_deliver_blocked", False):
        _tier = _fort.get("overall_evidence_tier", 4)
        fortress_warnings.append(
            f"Evidence tier {_tier}: Fortress recommends doctor-only review before patient delivery"
        )

    _score = _fort.get("fortress_score", 100)
    _threshold = get_settings().FORTRESS_SCORE_THRESHOLD
    if _score < _threshold:
        fortress_warnings.append(
            f"[CRITICAL] Fortress confidence score: {_score:.0f}/100 "
            f"(below {_threshold} threshold) - review all exercises before approving"
        )

    # RED violations — most severe. Flagged prominently but doctor decides.
    _red_count = _fort.get("violation_summary", {}).get("by_severity", {}).get("RED", 0)
    if _red_count > 0:
        fortress_warnings.append(
            f"[RED] Fortress: {_red_count} RED severity violation(s) detected. "
            "Exercises may have been removed for contraindications or "
            "drug interactions. Review plan carefully before approving."
        )

    # WITHHELD/REJECTED delivery decision — warn doctor, don't block.
    _delivery = _fort.get("delivery_decision", "")
    if _delivery in ("WITHHELD", "REJECTED"):
        fortress_warnings.append(
            f"[RED] Fortress delivery decision: {_delivery}. "
            "Automated delivery was blocked. Doctor approval required "
            "to override and deliver to patient."
        )

    # Evidence ledger check (best-effort)
    try:
        from app.models.evidence_ledger import EvidenceLedger

        ledger = (
            db.query(EvidenceLedger)
            .filter(EvidenceLedger.patient_id == plan.patient_id)
            .order_by(EvidenceLedger.created_at.desc())
            .first()
        )
        if ledger and not ledger.is_fully_compliant:
            fortress_warnings.append(
                f"Evidence ledger: plan marked non-compliant "
                f"(review reasons: {ledger.doctor_review_reasons})"
            )
    except Exception:
        pass  # Ledger check is best-effort

    if fortress_warnings:
        validation.warnings.extend(fortress_warnings)


def _execute_plan_approval(
    plan: RehabPlan,
    checklist: ApprovalChecklist,
    user_id: int,
    validation: SafetyValidationResult,
    db: Session,
    clinical_notes: str = None,
) -> dict:
    """
    Execute plan approval: update status, commit, generate tasks.

    Called by ALL approval endpoints after validation + fortress gating pass.
    Single source of truth for the approval side effects.

    Raises HTTPException if validation.errors exist.
    Returns the approval response dict on success.
    """
    if validation.errors:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=get_message(MessageKey.SAFETY_VALIDATION_FAILED).format(
                errors="; ".join(validation.errors)
            ),
        )

    # CRIT-10 FIX: Block approval of plans in terminal/unsafe states.
    _TERMINAL_STATES = {s.value for s in TERMINAL_STATUSES}
    if plan.status in _TERMINAL_STATES:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=get_message(MessageKey.CANNOT_APPROVE_TERMINAL_STATE).format(state=plan.status),
        )

    # P2-06 FIX: Warn-Never-Block acknowledgment for safety warnings.
    # If plan has safety warnings and doctor did not check the box,
    # record it in the audit trail but DO NOT block approval.
    _raw = plan.ai_raw_response or {}
    if isinstance(_raw, str):
        try:
            _raw = _json_compat.loads(_raw)
        except (ValueError, TypeError):
            _raw = {}
    _plan_warnings = _raw.get("_safety_warnings", [])
    # BUG-10 FIX: For WITHHELD plans or fortress below threshold, REQUIRE safety review
    _raw_fort = _raw.get("_v61_fortress", {})
    _fort_score = _raw_fort.get("fortress_score", 100)
    _delivery = _raw_fort.get("delivery_decision", "AUTO_DELIVER")
    _fort_threshold = get_settings().FORTRESS_SCORE_THRESHOLD
    _is_high_risk = _fort_score < _fort_threshold or _delivery in ("WITHHELD", "REJECTED")

    # ── Warn-Never-Block CRITICAL acknowledgment gate ──
    # Per-patient critical conditions (NOT hardcoded): a "Block"-severity drug
    # interaction in THIS patient's generated plan, or a [CRITICAL]-tagged safety
    # warning. These require explicit doctor acknowledgment before approval — they
    # never permanently block (acknowledging proceeds), honouring "warn the doctor
    # of emergency situations before approval".
    _drug_interactions = _raw.get("drug_interactions", []) or _raw.get(
        "drug_exercise_interaction_matrix", []
    )
    _has_block_ddi = any(
        isinstance(di, dict) and str(di.get("severity", "")).strip().lower() == "block"
        for di in _drug_interactions
    )
    _has_critical_warning = any(
        isinstance(w, str) and w.startswith("[CRITICAL]") for w in validation.warnings
    )
    _has_critical_condition = _has_block_ddi or _has_critical_warning

    if _has_critical_condition and not checklist.safety_warnings_reviewed:
        validation.errors.append(get_message(MessageKey.PLAN_CRITICAL_ACK_REQUIRED))
        logger.warning(
            "[Approval] CRITICAL condition on plan %s requires acknowledgment "
            "(block_ddi=%s, critical_warning=%s) — doctor %s",
            plan.id,
            _has_block_ddi,
            _has_critical_warning,
            user_id,
        )

    if _is_high_risk and not checklist.safety_warnings_reviewed:
        validation.errors.append(
            get_message(MessageKey.PLAN_HIGH_RISK_REVIEW_REQUIRED).format(
                score=int(_fort_score), delivery=_delivery
            )
        )
    elif _is_high_risk and not clinical_notes:
        # High-risk plans also need clinical notes (but don't block if just warnings)
        validation.warnings.append(
            f"[HIGH] Plan fortress={_fort_score}, delivery={_delivery}. "
            "Clinical notes explaining approval rationale are strongly recommended."
        )
    elif _plan_warnings and not checklist.safety_warnings_reviewed:
        validation.warnings.append(
            f"[HIGH] Plan has {len(_plan_warnings)} safety warning(s) not explicitly "
            "acknowledged by approving doctor (WARNINGS_NOT_REVIEWED). "
            "Approval proceeds per Warn-Never-Block policy."
        )
        logger.warning(
            f"[Approval] P2-06: Plan {plan.id} approved with {len(_plan_warnings)} "
            "un-reviewed safety warnings by user %s",
            user_id,
        )

    if not checklist.videos_verified:
        validation.warnings.append(
            "Exercise videos are not fully verified yet; upload/link videos before patient delivery."
        )

    # ── CRIT-11 FIX: Re-check after high-risk blocker may have been appended ──
    # BUG: Previously, validation.errors was checked ONLY before the high-risk
    # blocker was added (line 346). If the plan had no pre-existing errors but
    # WAS high-risk with un-reviewed warnings, the blocker was appended but
    # never enforced — approval proceeded anyway.
    if validation.errors:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=get_message(MessageKey.SAFETY_VALIDATION_FAILED).format(
                errors="; ".join(validation.errors)
            ),
        )

    # MED-06 FIX: Use transition_to() to respect state machine.
    _transitioned = plan.transition_to(PlanStatus.APPROVED.value, actor_id=user_id)
    if not _transitioned:
        if plan.status == PlanStatus.DRAFT.value:
            plan.transition_to(PlanStatus.VALIDATED.value)
            _transitioned = plan.transition_to(PlanStatus.APPROVED.value, actor_id=user_id)
    if not _transitioned:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=get_message(MessageKey.CANNOT_APPROVE_INVALID_TRANSITION).format(
                state=plan.status
            ),
        )
    _checklist_data = checklist.model_dump()
    if clinical_notes:
        _checklist_data["clinical_notes"] = clinical_notes
        _checklist_data["clinical_notes_at"] = datetime.now(timezone.utc).isoformat()
    plan.approval_checklist = _checklist_data

    db.add(
        AIAuditLog(
            audit_id=str(uuid.uuid4()),
            patient_id=plan.patient_id,
            doctor_id=user_id,
            user_id=user_id,
            action_type="plan_approval",
            input_summary=f"Plan {plan.id} (v{plan.version_number}) approved",
            status="completed",
        )
    )

    db.commit()

    # Auto-generate first week of daily tasks
    tasks_created = 0
    try:
        scheduler = TaskSchedulerService(db)
        task_result = scheduler.generate_on_approval(plan.id)
        tasks_created = task_result.get("tasks_created", 0)
        logger.info(f"[Approval] Auto-generated {tasks_created} tasks for plan {plan.id}")
    except Exception as task_err:
        logger.warning(f"[Approval] Task generation failed (non-blocking): {task_err}")

    return {
        "success": True,
        "message": "Plan approved successfully",
        "plan_id": plan.id,
        "version": plan.version_number,
        "approved_at": plan.approved_at.isoformat(),
        "warnings": validation.warnings,
        "tasks_generated": tasks_created,
    }


def _validate_required_approval_checklist(checklist: ApprovalChecklist) -> None:
    """Enforce mandatory approval checklist items consistently across endpoints."""
    if not checklist.progression_defined:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=get_message(MessageKey.CANNOT_APPROVE_NO_PHASES),
        )
    if not checklist.contraindications_reviewed:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=get_message(MessageKey.CANNOT_APPROVE_CONTRAINDICATIONS),
        )


# ===== ENDPOINTS =====


@router.get("/pending", response_model=PlanPendingResponse)
def get_pending_plans(
    current_user=Depends(require_verified_doctor()),
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """
    Get all plans pending approval for the current doctor's patients.
    """
    doctor_id = get_user_id_as_int(current_user)

    # D-13: shared helper — dashboard endpoint uses the stricter variant.
    from app.services.doctor_patient_service import get_assigned_patient_ids

    # active_only stated explicitly, not inherited from the default: a doctor
    # discharged from a patient must not see that patient's plan in their
    # approval queue, and a future default change must be visible here.
    patient_ids = get_assigned_patient_ids(
        db, doctor_id=doctor_id, clinic_id=clinic_id, active_only=True
    )

    if not patient_ids:
        return {"pending": []}

    # Get pending plans (draft or awaiting approval)
    plans = (
        db.query(RehabPlan)
        .filter(
            RehabPlan.patient_id.in_(patient_ids),
            RehabPlan.clinic_id == clinic_id,
            RehabPlan.is_approved == False,
            RehabPlan.status.in_([s.value for s in PENDING_STATUSES]),
        )
        .order_by(RehabPlan.created_at.desc())
        .all()
    )

    # B-18 N+1 fix: pre-fetch patients and exercise counts in a single query each
    # instead of per-plan lookups inside the loop below.
    plan_ids = [p.id for p in plans]
    plan_patient_ids = list({p.patient_id for p in plans})

    patient_map = {}
    if plan_patient_ids:
        for pat in (
            db.query(Patient)
            .filter(Patient.id.in_(plan_patient_ids), Patient.clinic_id == clinic_id)
            .all()
        ):
            patient_map[pat.id] = pat

    exercise_count_map: dict = {}
    if plan_ids:
        from sqlalchemy import func

        for pid, cnt in (
            db.query(PlanExercise.plan_id, func.count(PlanExercise.id))
            .filter(PlanExercise.plan_id.in_(plan_ids), PlanExercise.is_active == True)
            .group_by(PlanExercise.plan_id)
            .all()
        ):
            exercise_count_map[pid] = cnt

    result = []
    for p in plans:
        patient = patient_map.get(p.patient_id)
        patient_name = None
        if patient:
            patient_name = getattr(patient, "name", None)
            if not patient_name:
                first_name = getattr(patient, "first_name", "") or ""
                last_name = getattr(patient, "last_name", "") or ""
                patient_name = f"{first_name} {last_name}".strip() or None
        exercise_count = exercise_count_map.get(p.id, 0)
        ai_confidence_raw = getattr(p, "ai_confidence_level", None)
        if isinstance(ai_confidence_raw, str):
            conf_clean = ai_confidence_raw.replace("%", "").strip()
            ai_confidence = (
                float(conf_clean) / 100 if conf_clean.replace(".", "").isdigit() else 0.85
            )
        elif isinstance(ai_confidence_raw, (int, float)):
            ai_confidence = float(ai_confidence_raw)
        else:
            ai_confidence = 0.85

        total_phases = getattr(p, "total_phases", 0) or 0
        duration_weeks = getattr(p, "duration_weeks", None)
        result.append(
            {
                "id": p.id,
                "patient_id": p.patient_id,
                "patient_name": patient_name,
                "diagnosis": p.diagnosis,
                "status": p.status,
                "version_number": p.version_number,
                "created_at": p.created_at.isoformat() if p.created_at else None,
                "total_phases": total_phases,
                "current_phase_number": getattr(p, "current_phase_number", 1),
                # H-11 FIX: Fields needed by Flutter PendingPlan model
                "generated_at": p.created_at.isoformat() if p.created_at else None,
                "ai_confidence": ai_confidence,
                "phase_count": total_phases,
                "exercise_count": exercise_count,
                "duration": f"{duration_weeks} weeks" if duration_weeks else "TBD",
                "ai_provider": getattr(p, "ai_provider", None),
                "engine_version": getattr(p, "engine_version", None),
            }
        )

    return {"pending": result}


@router.get("/validate/{plan_id}", response_model=SafetyValidationResult)
def validate_plan(
    plan_id: int,
    db: Session = Depends(get_db),
    current_user=Depends(require_verified_doctor()),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """
    Validate a plan's safety before approval.
    Returns detailed validation results with errors and warnings.
    Requires verified-doctor (or admin) access — enforced by dependency.
    """
    user_role = getattr(current_user, "role", "")

    plan = (
        db.query(RehabPlan)
        .filter(RehabPlan.id == plan_id, RehabPlan.clinic_id == clinic_id)
        .first()
    )
    if not plan:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail=get_message(MessageKey.PLAN_NOT_FOUND)
        )

    # SECURITY FIX: Verify access to plan
    user_id = int(current_user.id if not isinstance(current_user, dict) else current_user["id"])
    verify_plan_access(db, user_id, user_role, plan, clinic_id)

    exercises = (
        db.query(PlanExercise)
        .filter(PlanExercise.plan_id == plan_id, PlanExercise.is_active == True)
        .all()
    )

    result = validate_plan_safety(plan, exercises, db)
    return result


@router.post("/{plan_id}/approve", response_model=dict)
def approve_plan_by_id(
    plan_id: int,
    request: Optional[SimpleApprovalRequest] = None,
    db: Session = Depends(get_db),
    current_user=Depends(require_verified_doctor()),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """
    Approve a plan by plan_id in path.
    Flutter-compatible endpoint.
    Uses shared _apply_fortress_gating + _execute_plan_approval for
    consistent safety enforcement across all approval paths.
    Requires verified-doctor (or admin) — enforced by dependency.
    """
    user_role = getattr(current_user, "role", "")
    user_id = int(current_user.id if not isinstance(current_user, dict) else current_user["id"])

    # Lock the plan row for the duration of this transaction so two concurrent
    # approvals serialize: the second blocks until the first commits, then sees
    # is_approved=True and 400s instead of both running _execute_plan_approval
    # (double activation + duplicate side effects). No-op on SQLite (tests).
    plan = (
        db.query(RehabPlan)
        .filter(RehabPlan.id == plan_id, RehabPlan.clinic_id == clinic_id)
        .with_for_update()
        .first()
    )
    if not plan:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail=get_message(MessageKey.PLAN_NOT_FOUND)
        )

    # SECURITY: Verify doctor-patient assignment
    verify_plan_access(db, user_id, user_role, plan, clinic_id)

    if plan.is_approved:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=get_message(MessageKey.PLAN_ALREADY_APPROVED),
        )

    checklist = request.checklist if request and request.checklist else ApprovalChecklist()
    _validate_required_approval_checklist(checklist)

    exercises = (
        db.query(PlanExercise)
        .filter(PlanExercise.plan_id == plan_id, PlanExercise.is_active == True)
        .all()
    )

    validation = validate_plan_safety(plan, exercises, db)

    # Fortress gating (shared with legacy endpoint)
    _apply_fortress_gating(plan, validation, db)

    # Execute approval (shared with legacy endpoint)
    _notes = request.clinical_notes if request else None
    return _execute_plan_approval(plan, checklist, user_id, validation, db, clinical_notes=_notes)


@router.post("/{plan_id}/reject", response_model=dict)
def reject_plan(
    plan_id: int,
    request: RejectRequest,
    db: Session = Depends(get_db),
    current_user=Depends(require_verified_doctor()),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """
    Reject a plan with a reason.
    Requires verified-doctor (or admin) — enforced by dependency.
    """
    user_role = getattr(current_user, "role", "")
    user_id = int(current_user.id if not isinstance(current_user, dict) else current_user["id"])

    plan = (
        db.query(RehabPlan)
        .filter(RehabPlan.id == plan_id, RehabPlan.clinic_id == clinic_id)
        .first()
    )
    if not plan:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail=get_message(MessageKey.PLAN_NOT_FOUND)
        )

    # SECURITY FIX: Verify access to plan
    verify_plan_access(db, user_id, user_role, plan, clinic_id)

    if plan.is_approved:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=get_message(MessageKey.CANNOT_REJECT_APPROVED),
        )

    # CRIT-10 FIX: Block rejection of terminal/already-rejected plans.
    if plan.status in {s.value for s in TERMINAL_STATUSES}:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=get_message(MessageKey.CANNOT_REJECT_TERMINAL_STATE).format(state=plan.status),
        )
    if not plan.transition_to(PlanStatus.REJECTED.value):
        # CRIT-10 FIX: Never bypass state machine. If transition_to fails,
        # the plan is in a state that cannot legally become "rejected"
        # (e.g., active, delivered, paused). Forcing it corrupts state
        # and loses side effects (is_approved=False, updated_at).
        logger.error(
            f"[PlanApproval] CRIT-10: Cannot reject plan {plan.id} "
            f"from state '{plan.status}'. State machine denied transition."
        )
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=get_message(MessageKey.CANNOT_REJECT_INVALID_TRANSITION).format(
                state=plan.status
            ),
        )
    plan.clinical_interpretation = {
        "rejection_reason": request.reason,
        "rejection_notes": request.clinical_notes,
        "rejected_by": user_id,
        "rejected_at": datetime.now(timezone.utc).isoformat(),
    }

    db.add(
        AIAuditLog(
            audit_id=str(uuid.uuid4()),
            patient_id=plan.patient_id,
            doctor_id=user_id if user_role == "doctor" else None,
            user_id=user_id,
            action_type="plan_rejection",
            input_summary=f"Plan {plan.id} rejected",
            status="completed",
        )
    )

    db.commit()

    return {
        "success": True,
        "message": "Plan rejected",
        "plan_id": plan.id,
        "reason": request.reason,
    }


@router.post("/create-version/{plan_id}", response_model=dict)
def create_new_version(
    plan_id: int,
    db: Session = Depends(get_db),
    current_user=Depends(require_verified_doctor()),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """
    Create a new version of an approved plan for editing.
    The original plan remains unchanged for audit trail.
    Requires verified-doctor (or admin) — enforced by dependency.
    """
    user_role = getattr(current_user, "role", "")
    user_id = int(current_user.id if not isinstance(current_user, dict) else current_user["id"])

    original_plan = (
        db.query(RehabPlan)
        .filter(RehabPlan.id == plan_id, RehabPlan.clinic_id == clinic_id)
        .first()
    )
    if not original_plan:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail=get_message(MessageKey.PLAN_NOT_FOUND)
        )

    # SECURITY FIX: Verify access to plan
    verify_plan_access(db, user_id, user_role, original_plan, clinic_id)

    from app.services.rehab_plan_lifecycle import demote_other_current_plans

    demote_other_current_plans(
        db, patient_id=original_plan.patient_id, clinic_id=original_plan.clinic_id
    )

    new_plan = original_plan.create_new_version(user_id)

    db.add(new_plan)
    db.flush()  # Get new_plan.id without committing - atomic transaction
    # db.refresh removed - single transaction

    # Every column of every active exercise, exactly as stored: a version never
    # invents a dose that was not set or drops a contraindication (O3, 2026-10-09).
    from app.services.plan_exercise_copy import copy_active_plan_exercises

    exercises_copied = copy_active_plan_exercises(db, from_plan_id=plan_id, to_plan_id=new_plan.id)

    db.commit()

    return {
        "success": True,
        "message": f"New version {new_plan.version_number} created",
        "original_plan_id": plan_id,
        "new_plan_id": new_plan.id,
        "new_version": new_plan.version_number,
        "exercises_copied": exercises_copied,
    }


@router.get("/versions/{patient_id}", response_model=List[PlanVersionInfo])
def get_plan_versions(
    patient_id: int,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """
    Get all plan versions for a patient.
    Useful for viewing plan history and audit trail.
    """
    # RBAC: Check authorization
    user_id = int(current_user.id if not isinstance(current_user, dict) else current_user["id"])
    user_role = getattr(current_user, "role", None)
    if user_role is None and isinstance(current_user, dict):
        user_role = current_user.get("role", "")
    if user_role is None:
        user_role = ""

    if user_role == "admin":
        raise system_admin_clinical_denied()

    # Every other caller: an assigned doctor or the patient themself.
    is_assigned = (
        db.query(DoctorPatient)
        .filter(
            active_assignment_filter(doctor_id=user_id, patient_id=patient_id, clinic_id=clinic_id),
        )
        .first()
    )

    is_self = (
        db.query(Patient)
        .filter(Patient.user_id == user_id, Patient.clinic_id == clinic_id, Patient.id == patient_id)
        .first()
    )

    if not is_assigned and not is_self:
        raise HTTPException(
            status_code=403, detail=get_message(MessageKey.NOT_AUTHORIZED_PATIENT_VIEW)
        )

    plans = (
        db.query(RehabPlan)
        .filter(
            RehabPlan.patient_id == patient_id,
            RehabPlan.clinic_id == clinic_id,
        )
        .order_by(RehabPlan.created_at.desc())
        .all()
    )

    return [
        PlanVersionInfo(
            plan_id=p.id,
            version_number=p.version_number,
            is_current=p.is_current_version,
            is_approved=p.is_approved,
            status=p.status,
            created_at=p.created_at,
            approved_at=getattr(p, "approved_at", None),
        )
        for p in plans
    ]


@router.post("/activate/{plan_id}", response_model=dict)
def activate_plan(
    plan_id: int,
    db: Session = Depends(get_db),
    current_user=Depends(require_verified_doctor()),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """
    Activate a delivered plan once the patient's chosen start date has come.
    Only approved plans can be activated.
    Requires verified-doctor (or admin) — enforced by dependency.

    No readiness review is required (owner decision, 2026-10-01): the plan
    becomes active on its chosen date by itself (app/services/plan_activation.py);
    this route stays for the mobile doctor app and activates through the same
    function, with the same audit entry and task schedule.
    """
    user_role = getattr(current_user, "role", "")

    plan = (
        db.query(RehabPlan)
        .filter(RehabPlan.id == plan_id, RehabPlan.clinic_id == clinic_id)
        .first()
    )
    if not plan:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail=get_message(MessageKey.PLAN_NOT_FOUND)
        )

    # SECURITY FIX: Verify access to plan
    user_id = int(current_user.id if not isinstance(current_user, dict) else current_user["id"])
    verify_plan_access(db, user_id, user_role, plan, clinic_id)

    if not plan.is_approved:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=get_message(MessageKey.PLAN_NOT_APPROVED),
        )

    # CRIT-10: activation runs through the state machine (transition_to), never
    # a direct status assignment, inside the shared activation function.
    from app.services.plan_activation import PlanActivationRefused, activate_delivered_plan

    try:
        activation = activate_delivered_plan(
            db, plan, actor_user_id=user_id, actor_role=user_role
        )
    except PlanActivationRefused as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

    return {
        "success": True,
        "message": "Plan activated successfully",
        "plan_id": plan.id,
        "activated_at": activation["activated_at"],
        "task_scheduler": activation["task_scheduler"],
    }
