# AUDIT-FIX-V4
"""Doctor Actions API Endpoints"""

import logging
from typing import List
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from app.db.database import get_db
from app.api.deps import require_verified_doctor, get_current_clinic_id
from app.models.user import User
from app.models.doctor_patient import DoctorPatient, active_assignment_filter
from app.models.rehab_plan import RehabPlan
from app.models.doctor_action import DoctorAction, ActionType
from app.models.message import Message, MessageType
from app.schemas.actions import ContinueAction, PauseAction, ActionResponse
from app.core.messages import get_message, MessageKey
from app.services import cache_service
from app.services.cache_service import active_plan_key

logger = logging.getLogger(__name__)

router = APIRouter()


def verify_access(doctor_id, patient_id, db, clinic_id):
    """Return the doctor's ACTIVE assignment to this patient in this clinic, or 404.

    Requires clinic_id + status=="active": a paused/ended assignment, or one in a
    different clinic, must not authorize acting on the patient (was previously
    missing both predicates — a paused or cross-clinic doctor could act). The row
    is returned because callers use its id for the patient-facing Message.
    """
    rel = (
        db.query(DoctorPatient)
        .filter(
            active_assignment_filter(
                doctor_id=doctor_id, patient_id=patient_id, clinic_id=clinic_id
            ),
        )
        .first()
    )
    if not rel:
        raise HTTPException(status_code=404, detail=get_message(MessageKey.PATIENT_NOT_FOUND))
    return rel


def plan_for_patient(db, plan_id, patient_id):
    """Return the plan ONLY if it belongs to this already-authorized patient.

    `verify_access` above proves doctor -> patient -> clinic. It says nothing
    about the plan, and every caller here also accepts a caller-supplied
    `plan_id` that was fetched as `RehabPlan.id == plan_id` with no linkage at
    all. A verified doctor could therefore pass the guard with one of their own
    patients and then pause, resume or rewrite ANY clinic's plan by id —
    `duration_weeks`, `current_phase_number`, `plan_text`, `notes` and the
    status state machine were all reachable that way. Three write endpoints,
    mounted live (main.py:821).

    Binding on `patient_id` is sufficient AND safe: the patient is already
    proven to belong to this doctor in this clinic, so plan -> patient ->
    clinic is closed. It is deliberately not ALSO filtered on
    `RehabPlan.clinic_id`, which is nullable on legacy rows and would silently
    404 historical plans that are in fact legitimate.
    """
    return (
        db.query(RehabPlan)
        .filter(RehabPlan.id == plan_id, RehabPlan.patient_id == patient_id)
        .first()
    )


@router.post("/continue", response_model=ActionResponse)
def continue_plan(
    data: ContinueAction,
    current_user: User = Depends(require_verified_doctor()),
    clinic_id: int = Depends(get_current_clinic_id),
    db: Session = Depends(get_db),
) -> dict:
    """Continue current plan."""
    rel = verify_access(current_user.id, data.patient_id, db, clinic_id)
    action = DoctorAction.create_continue_action(
        data.patient_id, data.plan_id, current_user.id, data.rationale
    )
    db.add(action)
    if data.notify_patient:
        msg = Message(
            doctor_patient_id=rel.id,
            sender_role="doctor",
            sender_id=current_user.id,
            message_type=MessageType.PLAN_UPDATE,
            content="Your plan has been reviewed and will continue.",
        )
        db.add(msg)
        action.notify_patient()
    # In-app notification row is always written so the patient learns the plan
    # was reviewed; the chat message above stays gated on `notify_patient`.
    try:
        from app.services.notification_router import notify

        notify(
            db,
            "plan_update",
            patient_id=data.patient_id,
            template_key="plan_reviewed",
            template_params={},
            reference_type="rehab_plan",
            reference_id=data.plan_id,
        )
    except Exception:
        # A dropped clinician notification must leave a trace. The request itself still succeeds -- failing the patient's action because a notification could not be sent would be worse -- but the failure is no longer silent.
        logger.exception("notification dispatch failed")
    db.commit()
    db.refresh(action)
    return ActionResponse(
        id=action.id,
        action_type=action.action_type,
        patient_id=action.patient_id,
        rationale=action.rationale,
        patient_notified=action.patient_notified,
        created_at=action.created_at,
    )


# ONE PLAN-APPROVAL AUTHORITY (S4). POST /modify took `changes.status` and moved
# the plan through RehabPlan.transition_to, so `{"status": "approved"}` approved a
# validated plan, and "delivered"/"active" advanced it, outside the v2 approval use
# case; it also rewrote `plan_text`/`duration_weeks` of an approved or delivered
# plan in place with no new version and no re-approval. Present since the
# repository's first commit (893a2cdd); the "P0-2 FIX" routed the status through
# the state machine, which kept the approval power instead of removing it. No web
# caller exists (apps/web has no /actions/ call) and the mobile service never
# mounted this router. Plan approval is /api/plans/jobs/{job_id}/approve; a plan's
# content changes through the versioned review edit. The route answers 410 and
# holds no session, so it cannot write.
@router.post("/modify", status_code=410)
def modify_plan(current_user: User = Depends(require_verified_doctor())):
    raise HTTPException(
        status_code=410,
        detail={
            "code": "PLAN_MODIFY_RETIRED",
            "message": "Plans are approved through /api/plans/jobs; content changes through the versioned review edit.",
        },
    )


@router.post("/pause", response_model=ActionResponse)
def pause_plan(
    data: PauseAction,
    current_user: User = Depends(require_verified_doctor()),
    clinic_id: int = Depends(get_current_clinic_id),
    db: Session = Depends(get_db),
) -> dict:
    """Pause plan."""
    rel = verify_access(current_user.id, data.patient_id, db, clinic_id)
    plan = plan_for_patient(db, data.plan_id, data.patient_id)
    if plan:
        # CRIT-10 FIX: Use transition_to() instead of direct assignment.
        # Direct assignment missed: is_paused=True, paused_at=now, pause_count+=1.
        # Patient's plan showed status="paused" but is_paused=False, pause_count=0.
        if not plan.transition_to("paused"):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"Cannot pause plan: invalid transition from '{plan.status}'.",
            )
    action = DoctorAction.create_pause_action(
        data.patient_id,
        data.plan_id,
        current_user.id,
        data.rationale,
        data.pause_reason,
        data.expected_resume_date,
    )
    db.add(action)
    if data.notify_patient:
        msg = Message(
            doctor_patient_id=rel.id,
            sender_role="doctor",
            sender_id=current_user.id,
            message_type=MessageType.PLAN_UPDATE,
            content="Your plan has been paused.",
        )
        db.add(msg)
        action.notify_patient()
    # The patient must always learn their plan changed state — the in-app
    # notification row is written regardless of the `notify_patient` chat
    # toggle (which only controls the doctor-composed chat message).
    try:
        from app.services.notification_router import notify

        notify(
            db,
            "plan_update",
            patient_id=data.patient_id,
            template_key="plan_paused",
            template_params={},
            reference_type="rehab_plan",
            reference_id=data.plan_id,
        )
    except Exception:
        # A dropped clinician notification must leave a trace. The request itself still succeeds -- failing the patient's action because a notification could not be sent would be worse -- but the failure is no longer silent.
        logger.exception("notification dispatch failed")
    db.commit()
    # Invalidate patient's cached active plan — plan status changed to paused.
    cache_service.invalidate(active_plan_key(data.patient_id))
    db.refresh(action)
    return ActionResponse(
        id=action.id,
        action_type=action.action_type,
        patient_id=action.patient_id,
        rationale=action.rationale,
        patient_notified=action.patient_notified,
        created_at=action.created_at,
    )


@router.post("/resume", response_model=ActionResponse)
def resume_plan(
    patient_id: int,
    plan_id: int,
    rationale: str,
    current_user: User = Depends(require_verified_doctor()),
    clinic_id: int = Depends(get_current_clinic_id),
    db: Session = Depends(get_db),
) -> dict:
    """Resume paused plan."""
    rel = verify_access(current_user.id, patient_id, db, clinic_id)
    plan = plan_for_patient(db, plan_id, patient_id)
    if plan:
        # CRIT-10 FIX: Use transition_to() instead of direct assignment.
        # Direct assignment missed: activated_at=now, actual_start_date, is_paused=False.
        # After resume, plan showed status="active" but is_paused=True — contradictory state.
        if not plan.transition_to("active"):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"Cannot resume plan: invalid transition from '{plan.status}'.",
            )
    action = DoctorAction(
        patient_id=patient_id,
        plan_id=plan_id,
        doctor_id=current_user.id,
        action_type=ActionType.RESUME,
        rationale=rationale,
    )
    db.add(action)
    msg = Message(
        doctor_patient_id=rel.id,
        sender_role="doctor",
        sender_id=current_user.id,
        message_type=MessageType.PLAN_UPDATE,
        content="Your plan has been resumed.",
    )
    db.add(msg)
    action.notify_patient()
    try:
        from app.services.notification_router import notify

        notify(
            db,
            "plan_update",
            patient_id=patient_id,
            template_key="plan_resumed",
            template_params={},
            reference_type="rehab_plan",
            reference_id=plan_id,
        )
    except Exception:
        # A dropped clinician notification must leave a trace. The request itself still succeeds -- failing the patient's action because a notification could not be sent would be worse -- but the failure is no longer silent.
        logger.exception("notification dispatch failed")
    db.commit()
    # Invalidate patient's cached active plan — plan status changed to active.
    cache_service.invalidate(active_plan_key(patient_id))
    db.refresh(action)
    return ActionResponse(
        id=action.id,
        action_type=action.action_type,
        patient_id=action.patient_id,
        rationale=action.rationale,
        patient_notified=action.patient_notified,
        created_at=action.created_at,
    )


@router.get("/history/{patient_id}", response_model=List[ActionResponse])
def get_history(
    patient_id: int,
    current_user: User = Depends(require_verified_doctor()),
    clinic_id: int = Depends(get_current_clinic_id),
    db: Session = Depends(get_db),
) -> dict:
    """Get action history."""
    verify_access(current_user.id, patient_id, db, clinic_id)
    actions = (
        db.query(DoctorAction)
        .filter(DoctorAction.patient_id == patient_id)
        .order_by(DoctorAction.created_at.desc())
        .all()
    )
    return [
        ActionResponse(
            id=a.id,
            action_type=a.action_type,
            patient_id=a.patient_id,
            rationale=a.rationale,
            patient_notified=a.patient_notified,
            created_at=a.created_at,
        )
        for a in actions
    ]
