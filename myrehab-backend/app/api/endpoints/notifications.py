"""
Notifications Endpoints
=======================
Generic notification surface for any authenticated role. Notifications are
scoped by ``user_id`` (not by clinic), since a single user can belong to
multiple clinics and still wants a coherent personal inbox.

Endpoints:
  GET    /preferences          — notification channel preferences
  PUT    /preferences          — update preferences
  POST   /preferences          — Flutter-compatible alias for PUT
  GET    /                     — list notifications (paginated, filterable)
  POST   /{id}/read            — mark single notification as read
  POST   /mark-all-read        — bulk mark unread -> read
  DELETE /{id}                 — soft-archive a notification
  GET    /unread-count         — badge count

Consistency note: ``read_at`` and ``status`` are kept in sync. Older rows
created before the status column existed may have ``status='pending'``
while ``read_at`` is set — the list handler treats ``read_at`` as the
source of truth for the ``read`` boolean, and the mark-read writes both
columns so new rows stay consistent.
"""

from datetime import datetime, timezone
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy.orm import Session
from typing import List, Literal, Optional
from pydantic import BaseModel

from app.db.database import get_db
from app.api.deps import get_current_user
from app.models.notification import Notification, NotificationPreference
from app.core.messages import get_message, MessageKey

from app.schemas.responses import (
    UnreadCountResponse,
    MarkReadResponse,
    StatusResponse,
)


router = APIRouter()


# =============================================================================
# SCHEMAS
# =============================================================================


class NotificationPrefsUpdate(BaseModel):
    push_enabled: Optional[bool] = None
    task_reminders: Optional[bool] = None
    doctor_messages: Optional[bool] = None
    push_token: Optional[str] = None
    push_platform: Optional[str] = None
    tier1_enabled: Optional[bool] = None
    tier2_enabled: Optional[bool] = None
    tier3_enabled: Optional[bool] = None
    tier4_enabled: Optional[bool] = None
    digest_morning_time: Optional[str] = None
    digest_evening_time: Optional[str] = None
    mute_news: Optional[bool] = None
    mute_clinical_cases: Optional[bool] = None
    mute_eb_digest: Optional[bool] = None
    mute_documentation: Optional[bool] = None
    mute_expiration: Optional[bool] = None
    quiet_hours_start: Optional[str] = None
    quiet_hours_end: Optional[str] = None
    # v1113: suspends the quiet window for tonight without clearing the times.
    on_call: Optional[bool] = None
    exercise_reminder_time_1: Optional[str] = None
    exercise_reminder_time_2: Optional[str] = None
    # v2 channel + bundling controls (v977 migration)
    push_web: Optional[bool] = None
    push_mobile: Optional[bool] = None
    bundle_per_patient: Optional[bool] = None
    daily_push_cap: Optional[int] = None


class NotificationPrefsResponse(BaseModel):
    push_enabled: bool
    task_reminders: bool
    doctor_messages: bool
    push_token_linked: bool
    push_platform: Optional[str] = None
    tier1_enabled: bool
    tier2_enabled: bool
    tier3_enabled: bool
    tier4_enabled: bool
    digest_morning_time: Optional[str] = None
    digest_evening_time: Optional[str] = None
    mute_news: bool
    mute_clinical_cases: bool
    mute_eb_digest: bool
    mute_documentation: bool
    mute_expiration: bool
    quiet_hours_start: Optional[str] = None
    quiet_hours_end: Optional[str] = None
    on_call: bool = False
    exercise_reminder_time_1: Optional[str] = None
    exercise_reminder_time_2: Optional[str] = None
    push_web: bool = True
    push_mobile: bool = True
    bundle_per_patient: bool = True
    daily_push_cap: int = 15


class NotificationItemOut(BaseModel):
    id: int
    title: str
    body: str
    type: str
    priority: str
    reference_type: Optional[str] = None
    reference_id: Optional[int] = None
    read: bool
    read_at: Optional[datetime] = None
    created_at: Optional[datetime] = None


class NotificationsPageResponse(BaseModel):
    total: int
    limit: int
    offset: int
    unread_count: int
    items: List[NotificationItemOut]


class MarkAllReadResponse(BaseModel):
    status: str
    updated: int


# =============================================================================
# HELPERS
# =============================================================================


def _user_id(current_user) -> int:
    return int(current_user.id if not isinstance(current_user, dict) else current_user["id"])


def _serialize(n: Notification, db=None, lang: Optional[str] = None, names=None) -> NotificationItemOut:
    from app.services.notification_reading import reader_text
    from app.services.patient_education_authority import reviewed_notification_text
    pending = reviewed_notification_text(db, n, lang) if lang else reviewed_notification_text(db, n)
    title, body = pending if pending else reader_text(n, lang, names)
    return NotificationItemOut(
        id=n.id,
        title=title,
        body=body,
        type=n.notification_type or "system",
        priority=n.priority or "normal",
        reference_type=None if pending else n.reference_type,
        reference_id=None if pending else n.reference_id,
        read=n.read_at is not None,
        read_at=n.read_at,
        created_at=n.created_at,
    )


# =============================================================================
# PREFERENCES
# =============================================================================


@router.get("/preferences", response_model=NotificationPrefsResponse)
def get_notification_preferences(
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user),
):
    user_id = _user_id(current_user)
    prefs = (
        db.query(NotificationPreference).filter(NotificationPreference.user_id == user_id).first()
    )

    if not prefs:
        prefs = NotificationPreference(user_id=user_id)
        db.add(prefs)
        db.commit()
        db.refresh(prefs)

    def _fmt_time(value) -> Optional[str]:
        return value.strftime("%H:%M") if value else None

    return NotificationPrefsResponse(
        push_enabled=prefs.push_enabled,
        task_reminders=prefs.task_reminders,
        doctor_messages=prefs.doctor_messages,
        push_token_linked=bool(prefs.push_token),
        push_platform=prefs.push_platform,
        tier1_enabled=prefs.tier1_enabled,
        tier2_enabled=prefs.tier2_enabled,
        tier3_enabled=prefs.tier3_enabled,
        tier4_enabled=prefs.tier4_enabled,
        digest_morning_time=_fmt_time(prefs.digest_morning_time),
        digest_evening_time=_fmt_time(prefs.digest_evening_time),
        mute_news=prefs.mute_news,
        mute_clinical_cases=prefs.mute_clinical_cases,
        mute_eb_digest=prefs.mute_eb_digest,
        mute_documentation=prefs.mute_documentation,
        mute_expiration=prefs.mute_expiration,
        quiet_hours_start=_fmt_time(prefs.quiet_hours_start),
        quiet_hours_end=_fmt_time(prefs.quiet_hours_end),
        on_call=bool(getattr(prefs, "on_call", False)),
        exercise_reminder_time_1=_fmt_time(getattr(prefs, "exercise_reminder_time_1", None)),
        exercise_reminder_time_2=_fmt_time(getattr(prefs, "exercise_reminder_time_2", None)),
        push_web=getattr(prefs, "push_web", True),
        push_mobile=getattr(prefs, "push_mobile", True),
        bundle_per_patient=getattr(prefs, "bundle_per_patient", True),
        daily_push_cap=getattr(prefs, "daily_push_cap", 15),
    )


@router.put("/preferences", response_model=StatusResponse)
def update_notification_preferences(
    data: NotificationPrefsUpdate,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user),
):
    user_id = _user_id(current_user)
    prefs = (
        db.query(NotificationPreference).filter(NotificationPreference.user_id == user_id).first()
    )

    if not prefs:
        prefs = NotificationPreference(user_id=user_id)
        db.add(prefs)

    TIME_FIELDS = {
        "digest_morning_time",
        "digest_evening_time",
        "quiet_hours_start",
        "quiet_hours_end",
        "exercise_reminder_time_1",
        "exercise_reminder_time_2",
    }
    for field, value in data.model_dump(exclude_unset=True).items():
        if field in TIME_FIELDS and isinstance(value, str) and value:
            from datetime import time as _time

            try:
                hh, mm = value.split(":")[:2]
                value = _time(int(hh), int(mm))
            except (ValueError, IndexError):
                raise HTTPException(
                    status_code=422, detail=f"Invalid time format for {field}; expected HH:MM"
                )
        setattr(prefs, field, value)

    db.commit()
    db.refresh(prefs)
    return {"status": "updated"}


@router.post("/preferences", response_model=StatusResponse)
def update_notification_preferences_post(
    data: NotificationPrefsUpdate,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user),
):
    """Flutter-compatible POST alias for PUT /preferences."""
    return update_notification_preferences(data, db, current_user)


# =============================================================================
# LIST & DETAIL
# =============================================================================


@router.get("/", response_model=NotificationsPageResponse)
def get_notifications(
    request: Request,
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    unread_only: bool = Query(False),
    type: Optional[str] = Query(None, description="Filter by notification_type"),
    priority: Optional[Literal["critical", "high", "normal"]] = Query(
        None, description="Filter by stored priority: critical|high|normal"
    ),
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user),
):
    """List notifications for the authenticated user.

    Always returns a paginated envelope with the unread badge count so the
    frontend can render both the list and the tab badge from one call.
    """
    user_id = _user_id(current_user)
    base = db.query(Notification).filter(Notification.user_id == user_id)

    if unread_only:
        base = base.filter(Notification.read_at.is_(None))
    if type:
        base = base.filter(Notification.notification_type == type)
    if priority:
        base = base.filter(Notification.priority == priority)

    unread_count = (
        db.query(Notification)
        .filter(Notification.user_id == user_id, Notification.read_at.is_(None))
        .count()
    )
    total = base.count()
    rows = base.order_by(Notification.created_at.desc()).offset(offset).limit(limit).all()
    from app.services.notification_reading import patient_names, reader_language
    lang = reader_language(db, user_id, request.headers.get("accept-language"))
    names = patient_names(db)
    return {
        "total": total,
        "limit": limit,
        "offset": offset,
        "unread_count": unread_count,
        "items": [_serialize(n, db, lang, names) for n in rows],
    }


@router.post("/{notification_id}/read", response_model=MarkReadResponse)
def mark_notification_read(
    notification_id: int,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user),
):
    """Mark a single notification as read.

    Idempotent: re-calling on an already-read notification is a no-op but
    still returns success so mobile clients can retry freely.
    """
    user_id = _user_id(current_user)
    notif = (
        db.query(Notification)
        .filter(
            Notification.id == notification_id,
            Notification.user_id == user_id,
        )
        .first()
    )

    if not notif:
        raise HTTPException(status_code=404, detail=get_message(MessageKey.NOTIFICATION_NOT_FOUND))

    if notif.read_at is None:
        notif.read_at = datetime.now(timezone.utc)
        notif.status = "read"
        db.commit()
    return {"status": "marked_read", "notification_id": notification_id}


@router.post("/mark-all-read", response_model=MarkAllReadResponse)
def mark_all_notifications_read(
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user),
):
    """Bulk mark every unread notification for the caller as read."""
    user_id = _user_id(current_user)
    now = datetime.now(timezone.utc)
    updated = (
        db.query(Notification)
        .filter(
            Notification.user_id == user_id,
            Notification.read_at.is_(None),
        )
        .update({"read_at": now, "status": "read"}, synchronize_session=False)
    )
    db.commit()
    return {"status": "marked_all_read", "updated": int(updated or 0)}


@router.delete("/{notification_id}", response_model=StatusResponse)
def delete_notification(
    notification_id: int,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user),
):
    """Soft-archive a notification.

    We set ``status='archived'`` (and mark read_at if still unread) so the
    row stays for audit/analytics but disappears from the inbox on next
    list call. Physical delete is intentionally avoided for HIPAA audit.
    """
    user_id = _user_id(current_user)
    notif = (
        db.query(Notification)
        .filter(
            Notification.id == notification_id,
            Notification.user_id == user_id,
        )
        .first()
    )
    if not notif:
        raise HTTPException(status_code=404, detail=get_message(MessageKey.NOTIFICATION_NOT_FOUND))

    now = datetime.now(timezone.utc)
    notif.status = "archived"
    if notif.read_at is None:
        notif.read_at = now
    db.commit()
    return {"status": "archived"}


@router.get("/unread-count", response_model=UnreadCountResponse)
def get_unread_count(
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user),
):
    """Badge count of unread notifications for the caller."""
    user_id = _user_id(current_user)
    count = (
        db.query(Notification)
        .filter(
            Notification.user_id == user_id,
            Notification.read_at.is_(None),
        )
        .count()
    )
    return {"unread_count": count}
