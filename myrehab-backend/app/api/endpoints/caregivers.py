"""
Caregiver API Endpoints
=======================
Family caregiver management and alerts.
Created: v0.7.2
"""

import secrets
from datetime import datetime, timezone
from typing import Optional, List
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import AliasChoices, BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from app.db.database import get_db
from app.api.deps import (
    get_current_clinic_id,
    get_current_user,
    require_caregiver_only,
    require_patient_access,
    verify_caregiver_patient_access,
    get_user_id_as_int,
)
from app.services.notification_templates import render, resolve_user_lang
from app.models.caregiver import (
    CaregiverAlert,
    CaregiverLink,
    caregiver_alert_filter,
    granted_caregiver_link_filter,
)
from app.models.caregiver_observation import CaregiverObservation
from app.models.daily_task import DailyTask
from app.models.patient import Patient
from app.core.messages import get_message, MessageKey
from app.core.clinic_time import clinic_today
from app.services.task_service import (
    CaregiverCompletionContext,
    TaskExecutionBlocked,
    TaskSafetyEvaluationFailed,
    complete_task,
)

from app.schemas.responses import (
    CaregiverActionResponse,
    CaregiverInviteResponse,
    CaregiverDashboardResponse,
    CaregiverPatientProgressResponse,
    CaregiverAlertListResponse,
    CaregiverTaskLogRequest,
    CaregiverTodayTaskItem,
    CaregiverObservationRequest,
    StatusResponse,
)


router = APIRouter()


class CaregiverCreate(BaseModel):
    caregiver_name: str
    caregiver_phone: Optional[str] = None
    relationship: Optional[str] = None
    can_view_progress: bool = True
    can_view_exercises: bool = True
    can_view_pain_reports: bool = True
    can_receive_alerts: bool = True
    can_message_doctor: bool = False


class CaregiverUpdate(BaseModel):
    caregiver_name: Optional[str] = None
    caregiver_phone: Optional[str] = None
    relationship: Optional[str] = None
    can_view_progress: Optional[bool] = None
    can_view_exercises: Optional[bool] = None
    can_view_pain_reports: Optional[bool] = None
    can_receive_alerts: Optional[bool] = None
    can_message_doctor: Optional[bool] = None


class CaregiverResponse(BaseModel):
    id: int
    caregiver_name: str
    caregiver_phone: Optional[str]
    relationship: Optional[str] = Field(
        validation_alias=AliasChoices("relationship", "relation_type")
    )
    can_view_progress: bool
    can_view_exercises: bool
    can_view_pain_reports: bool
    can_receive_alerts: bool
    can_message_doctor: bool
    is_active: bool
    accepted_at: Optional[datetime]

    model_config = ConfigDict(from_attributes=True)


@router.get("/my/caregivers", response_model=List[CaregiverResponse])
def get_my_caregivers(
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user),
    clinic_id: int = Depends(get_current_clinic_id),
):
    user_id = current_user.id
    role = current_user.role

    if role != "patient":
        raise HTTPException(
            status_code=403, detail=get_message(MessageKey.ONLY_PATIENTS_CAN_MANAGE_CAREGIVERS)
        )

    # `.filter(Patient.user_id == ...)` alone, unlike every sibling handler in
    # this file's "/my" family. One user can hold a Patient row per clinic, and
    # `.first()` returned whichever the database volunteered — so a patient
    # enrolled in two clinics could be shown the caregiver list belonging to the
    # other one. Scoped now to the clinic the request is authenticated for.
    patient = (
        db.query(Patient)
        .filter(Patient.user_id == int(user_id), Patient.clinic_id == clinic_id)
        .first()
    )
    if not patient:
        raise HTTPException(status_code=404, detail=get_message(MessageKey.PROFILE_NOT_FOUND))

    caregivers = (
        db.query(CaregiverLink)
        .filter(CaregiverLink.patient_id == patient.id, CaregiverLink.is_active == True)
        .all()
    )

    return caregivers


@router.post("/my/caregivers", response_model=CaregiverInviteResponse)
def add_caregiver(
    data: CaregiverCreate, db: Session = Depends(get_db), current_user=Depends(get_current_user)
):
    user_id = current_user.id
    role = current_user.role

    if role != "patient":
        raise HTTPException(
            status_code=403, detail=get_message(MessageKey.ONLY_PATIENTS_CAN_MANAGE_CAREGIVERS)
        )

    patient = db.query(Patient).filter(Patient.user_id == int(user_id)).first()
    if not patient:
        raise HTTPException(status_code=404, detail=get_message(MessageKey.PROFILE_NOT_FOUND))

    invite_token = secrets.token_urlsafe(32)

    caregiver = CaregiverLink(
        patient_id=patient.id,
        caregiver_name=data.caregiver_name,
        caregiver_phone=data.caregiver_phone,
        relation_type=data.relationship,
        can_view_progress=data.can_view_progress,
        can_view_exercises=data.can_view_exercises,
        can_view_pain_reports=data.can_view_pain_reports,
        can_receive_alerts=data.can_receive_alerts,
        can_message_doctor=data.can_message_doctor,
        invite_token=invite_token,
        invite_sent_at=datetime.now(timezone.utc),
    )

    db.add(caregiver)
    db.commit()
    db.refresh(caregiver)

    return {
        "id": caregiver.id,
        "caregiver_name": caregiver.caregiver_name,
        "invite_token": invite_token,
        "invite_link": f"/caregiver/accept?token={invite_token}",
        "message": "Caregiver added successfully",
    }


@router.patch("/my/caregivers/{caregiver_id}", response_model=CaregiverActionResponse)
def update_caregiver(
    caregiver_id: int,
    data: CaregiverUpdate,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user),
):
    user_id = current_user.id
    role = current_user.role

    if role != "patient":
        raise HTTPException(
            status_code=403, detail=get_message(MessageKey.ONLY_PATIENTS_CAN_MANAGE_CAREGIVERS)
        )

    patient = db.query(Patient).filter(Patient.user_id == int(user_id)).first()
    if not patient:
        raise HTTPException(status_code=404, detail=get_message(MessageKey.PROFILE_NOT_FOUND))

    caregiver = (
        db.query(CaregiverLink)
        .filter(CaregiverLink.id == caregiver_id, CaregiverLink.patient_id == patient.id)
        .first()
    )

    if not caregiver:
        raise HTTPException(status_code=404, detail=get_message(MessageKey.CAREGIVER_NOT_FOUND))

    update_data = data.model_dump(exclude_unset=True)
    if "relationship" in update_data:
        update_data["relation_type"] = update_data.pop("relationship")
    for key, value in update_data.items():
        setattr(caregiver, key, value)

    db.commit()

    return {"status": "updated", "message": "Caregiver updated", "caregiver_id": caregiver.id}


@router.delete("/my/caregivers/{caregiver_id}", response_model=StatusResponse)
def remove_caregiver(
    caregiver_id: int, db: Session = Depends(get_db), current_user=Depends(get_current_user)
):
    user_id = current_user.id
    role = current_user.role

    if role != "patient":
        raise HTTPException(
            status_code=403, detail=get_message(MessageKey.ONLY_PATIENTS_CAN_MANAGE_CAREGIVERS)
        )

    patient = db.query(Patient).filter(Patient.user_id == int(user_id)).first()
    if not patient:
        raise HTTPException(status_code=404, detail=get_message(MessageKey.PROFILE_NOT_FOUND))

    caregiver = (
        db.query(CaregiverLink)
        .filter(CaregiverLink.id == caregiver_id, CaregiverLink.patient_id == patient.id)
        .first()
    )

    if not caregiver:
        raise HTTPException(status_code=404, detail=get_message(MessageKey.CAREGIVER_NOT_FOUND))

    caregiver.is_active = False
    db.commit()

    return {"status": "removed", "message": "Caregiver removed"}


@router.post("/accept", response_model=CaregiverActionResponse)
def accept_caregiver_invite(
    token: str, db: Session = Depends(get_db), current_user=Depends(get_current_user)
):
    user_id = current_user.id

    caregiver = (
        db.query(CaregiverLink)
        .filter(CaregiverLink.invite_token == token, CaregiverLink.is_active == True)
        .first()
    )

    if not caregiver:
        raise HTTPException(status_code=404, detail=get_message(MessageKey.INVITE_NOT_FOUND))

    if caregiver.accepted_at:
        raise HTTPException(status_code=400, detail=get_message(MessageKey.INVITE_ALREADY_ACCEPTED))

    caregiver.caregiver_user_id = int(user_id)
    caregiver.accepted_at = datetime.now(timezone.utc)
    db.commit()

    return {
        "status": "accepted",
        "message": "Invite accepted",
        "caregiver_id": caregiver.id,
        "patient_id": caregiver.patient_id,
    }


@router.get("/dashboard", response_model=CaregiverDashboardResponse)
def get_caregiver_dashboard(db: Session = Depends(get_db), current_user=Depends(get_current_user)):
    user_id = current_user.id

    links = (
        db.query(CaregiverLink)
        .filter(granted_caregiver_link_filter(caregiver_user_id=int(user_id)))
        .all()
    )

    if not links:
        return {"patients": [], "message": "No patients linked"}

    patients_data = []
    for link in links:
        patient = link.patient
        if patient:
            user = patient.user
            patients_data.append(
                {
                    "patient_id": patient.id,
                    "patient_name": user.full_name if user else "Unknown",
                    "relationship": link.relation_type,
                    "permissions": {
                        "can_view_progress": link.can_view_progress,
                        "can_view_exercises": link.can_view_exercises,
                        "can_view_pain_reports": link.can_view_pain_reports,
                        "can_message_doctor": link.can_message_doctor,
                    },
                }
            )

    return {"patients": patients_data}


@router.get("/patient/{patient_id}/progress", response_model=CaregiverPatientProgressResponse)
def get_patient_progress_for_caregiver(
    patient_id: int, db: Session = Depends(get_db), current_user=Depends(get_current_user)
):
    user_id = current_user.id

    link = (
        db.query(CaregiverLink)
        .filter(
            granted_caregiver_link_filter(caregiver_user_id=int(user_id), patient_id=patient_id)
        )
        .first()
    )

    if not link:
        raise HTTPException(
            status_code=403, detail=get_message(MessageKey.NOT_AUTHORIZED_PATIENT_VIEW)
        )

    if not link.can_view_progress:
        raise HTTPException(status_code=403, detail=get_message(MessageKey.PROGRESS_NOT_PERMITTED))

    from app.models.gamification import PatientPoints
    from app.models.daily_task import DailyTask

    points = db.query(PatientPoints).filter(PatientPoints.patient_id == patient_id).first()

    recent_tasks = (
        db.query(DailyTask)
        .filter(DailyTask.patient_id == patient_id)
        .order_by(DailyTask.scheduled_date.desc())
        .limit(7)
        .all()
    )

    completed = sum(1 for t in recent_tasks if t.is_completed)
    total = len(recent_tasks)

    return {
        "patient_id": patient_id,
        "current_streak": points.current_streak if points else 0,
        "total_points": points.total_points if points else 0,
        "level": points.level if points else 1,
        "recent_compliance": {
            "completed": completed,
            "total": total,
            # Nothing scheduled in the window is no measurement: None, never 0%.
            "rate": round(completed / total * 100, 1) if total > 0 else None,
        },
    }


@router.get("/my/alerts", response_model=CaregiverAlertListResponse)
def get_caregiver_alerts(
    unread_only: bool = False,
    limit: int = 20,
    # The red-flags screen asks for red flags only: filtering the newest 100 of
    # every type client-side hid an older red flag behind newer reminders and
    # declared none assigned (design board, closing round).
    alert_type: Optional[str] = Query(None, pattern="^[a-z_]{1,40}$"),
    # Mirrors the inbox: the caller states the interface language it is
    # rendering into, so a recovered title cannot come back in a different
    # language from the page around it. Falls back to the account preference.
    # uz-Cyrl is a supported interface language and was rejected here, so a
    # Cyrillic reader could not even ask for their own script.
    lang: Optional[str] = Query(None, pattern="^(en|ru|uz|uz-Cyrl)$"),
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user),
):
    user_id = current_user.id

    # Access notices ride along even when this caregiver's link is revoked or
    # their alerts are switched off — see `caregiver_alert_filter`.
    query = db.query(CaregiverAlert).filter(
        caregiver_alert_filter(db, int(user_id), require_alerts_flag=True)
    )

    if unread_only:
        query = query.filter(CaregiverAlert.read_at == None)
    if alert_type:
        query = query.filter(CaregiverAlert.alert_type == alert_type)

    alerts = query.order_by(CaregiverAlert.created_at.desc()).limit(limit).all()

    # Rows written before the router rendered the caregiver's copy were stored
    # with an empty title and message — 20 of 20 on production — and the
    # reminders screen showed twenty cards reading only "MEDIUM / Needs
    # attention". Those rows carry no template_key or params, so their original
    # detail is not recoverable; what IS recoverable is the kind of event, from
    # alert_type. The caregiver templates' titles take no parameters, so the
    # title can be resolved on read without any token going unfilled. The body
    # stays as stored rather than being invented.
    resolved_lang = lang or resolve_user_lang(db, int(user_id))

    def _title_for(a) -> str:
        # The template wins over the stored title, not the other way round.
        # The stored copy is written by _render_stored_for_caregiver in English
        # by design — it is the durable fallback — so preferring it meant a
        # Russian or Cyrillic reader saw "Missed dose" while the row beside it,
        # written before that change and therefore blank, rendered correctly in
        # their language. Re-rendering is lossless here: the stored title was
        # itself produced from this same template, never edited by anyone.
        resolved, _ = render(f"{a.alert_type}_caregiver", resolved_lang, None)
        # render() echoes the key back when it knows nothing; that is not a title.
        if resolved and resolved != f"{a.alert_type}_caregiver":
            return resolved
        return a.title or ""

    return {
        "alerts": [
            {
                "id": a.id,
                "patient_id": a.patient_id,
                "alert_type": a.alert_type,
                "severity": a.severity,
                "title": _title_for(a),
                "message": a.message,
                "created_at": a.created_at.isoformat(),
                "read_at": a.read_at.isoformat() if a.read_at else None,
            }
            for a in alerts
        ],
        "unread_count": sum(1 for a in alerts if not a.read_at),
    }


@router.post("/my/alerts/{alert_id}/read", response_model=StatusResponse)
def mark_alert_read(
    alert_id: int, db: Session = Depends(get_db), current_user=Depends(get_current_user)
):
    user_id = current_user.id

    # Same predicate the list uses. It once omitted `is_active`, so a revoked
    # caregiver could not LIST alerts but could still mark one read — the read
    # path and the write path disagreed about the same relationship. Sharing
    # one filter is what keeps them from drifting again, and it means the
    # access notice a revoked caregiver CAN see is also one they can dismiss.
    alert = (
        db.query(CaregiverAlert)
        .filter(
            CaregiverAlert.id == alert_id,
            caregiver_alert_filter(db, int(user_id), require_alerts_flag=False),
        )
        .first()
    )

    if not alert:
        raise HTTPException(status_code=404, detail=get_message(MessageKey.ALERT_NOT_FOUND))

    alert.read_at = datetime.now(timezone.utc)
    db.commit()

    return {"status": "read", "message": "Alert marked as read"}


@router.get("/my-patients", response_model=list[dict])  # FM-05 FIX
def get_my_patients_as_caregiver(
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user),
):
    """
    Returns patients linked to this caregiver user.
    Flutter caregiver_home_screen.dart expects: List[{patient_id, patient_name, full_name}]
    """
    links = (
        db.query(CaregiverLink)
        .filter(granted_caregiver_link_filter(caregiver_user_id=int(current_user.id)))
        .all()
    )

    results = []
    for link in links:
        patient = link.patient
        if patient:
            user = patient.user
            name = user.full_name if user else "Unknown"
            results.append(
                {
                    "patient_id": patient.id,
                    "patient_name": name,
                    "full_name": name,
                    "relationship": link.relation_type,
                }
            )

    return results


@router.get("/tasks/today", response_model=list[CaregiverTodayTaskItem])
def get_caregiver_tasks_today(
    db: Session = Depends(get_db),
    current_user=Depends(require_caregiver_only()),
):
    """
    Returns today's exercise tasks for all patients linked to this caregiver.
    Flutter caregiver_home_screen.dart expects: List[{...task fields}]
    """
    links = (
        db.query(CaregiverLink)
        .filter(
            granted_caregiver_link_filter(caregiver_user_id=int(current_user.id)),
            CaregiverLink.can_view_exercises == True,
        )
        .all()
    )

    patient_ids = [link.patient_id for link in links]
    if not patient_ids:
        return []

    tasks = (
        db.query(DailyTask)
        .filter(
            DailyTask.patient_id.in_(patient_ids),
            DailyTask.scheduled_date == clinic_today(),
        )
        .all()
    )

    return [
        {
            "id": t.id,
            "patient_id": t.patient_id,
            "exercise_name": t.exercise_name,
            "exercise_description": t.exercise_description,
            "prescribed_sets": t.prescribed_sets,
            "prescribed_reps": t.prescribed_reps,
            "prescribed_duration_minutes": t.prescribed_duration_minutes,
            "prescribed_hold_seconds": getattr(t, "prescribed_hold_seconds", None),
            "stop_if_pain_exceeds": getattr(t, "stop_if_pain_exceeds", None),
            "precautions": getattr(t, "precautions", None),
            "contraindications": getattr(t, "contraindications", None),
            "status": t.status,
            "is_completed": t.is_completed,
            "scheduled_date": t.scheduled_date.isoformat(),
            "assistance_level": t.assistance_level,
            "caregiver_logged_at": (
                t.caregiver_logged_at.isoformat() if t.caregiver_logged_at else None
            ),
        }
        for t in tasks
    ]


@router.post("/patient/{patient_id}/task/{task_id}/log", response_model=dict)
def log_task_for_patient(
    patient_id: int,
    task_id: int,
    data: CaregiverTaskLogRequest,
    current_user=Depends(require_caregiver_only()),
    db: Session = Depends(get_db),
):
    """Caregiver logs a daily task completion on behalf of the linked patient."""
    link = verify_caregiver_patient_access(
        caregiver_user_id=get_user_id_as_int(current_user),
        patient_id=patient_id,
        db=db,
        require_flag="log_exercises",
    )

    task = (
        db.query(DailyTask)
        .filter(
            DailyTask.id == task_id,
            DailyTask.patient_id == patient_id,
        )
        .first()
    )
    if not task:
        raise HTTPException(status_code=404, detail="Task not found")

    valid_levels = ["independent", "minimal", "moderate", "maximal", "dependent"]
    if data.assistance_level not in valid_levels:
        raise HTTPException(
            status_code=422,
            detail=f"assistance_level must be one of {valid_levels}",
        )

    if data.pain_level_before is not None:
        task.pain_level_before = data.pain_level_before

    try:
        task = complete_task(
            db=db,
            task_id=task_id,
            patient_id=patient_id,
            completed_sets=data.completed_sets,
            completed_reps=data.completed_reps,
            completed_duration_minutes=data.completed_duration_minutes,
            pain_level_after=data.pain_level_after,
            difficulty_rating=data.difficulty_rating,
            caregiver_context=CaregiverCompletionContext(
                user_id=get_user_id_as_int(current_user),
                caregiver_link_id=link.id,
                assistance_level=data.assistance_level,
                assistance_notes=data.assistance_notes,
            ),
        )
    except TaskExecutionBlocked as exc:
        db.rollback()
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except TaskSafetyEvaluationFailed as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc

    if task is None:
        raise HTTPException(status_code=404, detail="Task not found")

    return {
        "success": True,
        "task_id": task_id,
        "assistance_level": data.assistance_level,
        "logged_by": current_user.full_name or current_user.phone,
        "logged_at": datetime.now(timezone.utc).isoformat(),
    }


@router.post("/patient/{patient_id}/observations", status_code=201, response_model=dict)
def save_observation(
    patient_id: int,
    data: CaregiverObservationRequest,
    current_user=Depends(require_caregiver_only()),
    db: Session = Depends(get_db),
):
    """Caregiver saves daily observation notes visible to doctor and nurse."""
    link = verify_caregiver_patient_access(
        caregiver_user_id=get_user_id_as_int(current_user),
        patient_id=patient_id,
        db=db,
    )

    from datetime import date as date_type

    try:
        obs_date = date_type.fromisoformat(data.observation_date)
    except ValueError:
        raise HTTPException(status_code=422, detail="observation_date must be YYYY-MM-DD format")

    obs = CaregiverObservation(
        caregiver_link_id=link.id,
        patient_id=patient_id,
        observation_date=obs_date,
        observation_text=data.observation_text,
        visible_to_doctor=True,
        visible_to_nurse=True,
        visible_to_patient=False,
    )
    db.add(obs)
    db.commit()
    db.refresh(obs)

    return {
        "id": obs.id,
        "patient_id": patient_id,
        "observation_date": str(obs.observation_date),
        "created_at": obs.created_at.isoformat(),
    }


@router.get("/patient/{patient_id}/observations", response_model=list)
def get_patient_observations(
    patient_id: int,
    _: int = Depends(require_patient_access),
    current_user=Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Doctor or nurse views caregiver observations for a patient."""
    if current_user.role not in ("doctor", "nurse", "caregiver"):
        raise HTTPException(status_code=403, detail="Access denied")

    # `require_patient_access` admits a caregiver on link EXISTENCE alone, so
    # this path ignored `can_view_observations` entirely -- the flag the
    # "About & safety" screen shows the patient as a thing they control.
    own_link_id = None
    if current_user.role == "caregiver":
        own_link_id = verify_caregiver_patient_access(
            caregiver_user_id=get_user_id_as_int(current_user),
            patient_id=patient_id,
            db=db,
            require_flag="observations",
        ).id

    obs_list = (
        db.query(CaregiverObservation)
        .filter(
            CaregiverObservation.patient_id == patient_id,
            CaregiverObservation.visible_to_doctor == True,
        )
        .order_by(CaregiverObservation.observation_date.desc())
        .limit(30)
        .all()
    )

    # Each note carries its author. The link id was saved with every observation
    # and dropped here, so with two family members the clinician could not tell
    # who observed what (backend-o3-caregiver-accept-500-and-observation-author).
    # A caregiver reading the same list is told which notes are theirs; another
    # family member's name and link are not theirs to see.
    links = {
        link.id: link
        for link in db.query(CaregiverLink)
        .filter(CaregiverLink.id.in_({o.caregiver_link_id for o in obs_list} or {0}))
        .all()
    }

    def _author(o):
        link = links.get(o.caregiver_link_id)
        is_mine = own_link_id is not None and o.caregiver_link_id == own_link_id
        disclose = link is not None and (current_user.role != "caregiver" or is_mine)
        return {
            "caregiver_link_id": o.caregiver_link_id if disclose else None,
            "caregiver_name": link.caregiver_name if disclose else None,
            "relation": link.relation_type if disclose else None,
            "is_mine": is_mine,
        }

    return [
        {
            "id": o.id,
            "observation_date": str(o.observation_date),
            "observation_text": o.observation_text,
            "created_at": o.created_at.isoformat(),
            **_author(o),
        }
        for o in obs_list
    ]
