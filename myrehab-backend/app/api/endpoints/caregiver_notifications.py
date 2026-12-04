"""Caregiver Notifications API — consolidated alert stream for linked patient.

Caregivers receive notifications via the legacy `CaregiverAlert` table — the
unified `Notification` table writes are limited to the patient + doctor
recipients. This endpoint surfaces a caregiver's alert stream in the same
shape the doctor/patient pages consume so the dashboard renders a single
notification UI for every role.

A v2 migration will eventually backfill `CaregiverAlert` into `Notification`
(see Phase 10). Until then this endpoint reads directly from the legacy
table; the contract stays stable.
"""

from datetime import datetime, timezone
from typing import List, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.api.deps import get_user_id_as_int, require_role
from app.db.database import get_db
from app.models.caregiver import CaregiverAlert, caregiver_alert_filter
from app.models.user import User
from app.schemas.responses import GenericEndpointResponse

router = APIRouter(prefix="/caregiver", tags=["Caregiver App"])


# CaregiverAlert.severity uses {info, warning, urgent}. Map to the shared
# {critical, high, normal} pillar vocabulary the frontend already knows.
_SEVERITY_TO_PRIORITY = {
    "urgent": "critical",
    "warning": "high",
    "info": "normal",
}


class CountCard(BaseModel):
    count: int
    label: str = ""


class CaregiverNotificationItem(BaseModel):
    id: int
    title: str
    message: str
    type: str
    priority: str
    is_read: bool
    is_important: bool
    patient_id: Optional[int] = None
    created_at: str


class CaregiverNotificationsResponse(BaseModel):
    unread: CountCard
    read: CountCard
    important: CountCard
    notifications: List[CaregiverNotificationItem]
    total_count: int
    has_more: bool


def _is_important(priority: str) -> bool:
    return priority in ("critical", "high")


def _visible(db: Session, user_id: int):
    """Alert rows this caregiver may read.

    Was a plain "active links" id list. Shared now, because a revoked link
    still has to deliver the one row that says it was revoked — the notice
    the patient's Family access screen promises.
    """
    return caregiver_alert_filter(db, user_id, require_alerts_flag=False)


@router.get(
    "/notifications",
    response_model=CaregiverNotificationsResponse,
)
def get_caregiver_notifications(
    filter_type: Literal["all", "unread"] = Query("all"),
    limit: int = Query(20, ge=1, le=100),
    offset: int = Query(0, ge=0),
    current_user: User = Depends(require_role("caregiver")),
    db: Session = Depends(get_db),
):
    """Return the caregiver's alert stream + counts.

    Tenancy: results scoped to caregiver_links the calling user owns; a
    caregiver cannot see another caregiver's alerts even if they share a
    patient.
    """
    user_id = get_user_id_as_int(current_user)
    base_filter = [_visible(db, user_id)]

    unread_count = (
        db.query(func.count(CaregiverAlert.id))
        .filter(
            *base_filter,
            CaregiverAlert.read_at.is_(None),
        )
        .scalar()
        or 0
    )
    read_count = (
        db.query(func.count(CaregiverAlert.id))
        .filter(
            *base_filter,
            CaregiverAlert.read_at.isnot(None),
        )
        .scalar()
        or 0
    )
    important_count = (
        db.query(func.count(CaregiverAlert.id))
        .filter(
            *base_filter,
            CaregiverAlert.read_at.is_(None),
            CaregiverAlert.severity.in_(("urgent", "warning")),
        )
        .scalar()
        or 0
    )

    query = db.query(CaregiverAlert).filter(*base_filter)
    if filter_type == "unread":
        query = query.filter(CaregiverAlert.read_at.is_(None))

    total_count = query.count()
    rows = query.order_by(CaregiverAlert.created_at.desc()).offset(offset).limit(limit).all()

    items: List[CaregiverNotificationItem] = []
    for a in rows:
        priority = _SEVERITY_TO_PRIORITY.get(a.severity, "normal")
        items.append(
            CaregiverNotificationItem(
                id=a.id,
                title=a.title or "",
                message=a.message or "",
                type=a.alert_type or "alert",
                priority=priority,
                is_read=a.read_at is not None,
                is_important=_is_important(priority),
                patient_id=a.patient_id,
                created_at=a.created_at.isoformat() if a.created_at else "",
            )
        )

    return CaregiverNotificationsResponse(
        unread=CountCard(count=unread_count),
        read=CountCard(count=read_count),
        important=CountCard(count=important_count),
        notifications=items,
        total_count=total_count,
        has_more=offset + limit < total_count,
    )


@router.post(
    "/notifications/read-all",
    response_model=GenericEndpointResponse,
)
def mark_all_caregiver_notifications_read(
    current_user: User = Depends(require_role("caregiver")),
    db: Session = Depends(get_db),
):
    user_id = get_user_id_as_int(current_user)
    now = datetime.now(timezone.utc)
    # `synchronize_session=False` cannot evaluate an OR clause in Python, and
    # does not need to: nothing in this request reads the rows back.
    updated = (
        db.query(CaregiverAlert)
        .filter(
            _visible(db, user_id),
            CaregiverAlert.read_at.is_(None),
        )
        .update({"read_at": now}, synchronize_session=False)
    )
    db.commit()

    return {
        "status": "success",
        "message": "All notifications marked as read",
        "updated": int(updated or 0),
    }


@router.post(
    "/notifications/{alert_id}/read",
    response_model=GenericEndpointResponse,
)
def mark_caregiver_notification_read(
    alert_id: int,
    current_user: User = Depends(require_role("caregiver")),
    db: Session = Depends(get_db),
):
    user_id = get_user_id_as_int(current_user)
    alert = (
        db.query(CaregiverAlert)
        .filter(
            CaregiverAlert.id == alert_id,
            _visible(db, user_id),
        )
        .first()
    )
    if not alert:
        raise HTTPException(status_code=404, detail="Notification not found")

    if alert.read_at is None:
        alert.read_at = datetime.now(timezone.utc)
        db.commit()

    return {"status": "success", "notification_id": alert_id}
