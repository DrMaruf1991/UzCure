"""Doctor Notifications API — patient-parity shape with priority pillars.

Single endpoint that returns everything the doctor inbox screen needs:
counts grouped by priority (critical / high / normal) + the paginated
notification list. Mirrors the patient endpoint's contract so the dashboard
can share rendering primitives.

Translation: title/body re-render in the doctor's `preferred_language`
via the template registry. Legacy rows without `template_key` surface
their stored literal title/body (no silent fallback to English when the
caller actually wrote UZ).

Bundling: opt-in `?group_by=patient` collapses 3+ unread doctor
notifications about the same patient inside a 1-hour window into a single
synthetic row. Single-event streams pass through untouched so the inbox
never hides individual signals.
"""

from datetime import datetime, timezone
from typing import Any, Dict, List, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import and_, func, or_
from sqlalchemy.orm import Session

from app.api.deps import get_current_clinic_id, get_user_id_as_int, require_roles
from app.core.db_thread import db_in_thread
from app.core.messages import get_message, MessageKey
from app.db.database import get_db
from app.models.notification import Notification
from app.models.user import User
from app.schemas.responses import GenericEndpointResponse
from app.services.notification_bundler import bundle_by_patient
from app.services.notification_surfaces import (
    DOCTOR_SURFACES,
    actionability_for_event,
    event_types_for_surface,
    surface_for_event,
)
from app.services.notification_templates import render, resolve_user_lang
from app.services.push_tokens import clear_push_token, push_token_status, register_push_token
from app.services import alert_compat as ac

router = APIRouter(prefix="/doctor", tags=["Doctor App"])


# Doctor inbox never surfaces patient-targeted reminders, even if a row
# accidentally landed on a doctor's user_id. Mirrors the patient endpoint's
# _DOCTOR_ONLY_TYPES filter in reverse.
_PATIENT_ONLY_TYPES = {
    "task_reminder",
    "task_reminder_with_count",
    "resume_reminder",
    "medication_reminder",
    "adherence_nudge",
    "education_micro",
    "motivation_fact",
    "nutrition_tip",
    "fear_reassurance",
    "progress_achievement",
    "plan_expiring",
    "plan_delivered",
    "plan_revised",
    "plan_update",
    "plan_updated_patient",
    "plan_reviewed",
    "drug_interaction_warning",
    "medication_added",
    "medication_changed",
    "medication_deactivated",
    "teleconsult_reminder_patient",
    "teleconsult_booking_response",
    "doctor_message_to_patient",
    "doctor_assigned",
    "contextual_tip",
    "emergency_alert",
    "escalation_needed",
    "escalation_suggestion",
    "mdt_meeting_cancelled_patient",
    "adverse_event_acknowledged",
    "general",
}

_VALID_PRIORITIES = ("critical", "high", "normal")
_IMPORTANT_PRIORITIES = ("critical", "high")


# ════════════════════════════════════════════════════════════════════════
# RESPONSE SCHEMAS
# ════════════════════════════════════════════════════════════════════════


class CountCard(BaseModel):
    count: int
    label: str = ""


class NotificationItem(BaseModel):
    id: Optional[int] = None
    title: str
    message: str
    type: str
    priority: str
    template_key: Optional[str] = None
    template_params: Dict[str, Any] = Field(default_factory=dict)
    is_read: bool
    is_important: bool
    is_bundle: bool = False
    bundle_members: List[int] = Field(default_factory=list)
    patient_id: Optional[int] = None
    created_at: str
    # §18.2 / §18.3 — which queue this belongs to, whether it demands an
    # action, and where its CTA lands. All resolved server-side: the frontend
    # must not infer urgency or destination from colour or reference pairs.
    category: Optional[str] = None
    actionability: Optional[str] = None
    deep_link: Optional[str] = None


class TrailEntry(BaseModel):
    """One thing that already happened to this alert, system or human."""

    at: str
    actor: str  # "system" or a person's name
    action: str
    detail: Optional[str] = None


class DoctorNotificationDetail(NotificationItem):
    """One alert, opened.

    The list endpoint answers "what is waiting"; this answers "what has
    already been done about it", which is the question a doctor asks BEFORE
    acting. Without it the only honest answer the app could give was silence,
    and a doctor who cannot see that a session was already blocked and the
    nurse already notified will either duplicate the action or hesitate over
    one that is already handled.

    Every entry is a stored fact — a workflow timestamp, an escalation row, or
    a recorded `DoctorAction`. Nothing here is inferred or narrated.
    """

    patient_name: Optional[str] = None
    reason: Optional[str] = None
    acknowledged_at: Optional[str] = None
    resolved_at: Optional[str] = None
    escalated_at: Optional[str] = None
    escalation_deadline_at: Optional[str] = None
    escalation_level: int = 0
    progression_locked: bool = False
    trail: List[TrailEntry] = Field(default_factory=list)


class DoctorNotificationsResponse(BaseModel):
    # Priority pillars (frontend renders 3 filter pills).
    critical: CountCard
    high: CountCard
    normal: CountCard
    # Status counters (frontend renders All/Unread tabs).
    unread: CountCard
    read: CountCard
    # Important = critical + high unread (matches the patient endpoint
    # contract so the bell badge logic is shared).
    important: CountCard
    # §18.2 surfaces: unread count per named queue. Priority answers "how
    # loud"; this answers "which queue", and they are not the same question —
    # an unread MyHub item and an unread critical alert can share a priority
    # but must never share a surface.
    surfaces: Dict[str, int] = Field(default_factory=dict)

    notifications: List[NotificationItem]

    total_count: int
    has_more: bool


# ════════════════════════════════════════════════════════════════════════
# HELPERS
# ════════════════════════════════════════════════════════════════════════


def _is_important(priority: Optional[str]) -> bool:
    return (priority or "normal").lower() in _IMPORTANT_PRIORITIES


def _surface_filter(surface: str):
    """Match rows on a §18.2 surface, by stored category OR by event type.

    Both arms are needed. `category` is authoritative for rows written from
    v1096 onward; the event-type arm keeps pre-v1096 history (category NULL)
    in its correct queue, which matters because the doctor inbox is the
    audit trail a clinician scrolls back through.
    """
    event_types = event_types_for_surface(surface)
    clauses = [Notification.category == surface]
    if event_types:
        clauses.append(
            and_(
                Notification.category.is_(None),
                Notification.notification_type.in_(event_types),
            )
        )
    return or_(*clauses)


def _row_category(n: Notification) -> Optional[str]:
    """Stored surface, or the taxonomy's answer for a pre-v1096 row."""
    return getattr(n, "category", None) or surface_for_event(n.notification_type)


def _row_actionability(n: Notification) -> Optional[str]:
    return getattr(n, "actionability", None) or actionability_for_event(n.notification_type)


def _patient_id_param(params: Optional[Dict[str, Any]]) -> Optional[int]:
    if not params:
        return None
    pid = params.get("patient_id")
    if isinstance(pid, int):
        return pid
    if isinstance(pid, str) and pid.isdigit():
        return int(pid)
    return None


def _render_item_strings(n: Notification, lang: str) -> tuple[str, str]:
    template_key = getattr(n, "template_key", None)
    template_params = getattr(n, "template_params", None) or {}
    if template_key:
        return render(
            template_key,
            lang,
            template_params,
            fallback_title=n.title or "",
            fallback_body=n.body or "",
        )
    return n.title or "", n.body or ""


def _bundle_summary(items: List[Any], lang: str) -> str:
    """Build a short body line for a per-patient bundle.

    Lists up to 3 distinct event types with counts; remaining events fold
    into a "+N more" tail so the bell stays readable.
    """
    from collections import Counter

    types = Counter(i.notification_type or "event" for i in items)
    top = types.most_common(3)
    parts = [f"{count}× {label}" for label, count in top]
    extra = sum(c for _, c in types.most_common()[3:])
    if extra:
        parts.append(f"+{extra}")
    return ", ".join(parts)


# ════════════════════════════════════════════════════════════════════════
# MAIN ENDPOINT
# ════════════════════════════════════════════════════════════════════════


@router.get("/notifications", response_model=DoctorNotificationsResponse)
def get_doctor_notifications(
    filter_type: Literal["all", "unread", "important"] = Query("all"),
    priority: Optional[Literal["critical", "high", "normal"]] = Query(
        None, description="Restrict to a single priority pillar"
    ),
    notification_type: Optional[str] = Query(
        None,
        description="Restrict to a single event_type (e.g. medication_interaction)",
    ),
    surface: Optional[
        Literal[
            "critical",
            "needs_action",
            "review",
            "messages",
            "mdt",
            "myhub",
            "financial",
            "system",
        ]
    ] = Query(
        None,
        description=(
            "Restrict to one §18.2 notification surface. Matches rows whose "
            "stored `category` is this surface OR whose event_type maps to it, "
            "so history written before v1096 (category NULL) stays in the "
            "correct queue instead of falling into an uncategorised bucket."
        ),
    ),
    exclude_legacy: bool = Query(
        True,
        description="Hide rows backfilled from the legacy `alerts` table (default). "
        "Pass `false` to include them — only useful for audit/history views.",
    ),
    limit: int = Query(20, ge=1, le=100),
    offset: int = Query(0, ge=0),
    lang: Optional[str] = Query(None, description="Override doctor language (en/ru/uz/uz-Cyrl)"),
    group_by: Optional[Literal["patient"]] = Query(
        None,
        description="Collapse multi-event streams per patient",
    ),
    current_user: User = Depends(require_roles(["doctor", "admin", "clinic_admin"])),
    db: Session = Depends(get_db),
    _clinic_id: int = Depends(get_current_clinic_id),
):
    """Aggregated inbox for the doctor bell + page.

    Pagination semantics match the patient endpoint: `offset + limit <
    total_count → has_more=True`. Counts are computed across the full
    inbox so the filter pills stay stable when the user paginates.
    """
    user_id = get_user_id_as_int(current_user)

    base_filter = [
        Notification.user_id == user_id,
        Notification.notification_type.notin_(_PATIENT_ONLY_TYPES),
    ]
    if exclude_legacy:
        # Rows imported by the v979/v980 backfill are hidden by default so a
        # doctor inbox stays focused on live events; opt-in
        # `exclude_legacy=false` surfaces them again. Identified by the marker
        # the migration wrote, not by reference_type, which live alerts share.
        base_filter.append(ac.not_migration_backfill())

    # Priority pillars scope to the active filter so the pill counts always
    # match what the doctor will see in the list. Pinning to "total per
    # priority" produced "Kritik 3" alongside an empty list when the user
    # opened Unread+Critical and every critical row was already read.
    priority_base_filter = list(base_filter)
    if filter_type == "unread":
        priority_base_filter.append(Notification.read_at.is_(None))
    elif filter_type == "important":
        priority_base_filter.append(Notification.read_at.is_(None))
        priority_base_filter.append(Notification.priority.in_(_IMPORTANT_PRIORITIES))

    def _count_by_priority(prio: str) -> int:
        return (
            db.query(func.count(Notification.id))
            .filter(
                *priority_base_filter,
                Notification.priority == prio,
            )
            .scalar()
            or 0
        )

    critical_count = _count_by_priority("critical")
    high_count = _count_by_priority("high")
    normal_count = _count_by_priority("normal")
    # Status counters always reflect the global inbox so the top tabs are
    # stable while the doctor flips between priority pills.
    unread_count = (
        db.query(func.count(Notification.id))
        .filter(
            *base_filter,
            Notification.read_at.is_(None),
        )
        .scalar()
        or 0
    )
    important_count = (
        db.query(func.count(Notification.id))
        .filter(
            *base_filter,
            Notification.read_at.is_(None),
            Notification.priority.in_(_IMPORTANT_PRIORITIES),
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

    # §18.2 surface counts — UNREAD only, because the surfaces exist to answer
    # "where is there work waiting", not "what happened historically".
    surface_counts = {
        name: (
            db.query(func.count(Notification.id))
            .filter(
                *base_filter,
                Notification.read_at.is_(None),
                _surface_filter(name),
            )
            .scalar()
            or 0
        )
        for name in DOCTOR_SURFACES
    }

    # Build query with filter + priority restrictions.
    query = db.query(Notification).filter(*base_filter)
    if filter_type == "unread":
        query = query.filter(Notification.read_at.is_(None))
    elif filter_type == "important":
        query = query.filter(
            Notification.read_at.is_(None),
            Notification.priority.in_(_IMPORTANT_PRIORITIES),
        )
    if priority:
        query = query.filter(Notification.priority == priority)
    if notification_type:
        query = query.filter(Notification.notification_type == notification_type)
    if surface:
        query = query.filter(_surface_filter(surface))

    total_count = query.count()
    rows = query.order_by(Notification.created_at.desc()).offset(offset).limit(limit).all()

    user_lang = resolve_user_lang(db, user_id, requested_lang=lang)

    # Optional per-patient bundling for the bell preview. Page view sends
    # group_by=None so individual rows show.
    items: List[NotificationItem]
    if group_by == "patient":
        bundled = bundle_by_patient(
            rows,
            bundle_summary_fn=lambda its: _bundle_summary(its, user_lang),
        )
        items = []
        for b in bundled:
            if b.is_bundle:
                bundle_title, bundle_body = render(
                    "per_patient_bundle",
                    user_lang,
                    b.template_params,
                    fallback_title="",
                    fallback_body=b.body,
                )
                items.append(
                    NotificationItem(
                        id=None,
                        title=bundle_title,
                        message=bundle_body,
                        type="bundle",
                        priority=b.priority,
                        template_key="per_patient_bundle",
                        template_params=b.template_params or {},
                        is_read=b.is_read,
                        is_important=_is_important(b.priority),
                        is_bundle=True,
                        bundle_members=b.members,
                        patient_id=b.patient_id,
                        created_at=b.created_at.isoformat() if b.created_at else "",
                    )
                )
            else:
                # Bundler echoes single rows back; re-render in lang so the
                # body matches the doctor's locale (bundler did not render).
                src = next((r for r in rows if r.id == b.single_id), None)
                if not src:
                    continue
                title, body = _render_item_strings(src, user_lang)
                items.append(
                    NotificationItem(
                        id=src.id,
                        title=title,
                        message=body,
                        type=src.notification_type or "system",
                        priority=src.priority or "normal",
                        template_key=src.template_key,
                        template_params=src.template_params or {},
                        is_read=src.read_at is not None,
                        is_important=_is_important(src.priority),
                        is_bundle=False,
                        bundle_members=[src.id],
                        patient_id=_patient_id_param(src.template_params),
                        created_at=src.created_at.isoformat() if src.created_at else "",
                        category=_row_category(src),
                        actionability=_row_actionability(src),
                        deep_link=src.deep_link,
                    )
                )
    else:
        items = []
        for n in rows:
            title, body = _render_item_strings(n, user_lang)
            items.append(
                NotificationItem(
                    id=n.id,
                    title=title,
                    message=body,
                    type=n.notification_type or "system",
                    priority=n.priority or "normal",
                    template_key=n.template_key,
                    template_params=n.template_params or {},
                    is_read=n.read_at is not None,
                    is_important=_is_important(n.priority),
                    is_bundle=False,
                    bundle_members=[n.id],
                    patient_id=_patient_id_param(n.template_params),
                    created_at=n.created_at.isoformat() if n.created_at else "",
                    category=_row_category(n),
                    actionability=_row_actionability(n),
                    deep_link=n.deep_link,
                )
            )

    return DoctorNotificationsResponse(
        critical=CountCard(count=critical_count),
        high=CountCard(count=high_count),
        normal=CountCard(count=normal_count),
        unread=CountCard(count=unread_count),
        read=CountCard(count=read_count),
        important=CountCard(count=important_count),
        surfaces=surface_counts,
        notifications=items,
        total_count=total_count,
        has_more=offset + limit < total_count,
    )


# Static paths declared BEFORE `/{notification_id}/read` so FastAPI
# doesn't try to parse "bundle" / "read-all" as an int notification id.
@router.post(
    "/notifications/bundle/read",
    response_model=GenericEndpointResponse,
)
def mark_bundle_read(
    payload: Dict[str, Any],
    current_user: User = Depends(require_roles(["doctor", "admin", "clinic_admin"])),
    db: Session = Depends(get_db),
):
    """Mark every member of a bundle as read in one call.

    Frontend opens a bundle popover and immediately fans out a batch read
    so the badge clears in a single round trip. Members are scoped to
    `user_id` server-side so a doctor cannot mark another doctor's rows.
    """
    user_id = get_user_id_as_int(current_user)
    members = payload.get("members") if isinstance(payload, dict) else None
    if not isinstance(members, list) or not members:
        raise HTTPException(
            status_code=422, detail=get_message(MessageKey.NOTIFICATION_MEMBERS_REQUIRED)
        )
    member_ids = [int(m) for m in members if isinstance(m, (int, str)) and str(m).isdigit()]

    now = datetime.now(timezone.utc)
    updated = (
        db.query(Notification)
        .filter(
            Notification.id.in_(member_ids),
            Notification.user_id == user_id,
            Notification.read_at.is_(None),
        )
        .update({"read_at": now, "status": "read"}, synchronize_session=False)
    )
    db.commit()

    return {
        "status": "success",
        "message": "Bundle marked as read",
        "updated": int(updated or 0),
    }


@router.post(
    "/notifications/read-all",
    response_model=GenericEndpointResponse,
)
def mark_all_doctor_notifications_read(
    current_user: User = Depends(require_roles(["doctor", "admin", "clinic_admin"])),
    db: Session = Depends(get_db),
):
    user_id = get_user_id_as_int(current_user)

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

    return {
        "status": "success",
        "message": "All notifications marked as read",
        "updated": int(updated or 0),
    }


@router.post(
    "/notifications/{notification_id}/acknowledge",
    response_model=GenericEndpointResponse,
)
def acknowledge_doctor_notification(
    notification_id: int,
    current_user: User = Depends(require_roles(["doctor", "admin", "clinic_admin"])),
    db: Session = Depends(get_db),
):
    """Acknowledge a clinical notification — §18.9 "delivered -> acknowledged".

    `Notification.acknowledged_at` has existed since v978 and NO CODE PATH IN
    THIS REPOSITORY EVER WROTE IT. That is why the escalation loop was open:
    the sweeper needs a signal meaning "a clinician has seen this and owns
    it", and reading is not that signal — a notification can be marked read
    by a bell badge clearing itself.

    Acknowledging is deliberately NOT resolving. Ack says "I have this";
    resolve says "the clinical event is closed". Collapsing them would force
    a doctor to either lie about the clinical state or leave the escalation
    clock running while they work the case.

    Idempotent: re-acknowledging keeps the FIRST timestamp, because
    time-to-acknowledgement (§18.12) must measure the first response, not the
    most recent tap.

    Tenancy: a doctor may acknowledge a row addressed to them OR one escalated
    to them — the second clause is what makes §18.9's hand-off usable, since
    the escalated clinician is by definition not the original recipient.
    """
    user_id = get_user_id_as_int(current_user)
    notif = (
        db.query(Notification)
        .filter(
            Notification.id == notification_id,
            or_(
                Notification.user_id == user_id,
                Notification.escalated_to_user_id == user_id,
            ),
        )
        .first()
    )
    if not notif:
        raise HTTPException(status_code=404, detail=get_message(MessageKey.NOTIFICATION_NOT_FOUND))

    now = datetime.now(timezone.utc)
    already = notif.acknowledged_at is not None
    if not already:
        notif.acknowledged_at = now
        notif.acknowledged_by = user_id
    if notif.read_at is None:
        notif.read_at = now
        notif.status = "read"
    db.commit()
    return {
        "status": "success",
        "notification_id": notification_id,
        "acknowledged_at": (notif.acknowledged_at or now).isoformat(),
        "already_acknowledged": already,
    }


@router.post(
    "/notifications/{notification_id}/resolve",
    response_model=GenericEndpointResponse,
)
def resolve_doctor_notification(
    notification_id: int,
    current_user: User = Depends(require_roles(["doctor", "admin", "clinic_admin"])),
    db: Session = Depends(get_db),
):
    """Mark a clinical notification as resolved (formerly Alert.is_resolved).

    Sets `is_resolved=True`, `resolved_at=now`, `resolved_by=current_user`.
    Implicitly marks the row read so the bell/inbox stops surfacing it.
    """
    user_id = get_user_id_as_int(current_user)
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
    notif.is_resolved = True
    notif.resolved_at = now
    notif.resolved_by = user_id
    if notif.read_at is None:
        notif.read_at = now
        notif.status = "read"
    db.commit()
    return {"status": "success", "notification_id": notification_id}


@router.get("/notifications/{notification_id}", response_model=DoctorNotificationDetail)
def get_doctor_notification_detail(
    notification_id: int,
    current_user: User = Depends(require_roles(["doctor", "admin", "clinic_admin"])),
    db: Session = Depends(get_db),
):
    """One alert plus the trail of what has already been done about it.

    Declared AFTER `GET /notifications` so the static route still wins; FastAPI
    matches in declaration order and `{notification_id}` would otherwise
    swallow the list.

    Tenancy matches `acknowledge`: the addressee OR the clinician it was
    escalated to, 404 otherwise.
    """
    from app.models.doctor_action import DoctorAction
    from app.models.patient import Patient
    from app.models.plan_visibility import PlanVisibilityRule
    from app.models.rehab_plan import RehabPlan

    user_id = get_user_id_as_int(current_user)
    notif = (
        db.query(Notification)
        .filter(
            Notification.id == notification_id,
            or_(
                Notification.user_id == user_id,
                Notification.escalated_to_user_id == user_id,
            ),
        )
        .first()
    )
    if not notif:
        raise HTTPException(status_code=404, detail=get_message(MessageKey.NOTIFICATION_NOT_FOUND))

    lang = resolve_user_lang(db, user_id)
    title, message = _render_item_strings(notif, lang)

    def _iso(value) -> Optional[str]:
        return value.isoformat() if value else None

    def _name(uid: Optional[int]) -> str:
        if not uid:
            return "system"
        user = db.query(User).filter(User.id == uid).first()
        return getattr(user, "full_name", None) or f"User #{uid}"

    trail: List[TrailEntry] = []
    if notif.sent_at or notif.created_at:
        trail.append(
            TrailEntry(
                at=_iso(notif.sent_at or notif.created_at) or "",
                actor="system",
                action="alert_raised",
                detail=notif.notification_type,
            )
        )
    if notif.acknowledged_at:
        trail.append(
            TrailEntry(
                at=_iso(notif.acknowledged_at) or "",
                actor=_name(notif.acknowledged_by),
                action="acknowledged",
            )
        )
    if notif.escalated_at:
        trail.append(
            TrailEntry(
                at=_iso(notif.escalated_at) or "",
                # escalation_level -1 is the sweeper's "nobody to escalate to".
                actor="system" if (notif.escalation_level or 0) < 0 else _name(user_id),
                action="escalated",
                detail=(
                    "no second clinician available"
                    if (notif.escalation_level or 0) < 0
                    else f"to {_name(notif.escalated_to_user_id)}"
                ),
            )
        )
    if notif.resolved_at:
        trail.append(
            TrailEntry(
                at=_iso(notif.resolved_at) or "",
                actor=_name(notif.resolved_by),
                action="resolved",
            )
        )

    # Follow-on alerts the system raised BECAUSE of this one.
    for child in (
        db.query(Notification)
        .filter(
            Notification.reference_type == "notification",
            Notification.reference_id == notif.id,
        )
        .order_by(Notification.created_at.asc())
        .limit(20)
        .all()
    ):
        trail.append(
            TrailEntry(
                at=_iso(child.created_at) or "",
                actor="system",
                action="clinician_notified",
                detail=_name(child.user_id),
            )
        )

    patient_name: Optional[str] = None
    progression_locked = False
    patient_id = notif.patient_id or _patient_id_param(notif.template_params)
    if patient_id:
        patient = db.query(Patient).filter(Patient.id == patient_id).first()
        patient_name = getattr(patient, "full_name", None)

        for action in (
            db.query(DoctorAction)
            .filter(DoctorAction.patient_id == patient_id)
            .order_by(DoctorAction.created_at.desc())
            .limit(10)
            .all()
        ):
            trail.append(
                TrailEntry(
                    at=_iso(action.created_at) or "",
                    actor=_name(action.doctor_id) if action.triggered_by != "system" else "system",
                    action=str(action.action_type),
                    detail=action.rationale,
                )
            )

        # "Is the patient still moving?" — the one piece of current STATE in
        # the trail, because a doctor deciding whether to act needs to know
        # whether the plan is already paused, not only that someone paused it.
        progression_locked = bool(
            db.query(PlanVisibilityRule.is_locked)
            .join(RehabPlan, RehabPlan.id == PlanVisibilityRule.plan_id)
            .filter(RehabPlan.patient_id == patient_id, PlanVisibilityRule.is_locked.is_(True))
            .first()
        )

    trail.sort(key=lambda e: e.at)

    return DoctorNotificationDetail(
        id=notif.id,
        title=title,
        message=message,
        type=notif.notification_type,
        priority=notif.priority or "normal",
        template_key=notif.template_key,
        template_params=notif.template_params or {},
        is_read=notif.read_at is not None,
        is_important=_is_important(notif.priority),
        patient_id=patient_id,
        created_at=_iso(notif.created_at) or "",
        category=_row_category(notif),
        actionability=_row_actionability(notif),
        deep_link=notif.deep_link,
        patient_name=patient_name,
        reason=notif.reason,
        acknowledged_at=_iso(notif.acknowledged_at),
        resolved_at=_iso(notif.resolved_at),
        escalated_at=_iso(notif.escalated_at),
        escalation_deadline_at=_iso(notif.escalation_deadline_at),
        escalation_level=int(notif.escalation_level or 0),
        progression_locked=progression_locked,
        trail=trail,
    )


@router.post(
    "/notifications/{notification_id}/escalate",
    response_model=GenericEndpointResponse,
)
async def escalate_doctor_notification(
    notification_id: int,
    reason: Optional[str] = None,
    current_user: User = Depends(require_roles(["doctor", "admin", "clinic_admin"])),
    db: Session = Depends(get_db),
):
    """Hand a clinical alert to the next clinician on the ladder, by hand.

    §18.9's escalation existed only as a TIMEOUT: `critical_escalation_sweeper_job`
    re-routes an alert nobody acknowledged. A doctor who reads an alert, knows
    immediately it is not theirs to action, and wants it in front of someone
    else had to wait out a clock designed for the case where they never looked.

    Deliberately the same three columns and the same recipient ladder as the
    sweeper (`next_recipient` -> peer clinician, then clinic admin), so the two
    paths cannot disagree about who is next or about what an escalated row
    looks like. What differs is only the trigger and `escalated_by`.

    404 rather than 403 for a row the caller does not hold, matching every
    other handler in this module: the existence of another doctor's alert is
    itself patient information.
    """
    from app.services.escalation_policy import ESCALATION_EVENT, next_recipient
    from app.services.notification_router import notify_async

    user_id = get_user_id_as_int(current_user)
    notif = await db_in_thread(
        lambda: (
            db.query(Notification)
            .filter(
                Notification.id == notification_id,
                or_(
                    Notification.user_id == user_id,
                    Notification.escalated_to_user_id == user_id,
                ),
            )
            .first()
        )
    )
    if not notif:
        raise HTTPException(status_code=404, detail=get_message(MessageKey.NOTIFICATION_NOT_FOUND))

    # Idempotent: a second tap must not page a third clinician or inflate
    # `escalation_level`, which §18.12 reads as an escalation COUNT. The
    # sweeper guards the same way for the same reason.
    if notif.escalated_at is not None:
        return {
            "status": "success",
            "notification_id": notification_id,
            "escalated_to_user_id": notif.escalated_to_user_id,
            "escalated_at": notif.escalated_at.isoformat(),
            "escalation_level": int(notif.escalation_level or 0),
            "already_escalated": True,
        }

    recipient = await db_in_thread(
        lambda: next_recipient(db, patient_id=notif.patient_id, current_user_id=user_id)
    )
    if not recipient:
        # The sweeper records this as `escalation_level = -1` and moves on. A
        # doctor pressing the button deserves to be TOLD, not to watch a
        # success toast for an escalation that reached nobody.
        raise HTTPException(
            status_code=409,
            detail="No second clinician is available to escalate to for this patient.",
        )

    patient_label = f"Patient #{notif.patient_id}"
    if notif.patient_id:
        from app.models.patient import Patient

        patient = await db_in_thread(
            lambda: db.query(Patient).filter(Patient.id == notif.patient_id).first()
        )
        if patient and getattr(patient, "full_name", None):
            patient_label = patient.full_name

    now = datetime.now(timezone.utc)
    sent_at = notif.sent_at or notif.created_at
    if sent_at is not None and sent_at.tzinfo is None:
        sent_at = sent_at.replace(tzinfo=timezone.utc)
    waited = int(max((now - sent_at).total_seconds() // 60, 0)) if sent_at else 0

    await notify_async(
        db,
        ESCALATION_EVENT,
        doctor_user_id=recipient,
        patient_id=notif.patient_id,
        template_key=ESCALATION_EVENT,
        template_params={
            "patient_name": patient_label,
            "waited_minutes": waited,
            "original_type": notif.notification_type,
        },
        severity="critical",
        reference_type="notification",
        reference_id=notif.id,
        dedup_ref_key=f"escalation:{notif.id}",
    )

    notif.escalated_at = now
    notif.escalated_to_user_id = recipient
    notif.escalation_level = int(notif.escalation_level or 0) + 1
    # Escalating IS acknowledging: the doctor looked, decided, and acted. Not
    # stamping it would leave the sweeper's clock armed on a row a human has
    # already handled, and page a third clinician for it later.
    if notif.acknowledged_at is None:
        notif.acknowledged_at = now
        notif.acknowledged_by = user_id
    if notif.read_at is None:
        notif.read_at = now
        notif.status = "read"
    if reason:
        notif.reason = reason
    await db_in_thread(db.commit)

    return {
        "status": "success",
        "notification_id": notification_id,
        "escalated_to_user_id": recipient,
        "escalated_at": now.isoformat(),
        "escalation_level": notif.escalation_level,
    }


# Dynamic path declared LAST so the static routes above match first.
@router.post(
    "/notifications/{notification_id}/read",
    response_model=GenericEndpointResponse,
)
def mark_doctor_notification_read(
    notification_id: int,
    current_user: User = Depends(require_roles(["doctor", "admin", "clinic_admin"])),
    db: Session = Depends(get_db),
):
    """Mark a single notification as read.

    Tenancy: caller can only mark their own rows; cross-doctor access
    returns 404 (not 403) to avoid leaking the existence of another
    doctor's notifications.
    """
    user_id = get_user_id_as_int(current_user)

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

    return {"status": "success", "notification_id": notification_id}


# ============================================================================
# PUSH DEVICE REGISTRATION
# ============================================================================
# Mirrors the patient endpoints. The doctor app is a separate installation with
# its own FCM token, and the doctor inbox is where the tier-1 safety pushes
# land — the ones that matter most to actually deliver.


class DoctorPushDeviceIn(BaseModel):
    token: str
    platform: str = "fcm"


class DoctorPushDeviceStatus(BaseModel):
    push_token_linked: bool
    push_platform: Optional[str] = None


@router.post("/notifications/device", response_model=DoctorPushDeviceStatus)
def register_doctor_push_device(
    payload: DoctorPushDeviceIn,
    current_user: User = Depends(require_roles(["doctor", "admin", "clinic_admin"])),
    db: Session = Depends(get_db),
):
    """Register this handset's push token. Call on every app start."""
    user_id = int(current_user.id)
    register_push_token(db, user_id, payload.token, payload.platform)
    linked, platform = push_token_status(db, user_id)
    return DoctorPushDeviceStatus(push_token_linked=linked, push_platform=platform)


@router.delete("/notifications/device", response_model=DoctorPushDeviceStatus)
def unregister_doctor_push_device(
    current_user: User = Depends(require_roles(["doctor", "admin", "clinic_admin"])),
    db: Session = Depends(get_db),
):
    """Detach the token. Call on logout."""
    clear_push_token(db, int(current_user.id))
    return DoctorPushDeviceStatus(push_token_linked=False, push_platform=None)
