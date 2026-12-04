"""
Patient Notifications - Consolidated API Endpoint
=================================================
Single endpoint that returns all data needed for "Bildirishnomalar" screen.
Combines: notification counts, notification list with filtering.

Renders title/body in the patient's `preferred_language` via the template
registry. Legacy rows without `template_key` are surfaced with their
stored literal title/body. Chrome strings (count labels, relative time)
are NOT localized server-side — the dashboard handles them via i18n.
"""

from datetime import datetime, timezone, timedelta
from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session
from sqlalchemy import func
from typing import Optional, List, Dict, Any
from pydantic import BaseModel

from app.db.database import get_db
from app.schemas.responses import GenericEndpointResponse
from app.api.deps import require_patient, get_user_id_as_int, get_current_clinic_id
from app.models.notification import Notification
from app.services.notification_templates import render, resolve_user_lang
from app.services.push_tokens import clear_push_token, push_token_status, register_push_token

router = APIRouter(prefix="/patient", tags=["Patient App"])


# Ephemeral notifications carry a snapshot of "today" — body text contains
# the day's exercise/medication count. After 24h the snapshot is stale and
# misleading ("you have 14 exercises today" rendered three days later
# overstates the current plan). Hide these rows once they age out; the
# scheduler emits a fresh row at the next slot.
_EPHEMERAL_MAX_AGE = timedelta(hours=24)
_EPHEMERAL_TYPES = {
    "task_reminder",
    "medication_reminder",
    "adherence_nudge",
}


# Notification types that exist only for doctor inboxes (MDT collaboration,
# coalesced doctor digests, doctor-only outcome alerts). Filtered out of the
# patient endpoint regardless of how they ended up on the patient's user_id
# (legacy notify_patient=True branches, mis-routed events).
_DOCTOR_ONLY_TYPES = {
    "mdt_meeting",
    "mdt_meeting_created",
    "mdt_meeting_updated",
    "mdt_meeting_cancelled",
    "mdt_meeting_starting",
    "mdt_invitation",
    "mdt_note_added",
    "mdt_chat_message",
    "tier2_digest",
    "digest_morning",
    "digest_evening",
    "follow_up_reminder",
    "outcome_no_improvement",
    "documentation_incomplete",
    "adherence_alert",
    "adherence_critical",
    "medication_interaction",
    "clinical_deterioration",
    "vital_sign_alert",
    "clinical_stagnation",
    "adverse_event",
    "plan_pending_approval",
    "eb_update",
    "eb_urgent",
    "doctor_news",
    "doctor_clinical_case",
    "doctor_cme",
    "doctor_message",
    "patient_self_paused",
    "patient_self_resumed",
    "patient_plan_start_delayed",
}


# ============================================================================
# RESPONSE SCHEMAS
# ============================================================================


class CountCard(BaseModel):
    """Count payload — `label` left empty so the dashboard owns chrome."""

    count: int
    label: str = ""


class NotificationItem(BaseModel):
    id: int
    title: str
    message: str
    type: str
    template_key: Optional[str] = None
    template_params: Dict[str, Any] = {}
    icon: str
    is_read: bool
    is_important: bool
    created_at: str
    # Backend-authoritative tap target (§22.17) and surface. Both columns were
    # already populated at emission; the inbox simply never returned them, so
    # tapping a row had no route to open — the same defect as the push payload.
    deep_link: Optional[str] = None
    category: Optional[str] = None


class PatientNotificationsResponse(BaseModel):
    # Top stat cards — count only; dashboard supplies labels via i18n
    unread: CountCard
    important: CountCard
    read: CountCard

    # Notification list
    notifications: List[NotificationItem]

    # Pagination info
    total_count: int
    has_more: bool


# ============================================================================
# HELPER FUNCTIONS
# ============================================================================

# Patient rows that demand action — surfaced in the "Important" tab + count.
# Safety escalations, plan-state changes, and direct doctor messages. Routine
# reminders / content tips are intentionally excluded.
_IMPORTANT_TYPES = {
    "escalation_suggestion",
    "drug_interaction_warning",
    "emergency_alert",
    "patient_emergency",
    "abnormal_vital_alert",
    "severe_symptom_alert",
    "plan_delivered",
    "plan_revised",
    "plan_update",
    "doctor_message_to_patient",
}


def _get_notification_icon(notif_type: str) -> str:
    """Map a notification event_type to a semantic icon hint for the app."""
    icons = {
        "task_reminder": "bell",
        "adherence_nudge": "bell",
        "medication_reminder": "pill",
        "medication_added": "pill",
        "medication_changed": "pill",
        "medication_deactivated": "pill",
        "plan_delivered": "document",
        "plan_revised": "document",
        "plan_update": "document",
        "plan_expiring": "document",
        "doctor_message_to_patient": "chat",
        "teleconsult_booking_response": "calendar",
        "teleconsult_reminder_patient": "calendar",
        "doctor_assigned": "user",
        "doctor_unassigned": "user",
        "education_micro": "book",
        "nutrition_tip": "info",
        "fear_reassurance": "info",
        "contextual_tip": "info",
        "progress_achievement": "trophy",
        "escalation_suggestion": "alert",
        "drug_interaction_warning": "alert",
        "abnormal_vital_alert": "alert",
        "severe_symptom_alert": "alert",
        "emergency_alert": "alert",
        "patient_emergency": "alert",
    }
    return icons.get(notif_type, "bell")


def _is_important_notification(notif: Notification) -> bool:
    """Whether a row demands patient action (safety / plan change / message)."""
    return notif.notification_type in _IMPORTANT_TYPES


# ============================================================================
# MAIN ENDPOINT
# ============================================================================


@router.get("/notifications", response_model=PatientNotificationsResponse)
def get_patient_notifications(
    filter_type: Optional[str] = Query(None, description="Filter: unread, important, all"),
    limit: int = Query(20, description="Number of notifications to return"),
    offset: int = Query(0, description="Offset for pagination"),
    lang: Optional[str] = Query(None, description="Override patient language (en/ru/uz/uz-Cyrl)"),
    token_data=Depends(require_patient()),
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """
    Get all data for patient notifications screen in a single call.

    Query params:
    - filter_type: "unread", "important", or "all" (default all)
    - limit: Number of notifications to return (default 20)
    - offset: Offset for pagination (default 0)

    Returns:
    - Unread count
    - Important count
    - Read count
    - Notification list
    """
    user_id = get_user_id_as_int(token_data)

    # ===== Counts =====
    from sqlalchemy import or_, not_

    now_utc = datetime.now(timezone.utc)
    ephemeral_cutoff = now_utc - _EPHEMERAL_MAX_AGE
    # Hide ephemeral types older than the cutoff so a 3-day-old
    # "today's plan" row doesn't conflict with the current day's count.
    ephemeral_clause = or_(
        not_(Notification.notification_type.in_(_EPHEMERAL_TYPES)),
        Notification.created_at >= ephemeral_cutoff,
    )
    base_filter = (
        Notification.user_id == user_id,
        Notification.notification_type.notin_(_DOCTOR_ONLY_TYPES),
        ephemeral_clause,
    )
    unread_count = (
        db.query(func.count(Notification.id))
        .filter(
            *base_filter,
            Notification.read_at.is_(None),
        )
        .scalar()
        or 0
    )

    # Important = unread + action-demanding types (shared with the filter +
    # the per-row `is_important` flag so all three stay consistent).
    important_types = list(_IMPORTANT_TYPES)
    important_count = (
        db.query(func.count(Notification.id))
        .filter(
            *base_filter,
            Notification.read_at.is_(None),
            Notification.notification_type.in_(important_types),
        )
        .scalar()
        or 0
    )

    read_count = (
        db.query(func.count(Notification.id))
        .filter(
            *base_filter,
            Notification.read_at.isnot(None),
        )
        .scalar()
        or 0
    )

    # ===== Build query =====
    query = db.query(Notification).filter(*base_filter)

    if filter_type == "unread":
        query = query.filter(Notification.read_at.is_(None))
    elif filter_type == "important":
        query = query.filter(
            Notification.read_at.is_(None), Notification.notification_type.in_(important_types)
        )
    # else: all notifications

    total_count = query.count()

    notifications_db = (
        query.order_by(Notification.created_at.desc()).offset(offset).limit(limit).all()
    )

    # ===== Build response =====
    # Frontend sends ?lang= matching its current i18n locale. When absent we
    # fall back to the user's stored preferred_language (or 'uz').
    user_lang = resolve_user_lang(db, user_id, requested_lang=lang)

    notifications = []
    for n in notifications_db:
        template_key = getattr(n, "template_key", None)
        template_params = getattr(n, "template_params", None) or {}
        if template_key:
            rendered_title, rendered_body = render(
                template_key,
                user_lang,
                template_params,
                fallback_title=n.title or "",
                fallback_body=n.body or "",
            )
        else:
            rendered_title, rendered_body = n.title or "", n.body or ""

        from app.services.patient_education_authority import reviewed_notification_text
        pending = reviewed_notification_text(db, n, user_lang)
        if pending:
            rendered_title, rendered_body = pending
            template_key, template_params = None, {}
        notifications.append(
            NotificationItem(
                id=n.id,
                title=rendered_title,
                message=rendered_body,
                type=n.notification_type or "system",
                template_key=template_key,
                template_params=template_params,
                icon=_get_notification_icon(n.notification_type),
                is_read=n.read_at is not None,
                is_important=_is_important_notification(n),
                created_at=n.created_at.isoformat() if n.created_at else "",
                deep_link=None if pending else getattr(n, "deep_link", None),
                category=getattr(n, "category", None),
            )
        )

    return PatientNotificationsResponse(
        unread=CountCard(count=unread_count),
        important=CountCard(count=important_count),
        read=CountCard(count=read_count),
        notifications=notifications,
        total_count=total_count,
        has_more=offset + limit < total_count,
    )


class UnreadCountResponse(BaseModel):
    unread_count: int


@router.get("/notifications/unread-count", response_model=UnreadCountResponse)
def get_patient_unread_count(
    token_data=Depends(require_patient()),
    db: Session = Depends(get_db),
    clinic_id: int = Depends(get_current_clinic_id),
):
    """Single-COUNT unread badge feed for the header bell.

    Mirrors the list endpoint's visibility filters (doctor-only types hidden,
    stale ephemeral rows aged out) but runs one COUNT instead of the full
    list + 3 count cards the bell previously polled."""
    user_id = get_user_id_as_int(token_data)
    ephemeral_cutoff = datetime.now(timezone.utc) - _EPHEMERAL_MAX_AGE
    from sqlalchemy import or_, not_

    count = (
        db.query(func.count(Notification.id))
        .filter(
            Notification.user_id == user_id,
            Notification.notification_type.notin_(_DOCTOR_ONLY_TYPES),
            or_(
                not_(Notification.notification_type.in_(_EPHEMERAL_TYPES)),
                Notification.created_at >= ephemeral_cutoff,
            ),
            Notification.read_at.is_(None),
        )
        .scalar()
        or 0
    )
    return UnreadCountResponse(unread_count=int(count))


@router.post("/notifications/{notification_id}/read", response_model=GenericEndpointResponse)
def mark_notification_read(
    notification_id: int,
    token_data=Depends(require_patient()),
    db: Session = Depends(get_db),
):
    """Mark a single notification as read."""
    user_id = get_user_id_as_int(token_data)

    notification = (
        db.query(Notification)
        .filter(Notification.id == notification_id, Notification.user_id == user_id)
        .first()
    )

    if not notification:
        raise HTTPException(status_code=404, detail="Notification not found")

    if notification.read_at is None:
        notification.read_at = datetime.now(timezone.utc)
        notification.status = "read"
        db.commit()

    return {"status": "success", "notification_id": notification_id}


@router.post("/notifications/read-all", response_model=GenericEndpointResponse)
def mark_all_notifications_read(
    token_data=Depends(require_patient()),
    db: Session = Depends(get_db),
):
    """Mark all unread notifications for the patient as read.

    Also keeps ``status`` in sync with ``read_at`` so downstream queries
    that filter by status don't drift from the inbox view.
    """
    user_id = get_user_id_as_int(token_data)

    now = datetime.now(timezone.utc)
    updated = (
        db.query(Notification)
        .filter(Notification.user_id == user_id, Notification.read_at.is_(None))
        .update({"read_at": now, "status": "read"}, synchronize_session=False)
    )
    db.commit()

    return {
        "status": "success",
        "message": "All notifications marked as read",
        "updated": int(updated or 0),
    }


# ============================================================================
# PUSH DEVICE REGISTRATION
# ============================================================================
# Without these the mobile app has no way to hand us an FCM token, so every
# push for a mobile user is skipped with `no_push_token`. The generic
# /api/notifications/preferences writer lives on the full API only and is not
# mounted on the mobile service.


class PushDeviceIn(BaseModel):
    token: str
    platform: str = "fcm"


class PushDeviceStatus(BaseModel):
    push_token_linked: bool
    push_platform: Optional[str] = None


@router.post("/notifications/device", response_model=PushDeviceStatus)
def register_patient_push_device(
    payload: PushDeviceIn,
    token_data=Depends(require_patient()),
    db: Session = Depends(get_db),
):
    """Register this handset's push token.

    Call on every app start, not only at login: FCM rotates tokens on its own
    schedule and a stale one delivers nothing.
    """
    user_id = get_user_id_as_int(token_data)
    register_push_token(db, user_id, payload.token, payload.platform)
    linked, platform = push_token_status(db, user_id)
    return PushDeviceStatus(push_token_linked=linked, push_platform=platform)


@router.delete("/notifications/device", response_model=PushDeviceStatus)
def unregister_patient_push_device(
    token_data=Depends(require_patient()),
    db: Session = Depends(get_db),
):
    """Detach the token. Call on logout — otherwise the next user on this
    handset receives the previous user's notifications."""
    user_id = get_user_id_as_int(token_data)
    clear_push_token(db, user_id)
    return PushDeviceStatus(push_token_linked=False, push_platform=None)
