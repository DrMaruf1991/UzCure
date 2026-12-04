"""The caregiver's own two screens: who am I caring for, and what may I see.

WHY THIS EXISTS
---------------
A caregiver can already log in to `myrehab-mobile-api` — `auth_router` is
mounted and `session_context` resolves their clinic through the link — and then
every endpoint they need 404s, because no caregiver router is in
`MOBILE_ROUTER_REGISTRATIONS`. They authenticate successfully into an app with
nothing in it.

The web equivalents exist but do not answer the question the app asks.
`GET /api/caregivers/my-patients` is declared `list[dict]`, so it has no schema
at all, and `GET /api/caregivers/patient/{id}/progress` checks one flag and
returns gamification points — a streak and a level, not "the information this
patient shared with me".

ABSENT IS NOT EMPTY
-------------------
Every section of the detail payload is `null` when the patient has not shared
it, and a list only when they have. This is the whole design of the endpoint.

An empty `progress` array and a withheld one are completely different
statements — one says "they have not done their exercises this week", which is
alarming and would send a family member to the phone, and the other says "that
is not mine to see". Collapsing both to `[]` makes the app say the first thing
whenever the patient means the second.

`permissions` is returned alongside so the client can render the reason
without guessing from a null.
"""

from __future__ import annotations

from datetime import date
from typing import Dict, List, Optional

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.api.deps import (
    get_user_id_as_int,
    require_caregiver_only,
    verify_caregiver_patient_access,
)
from app.core.clinic_time import clinic_today
from app.core.encryption import safe_text
from app.db.database import get_db
from app.models.caregiver import (
    CaregiverAlert,
    CaregiverLink,
    granted_caregiver_link_filter,
    permission_map,
)
from app.models.daily_task import DailyTask
from app.models.gamification import PatientPoints
from app.models.patient import Patient
from app.models.patient_lab_result import PatientLabResult
from app.models.user import User
from app.services.notification_templates import render, resolve_user_lang

router = APIRouter(prefix="/caregiver", tags=["Caregiver App"])

_RECENT_DAYS = 7
_LAB_LIMIT = 20
_ALERT_LIMIT = 20


# ─── Schemas ────────────────────────────────────────────────────────────


class ScopedPatient(BaseModel):
    patient_id: int
    name: str
    relation: Optional[str] = None
    added_at: Optional[date] = None
    permissions: Dict[str, bool]
    unread_alerts: int


class ScopeListResponse(BaseModel):
    patients: List[ScopedPatient]


class TaskItem(BaseModel):
    id: int
    exercise_name: Optional[str] = None
    prescribed_sets: Optional[int] = None
    prescribed_reps: Optional[int] = None
    prescribed_duration_minutes: Optional[int] = None
    is_completed: bool


class TodaySection(BaseModel):
    date: date
    tasks: List[TaskItem]
    completed: int
    total: int


class ProgressSection(BaseModel):
    current_streak: int
    total_points: int
    level: int
    completed: int
    total: int
    rate: float


class AlertItem(BaseModel):
    id: int
    alert_type: str
    severity: str
    title: str
    message: str
    created_at: str
    read_at: Optional[str] = None


class LabItem(BaseModel):
    test_name: str
    value: float
    unit: str
    reference_min: Optional[float] = None
    reference_max: Optional[float] = None
    # None = UNASSESSED (the result had no usable range/unit): unknown, not normal.
    is_abnormal: Optional[bool] = None
    collected_at: Optional[str] = None


class ScopedPatientDetail(BaseModel):
    patient_id: int
    name: str
    relation: Optional[str] = None
    permissions: Dict[str, bool]
    # null = withheld, [] = shared and empty. See the module docstring.
    today: Optional[TodaySection] = None
    progress: Optional[ProgressSection] = None
    alerts: Optional[List[AlertItem]] = None
    labs: Optional[List[LabItem]] = None


# ─── Sections ───────────────────────────────────────────────────────────


def _patient_name(db: Session, patient: Optional[Patient]) -> str:
    if not patient:
        return "Bemor"
    user = db.query(User).filter(User.id == patient.user_id).first()
    return safe_text(user, "full_name", "Bemor") if user else "Bemor"


def _today(db: Session, patient_id: int) -> TodaySection:
    today = clinic_today()
    tasks = (
        db.query(DailyTask)
        .filter(DailyTask.patient_id == patient_id, DailyTask.scheduled_date == today)
        .all()
    )
    return TodaySection(
        date=today,
        tasks=[
            TaskItem(
                id=t.id,
                exercise_name=t.exercise_name,
                prescribed_sets=t.prescribed_sets,
                prescribed_reps=t.prescribed_reps,
                prescribed_duration_minutes=t.prescribed_duration_minutes,
                is_completed=bool(t.is_completed),
            )
            for t in tasks
        ],
        completed=sum(1 for t in tasks if t.is_completed),
        total=len(tasks),
    )


def _progress(db: Session, patient_id: int) -> ProgressSection:
    points = db.query(PatientPoints).filter(PatientPoints.patient_id == patient_id).first()
    recent = (
        db.query(DailyTask)
        .filter(DailyTask.patient_id == patient_id)
        .order_by(DailyTask.scheduled_date.desc())
        .limit(_RECENT_DAYS)
        .all()
    )
    completed = sum(1 for t in recent if t.is_completed)
    return ProgressSection(
        current_streak=getattr(points, "current_streak", 0) or 0,
        total_points=getattr(points, "total_points", 0) or 0,
        level=getattr(points, "level", 1) or 1,
        completed=completed,
        total=len(recent),
        rate=round(completed / len(recent) * 100, 1) if recent else 0.0,
    )


def _alerts(db: Session, link: CaregiverLink, lang: str) -> List[AlertItem]:
    rows = (
        db.query(CaregiverAlert)
        .filter(CaregiverAlert.caregiver_link_id == link.id)
        .order_by(CaregiverAlert.created_at.desc())
        .limit(_ALERT_LIMIT)
        .all()
    )

    def _title(a: CaregiverAlert) -> str:
        # Same re-render `caregivers.get_caregiver_alerts` does: stored titles
        # are written in English as the durable fallback, so preferring them
        # would show a Russian reader an English card next to a correct one.
        resolved, _body = render(f"{a.alert_type}_caregiver", lang, None)
        if resolved and resolved != f"{a.alert_type}_caregiver":
            return resolved
        return a.title or ""

    return [
        AlertItem(
            id=a.id,
            alert_type=a.alert_type,
            severity=a.severity or "info",
            title=_title(a),
            message=a.message or "",
            created_at=a.created_at.isoformat() if a.created_at else "",
            read_at=a.read_at.isoformat() if a.read_at else None,
        )
        for a in rows
    ]


def _labs(db: Session, patient_id: int) -> List[LabItem]:
    """Current results only, values without the clinician's notes.

    `PatientLabResult.notes` is free text a doctor wrote for other clinicians.
    Sharing "test results" with a family member means the numbers and whether
    they are in range — the flag the patient toggled says nothing about
    handing over clinical commentary.
    """
    rows = (
        db.query(PatientLabResult)
        .filter(
            PatientLabResult.patient_id == patient_id,
            PatientLabResult.is_current == True,  # noqa: E712 (SQL boolean)
        )
        .order_by(PatientLabResult.created_at.desc())
        .limit(_LAB_LIMIT)
        .all()
    )
    return [
        LabItem(
            test_name=r.test_name,
            value=float(r.value),
            unit=r.unit,
            reference_min=float(r.reference_min) if r.reference_min is not None else None,
            reference_max=float(r.reference_max) if r.reference_max is not None else None,
            is_abnormal=r.is_abnormal,
            collected_at=r.collected_at.isoformat() if r.collected_at else None,
        )
        for r in rows
    ]


# ─── Endpoints ──────────────────────────────────────────────────────────


@router.get("/patients", response_model=ScopeListResponse)
def list_scope(
    current_user=Depends(require_caregiver_only()),
    db: Session = Depends(get_db),
):
    """Every patient who currently shares anything with this caregiver.

    Revoked links vanish from here the moment the patient removes access —
    `active_caregiver_link_filter` is the single definition of that, so this
    list and the per-patient gate below cannot disagree about who is in scope.
    A pending invitation is not in scope (`granted_caregiver_link_filter`).
    """
    user_id = get_user_id_as_int(current_user)
    links = (
        db.query(CaregiverLink)
        .filter(granted_caregiver_link_filter(caregiver_user_id=user_id))
        .order_by(CaregiverLink.created_at.asc())
        .all()
    )

    unread = dict(
        db.query(CaregiverAlert.caregiver_link_id, func.count(CaregiverAlert.id))
        .filter(
            CaregiverAlert.caregiver_link_id.in_([link.id for link in links] or [0]),
            CaregiverAlert.read_at.is_(None),
        )
        .group_by(CaregiverAlert.caregiver_link_id)
        .all()
    )

    out: List[ScopedPatient] = []
    for link in links:
        created = getattr(link, "created_at", None)
        out.append(
            ScopedPatient(
                patient_id=link.patient_id,
                name=_patient_name(db, link.patient),
                relation=link.relation_type,
                added_at=created.date() if created else None,
                permissions=permission_map(link),
                unread_alerts=int(unread.get(link.id, 0)),
            )
        )
    return ScopeListResponse(patients=out)


@router.get("/patients/{patient_id}", response_model=ScopedPatientDetail)
def get_scoped_patient(
    patient_id: int,
    current_user=Depends(require_caregiver_only()),
    db: Session = Depends(get_db),
):
    """Exactly what this patient has shared with this caregiver, and nothing else.

    One gate (`verify_caregiver_patient_access`) proves the link, then each
    section is included only if its own flag is set. The flags are read from
    the link that gate returned rather than re-queried, so a permission cannot
    change between the check and the read.
    """
    user_id = get_user_id_as_int(current_user)
    link = verify_caregiver_patient_access(
        caregiver_user_id=user_id,
        patient_id=patient_id,
        db=db,
    )
    granted = permission_map(link)

    return ScopedPatientDetail(
        patient_id=patient_id,
        name=_patient_name(db, link.patient),
        relation=link.relation_type,
        permissions=granted,
        today=_today(db, patient_id) if granted["exercises"] else None,
        progress=_progress(db, patient_id) if granted["progress"] else None,
        alerts=(_alerts(db, link, resolve_user_lang(db, user_id)) if granted["alerts"] else None),
        labs=_labs(db, patient_id) if granted["labs"] else None,
    )
