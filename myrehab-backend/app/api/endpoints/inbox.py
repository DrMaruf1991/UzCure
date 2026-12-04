"""
Unified Inbox API (Phase 10).

Merges clinical alerts and notifications into one role-aware feed. Post Phase
10 both live in the `notifications` table; alerts are rows with
reference_type="alert_legacy" (see app/services/alert_compat.py). The inbox
separates them back into source="alert" vs source="notification" for display.

Surface:
  GET  /api/inbox/                          merged feed (status_filter, category, severity)
                                            + severity_totals: this feed's own severity
                                              census, so a severity filter can state the
                                              count of what it selects
  GET  /api/inbox/summary                   {alerts, notifications, total, scope}
  GET  /api/inbox/unread-count              {unread_count, unresolved_alert_count, by_severity}
  POST /api/inbox/mark-all-read             bulk acknowledge alerts + read notifications
  POST /api/inbox/{item_type}/{id}/read     alert->acknowledge, notification->read
  POST /api/inbox/alert/{id}/resolve        resolve an alert (doctor only)
  POST /api/inbox/notification/{id}/archive archive a notification

Role visibility:
  - doctor/admin : alerts assigned to them (tenant-scoped) + own notifications
  - patient      : own alerts + own notifications; unresolved_alert_count = 0
  - nurse/other  : notifications only (never alerts)
"""

from datetime import datetime, timezone
from typing import List, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import and_, case, func, or_
from sqlalchemy.orm import Query as SqlAlchemyQuery
from sqlalchemy.orm import Session

from app.api.deps import (
    ensure_verified_doctor,
    get_current_clinic_id,
    get_current_user,
    get_user_id_as_int,
)
from app.api.endpoints.alerts import _require_doctor_alert_action, _scoped_alert_for_action
from app.db.database import get_db
from app.models.notification import Notification
from app.models.patient import Patient
from app.models.doctor_patient import DoctorPatient, active_assignment_filter
from app.models.user import User
from app.services import alert_compat as ac
from app.services.notification_templates import render, resolve_user_lang

router = APIRouter(prefix="/inbox", tags=["Inbox"])

# Doctor only. Alerts are clinical content: the system admin is neither shown
# them nor allowed to acknowledge them (app/api/deps/patient_access.py).
_DOCTOR_ROLES = {"doctor"}
_SEVERITY_ALIASES = {"urgent": "critical"}


def _norm_severity(sev) -> str:
    s = (sev or "normal").lower()
    return _SEVERITY_ALIASES.get(s, s)


# category mapping
_ALERT_TYPE_CATEGORY = {
    "pain": "safety",
    "fatigue": "safety",
    "red_flag": "safety",
    "medication_interaction": "drug_interaction",
    "drug_interaction": "drug_interaction",
    "follow_up_reminder": "follow_up",
}
_NOTIF_TYPE_CATEGORY = {
    "eb_urgent": "evidence",
    "eb_digest": "evidence",
    "news": "evidence",
}


def _alert_category(t: str) -> str:
    return _ALERT_TYPE_CATEGORY.get(t, "safety")


def _notif_category(t: str) -> str:
    return _NOTIF_TYPE_CATEGORY.get(t, "general")


class InboxItem(BaseModel):
    item_id: str
    source: str
    raw_id: int
    title: str
    body: str
    type: str
    severity: str
    category: str
    is_read: bool
    is_resolved: bool = False
    created_at: Optional[str] = None
    patient_id: Optional[int] = None
    reference_type: Optional[str] = None
    reference_id: Optional[int] = None
    template_key: Optional[str] = None
    template_params: dict = Field(default_factory=dict)


class InboxSeverityCount(BaseModel):
    """One severity's share of the feed the caller is looking at."""

    severity: str
    total: int
    unread: int


class InboxFeedResponse(BaseModel):
    total: int
    unread_count: int
    unresolved_count: int
    page: int
    limit: int
    has_more: bool
    # The severity index OF THIS FEED, clinically ordered.
    #
    # THE DEFECT THIS CLOSES. The only severity breakdown the API emitted was
    # `by_severity` on /inbox/unread-count, which counts UNREAD items. The
    # doctor's inbox screen used it to label the control that FILTERS THE
    # FEED, and the feed is `status_filter=all` ordered severity-first. So the
    # strip described one population while the list below it showed another:
    # measured on the live local API, the strip offered a single chip
    # ("Routine - 8 unread") while the first sixteen cards read "High", and a
    # chip reading "High - 10 unread" selected 16 rows. Neither endpoint was
    # wrong; the census the screen needed did not exist, so the screen
    # substituted the one that did.
    #
    # This is that census: counted over the same scope, category and status
    # filters as `items`, but BEFORE `severity` narrows it, so selecting one
    # severity does not erase the chips that offer the others. `total` is
    # exactly the number of rows a caller gets by re-requesting with that
    # severity; `unread` is counted in the same query, so a screen showing
    # both can no longer state two numbers that disagree.
    severity_totals: List[InboxSeverityCount]
    items: List[InboxItem]


def _iso(dt) -> Optional[str]:
    return dt.isoformat() if dt else None


def _is_doctor(role: str) -> bool:
    return role in _DOCTOR_ROLES


# The only statuses that mean the recipient has actually read the item.
_READ_STATUSES = ("read", "archived")


def _notif_is_read(n: Notification) -> bool:
    """Has the recipient read this notification?

    `Notification.status` carries two unrelated lifecycles on one column:

        read      pending -> read -> archived    patient / tier-1 rows
        delivery  queued  -> sent                doctor tier 2/3/4 rows, written
                                                 by notification_router.py:875,
                                                 whose docstring says "Push
                                                 status stays `queued` until the
                                                 cron job marks it `sent`"

    Three call sites here used to ask `status == "pending"` as a stand-in for
    "unread". That silently classified every row on the delivery lifecycle as
    already-handled. Measured on production: a doctor's inbox listed 411 unread
    items while the badge said 202, because 209 rows sat at status="queued" —
    157 of them plan_pending_approval, a plan waiting for that doctor's
    signature. `mark-all-read` skipped the same rows and still reported success.

    So the question is asked the other way round: unread is the ABSENCE of
    reading, never the presence of one particular delivery state. A status the
    delivery pipeline invents later is then correctly unread until someone reads
    it, with no list to remember to update.
    """
    return (
        n.status in _READ_STATUSES
        or n.read_at is not None
        or bool(n.is_resolved)
        or n.acknowledged_at is not None
    )


def _patient_id_for_user(db: Session, user_id: int) -> Optional[int]:
    p = db.query(Patient).filter(Patient.user_id == user_id).first()
    return p.id if p else None


def _visible_alerts(db: Session, user, clinic_id: int) -> List[Notification]:
    """Alert-notifications visible to this user. Never to nurse/other."""
    role = user.role
    all_alerts = (
        db.query(Notification).filter(Notification.reference_type == ac.ALERT_REFERENCE_TYPE).all()
    )
    if role == "doctor":
        allowed = set(ac.doctor_patient_ids(db, clinic_id, user.id))
        return [n for n in all_alerts if ac.alert_patient_id(n) in allowed]
    if role == "patient":
        pid = _patient_id_for_user(db, user.id)
        if pid is None:
            return []
        return [n for n in all_alerts if ac.alert_patient_id(n) == pid]
    return []  # nurse / caregiver / clinic_admin / system admin


def _plain_notifications(db: Session, user_id: int) -> List[Notification]:
    rows = (
        db.query(Notification)
        .filter(
            Notification.user_id == user_id,
            Notification.status != "archived",
        )
        .all()
    )
    # exclude alert rows — those are surfaced via the alert path
    return [n for n in rows if n.reference_type != ac.ALERT_REFERENCE_TYPE]


def _inbox_query(db: Session, user: User, clinic_id: int) -> SqlAlchemyQuery:
    """Return the user's complete inbox scope without materialising rows."""
    is_alert = Notification.reference_type == ac.ALERT_REFERENCE_TYPE
    # Backfilled alert rows may predate the first-class patient_id column and
    # retain the relationship only in template_params.
    alert_patient_id = func.coalesce(
        Notification.patient_id, Notification.template_params["patient_id"].as_integer()
    )
    plain_for_user = and_(
        Notification.user_id == user.id,
        or_(
            Notification.reference_type.is_(None),
            Notification.reference_type != ac.ALERT_REFERENCE_TYPE,
        ),
        Notification.status != "archived",
    )

    if user.role == "doctor":
        patient_ids = db.query(DoctorPatient.patient_id).filter(
            active_assignment_filter(doctor_id=user.id, clinic_id=clinic_id)
        )
        visible_alert = and_(is_alert, alert_patient_id.in_(patient_ids))
    elif user.role == "patient":
        patient_ids = db.query(Patient.id).filter(Patient.user_id == user.id)
        visible_alert = and_(is_alert, alert_patient_id.in_(patient_ids))
    else:
        visible_alert = False

    return db.query(Notification).filter(or_(visible_alert, plain_for_user))


def _severity_expression():
    alert_severity = Notification.template_params["alert_severity"].as_string()
    raw = case(
        (Notification.reference_type == ac.ALERT_REFERENCE_TYPE, alert_severity),
        else_=Notification.priority,
    )
    normalized = func.lower(func.coalesce(raw, "normal"))
    return case((normalized == "urgent", "critical"), else_=normalized)


def _category_expression():
    alert_category = case(
        (Notification.notification_type.in_(("pain", "fatigue", "red_flag")), "safety"),
        (
            Notification.notification_type.in_(("medication_interaction", "drug_interaction")),
            "drug_interaction",
        ),
        (Notification.notification_type == "follow_up_reminder", "follow_up"),
        else_="safety",
    )
    notification_category = case(
        (Notification.notification_type.in_(("eb_urgent", "eb_digest", "news")), "evidence"),
        else_="general",
    )
    return case(
        (Notification.reference_type == ac.ALERT_REFERENCE_TYPE, alert_category),
        else_=notification_category,
    )


def _read_expression():
    return case(
        (
            Notification.reference_type == ac.ALERT_REFERENCE_TYPE,
            or_(Notification.acknowledged_at.is_not(None), Notification.is_resolved.is_(True)),
        ),
        else_=or_(
            Notification.status.in_(_READ_STATUSES),
            Notification.read_at.is_not(None),
            Notification.is_resolved.is_(True),
            Notification.acknowledged_at.is_not(None),
        ),
    )


def _alert_to_item(n: Notification) -> InboxItem:
    sev = ac.alert_severity(n)
    return InboxItem(
        item_id=f"alert:{n.id}",
        source="alert",
        raw_id=n.id,
        title=n.notification_type,
        body=n.body or "",
        type=n.notification_type,
        severity=_norm_severity(sev),
        category=_alert_category(n.notification_type),
        is_read=n.acknowledged_at is not None or bool(n.is_resolved),
        is_resolved=bool(n.is_resolved),
        created_at=_iso(n.created_at),
        patient_id=ac.alert_patient_id(n),
        reference_type=n.reference_type,
        reference_id=n.reference_id,
    )


def _notif_to_item(n: Notification, lang: str) -> InboxItem:
    title, body = render(
        n.template_key,
        lang,
        n.template_params or {},
        fallback_title=n.title or "",
        fallback_body=n.body or "",
    )
    return InboxItem(
        item_id=f"notification:{n.id}",
        source="notification",
        raw_id=n.id,
        title=title,
        body=body,
        type=n.notification_type,
        severity=_norm_severity(n.priority),
        category=_notif_category(n.notification_type),
        is_read=_notif_is_read(n),
        is_resolved=bool(n.is_resolved),
        created_at=_iso(n.created_at),
        patient_id=n.patient_id,
        reference_type=n.reference_type,
        reference_id=n.reference_id,
        template_key=n.template_key,
        template_params=n.template_params or {},
    )


# ════════════════════════════════════════════════════════════════════════
# GET /api/inbox/
# ════════════════════════════════════════════════════════════════════════


@router.get("/", response_model=InboxFeedResponse)
def inbox_feed(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
    clinic_id: int = Depends(get_current_clinic_id),
    status_filter: Literal["all", "unread", "read"] = Query("all"),
    category: Optional[
        Literal["safety", "drug_interaction", "follow_up", "evidence", "general"]
    ] = Query(None),
    severity: Optional[Literal["critical", "high", "medium", "normal", "low"]] = Query(None),
    # uz-Cyrl is a supported interface language and was rejected here, so a
    # Cyrillic reader could not even ask for their own script.
    lang: Optional[str] = Query(None, pattern="^(en|ru|uz|uz-Cyrl)$"),
    page: int = Query(1, ge=1),
    limit: int = Query(50, ge=1, le=100),
):
    query = _inbox_query(db, current_user, clinic_id)
    severity_expr = _severity_expression()
    category_expr = _category_expression()
    read_expr = _read_expression()

    severity_rank = case(
        (severity_expr == "critical", 0),
        (severity_expr == "high", 1),
        (severity_expr == "medium", 2),
        (severity_expr == "normal", 3),
        (severity_expr == "low", 4),
        else_=99,
    )

    if category:
        query = query.filter(category_expr == category)
    if status_filter == "unread":
        query = query.filter(read_expr.is_(False))
    elif status_filter == "read":
        query = query.filter(read_expr.is_(True))

    # ONE aggregate, grouped by severity -- after scope, category and status,
    # BEFORE severity narrows it.
    #
    # Grouped rather than summed to a single row for two reasons. It is counted
    # before the severity filter, so a caller that has selected one severity
    # still learns what the others hold and can go back to them. And the
    # per-severity numbers and the feed's own counters now come out of the SAME
    # scan, so `total` for a severity and the `total` that caller gets by
    # re-requesting with `severity=` are the same number by construction rather
    # than by two queries agreeing.
    #
    # It stays within the two-bounded-selects budget
    # (test_inbox_feed_uses_two_bounded_notification_selects): this REPLACES the
    # counter query, it does not join it. Cardinality is the severity
    # vocabulary, never the row count.
    census = (
        query.with_entities(
            severity_expr.label("severity"),
            func.count(Notification.id),
            func.coalesce(func.sum(case((read_expr.is_(False), 1), else_=0)), 0),
            func.coalesce(
                func.sum(
                    case(
                        (
                            and_(
                                Notification.reference_type == ac.ALERT_REFERENCE_TYPE,
                                Notification.is_resolved.is_(False),
                            ),
                            1,
                        ),
                        else_=0,
                    )
                ),
                0,
            ),
        )
        .order_by(None)
        .group_by(severity_expr)
        .order_by(severity_rank)
        .all()
    )
    # Clinically ordered by the SQL above, so "Critical" is never a chip in the
    # middle of a strip whose order came from a GROUP BY.
    severity_totals = [
        InboxSeverityCount(severity=str(row[0]), total=int(row[1]), unread=int(row[2]))
        for row in census
    ]

    if severity:
        query = query.filter(severity_expr == severity)

    # These counters intentionally use the complete filtered scope; they must
    # not shrink on a short final page. Summed from the same census, so the
    # strip and the list can never state two different numbers for one severity.
    scoped = [row for row in census if not severity or str(row[0]) == severity]
    total = sum(int(row[1]) for row in scoped)
    unread_count = sum(int(row[2]) for row in scoped)
    unresolved_count = (
        sum(int(row[3]) for row in scoped) if _is_doctor(current_user.role) else 0
    )

    rows = (
        query.order_by(severity_rank, Notification.created_at, Notification.id)
        .offset((page - 1) * limit)
        .limit(limit)
        .all()
    )
    user_lang = lang or resolve_user_lang(db, current_user.id)
    items = [
        _alert_to_item(row)
        if row.reference_type == ac.ALERT_REFERENCE_TYPE
        else _notif_to_item(row, user_lang)
        for row in rows
    ]
    return InboxFeedResponse(
        total=int(total),
        unread_count=int(unread_count),
        unresolved_count=unresolved_count,
        page=page,
        limit=limit,
        has_more=page * limit < total,
        severity_totals=severity_totals,
        items=items,
    )


# ════════════════════════════════════════════════════════════════════════
# GET /api/inbox/summary
# ════════════════════════════════════════════════════════════════════════


@router.get("/summary")
def inbox_summary(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
    clinic_id: int = Depends(get_current_clinic_id),
):
    alerts = _visible_alerts(db, current_user, clinic_id)
    if _is_doctor(current_user.role):
        alert_count = sum(1 for a in alerts if not a.is_resolved and a.acknowledged_at is None)
    else:
        alert_count = sum(1 for a in alerts if not a.is_resolved)

    notif_count = sum(1 for n in _plain_notifications(db, current_user.id) if not _notif_is_read(n))

    return {
        "alerts": alert_count,
        "notifications": notif_count,
        "total": alert_count + notif_count,
        "scope": {"role": current_user.role, "clinic_id": clinic_id},
    }


# ════════════════════════════════════════════════════════════════════════
# GET /api/inbox/unread-count
# ════════════════════════════════════════════════════════════════════════


@router.get("/unread-count")
def inbox_unread_count(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
    clinic_id: int = Depends(get_current_clinic_id),
):
    alerts = _visible_alerts(db, current_user, clinic_id)
    unread_alerts = [a for a in alerts if a.acknowledged_at is None and not a.is_resolved]
    notifs = [n for n in _plain_notifications(db, current_user.id) if not _notif_is_read(n)]

    by_severity: dict = {}

    def _bump(sev: str) -> None:
        by_severity[sev] = by_severity.get(sev, 0) + 1

    for a in unread_alerts:
        _bump(_norm_severity(ac.alert_severity(a)))
    for n in notifs:
        _bump(_norm_severity(n.priority))

    unresolved_alert_count = (
        sum(1 for a in alerts if not a.is_resolved) if _is_doctor(current_user.role) else 0
    )
    return {
        "unread_count": len(unread_alerts) + len(notifs),
        "unresolved_alert_count": unresolved_alert_count,
        "by_severity": by_severity,
    }


# ════════════════════════════════════════════════════════════════════════
# POST /api/inbox/mark-all-read
# ════════════════════════════════════════════════════════════════════════


@router.post("/mark-all-read")
def mark_all_read(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
    clinic_id: int = Depends(get_current_clinic_id),
):
    user_id = get_user_id_as_int(current_user)
    now = datetime.now(timezone.utc)

    # Ordinary notifications remain writable by every recipient, while alert
    # acknowledgement is reserved for a verified doctor with a current scoped
    # assignment. Patients/admins may have alert visibility but no disposition
    # authority, so bulk read must never mutate those alert rows.
    alerts = []
    if current_user.role == "doctor":
        ensure_verified_doctor(current_user, db)
        alerts = _visible_alerts(db, current_user, clinic_id)
    alerts_updated = 0
    for a in alerts:
        if a.acknowledged_at is None and not a.is_resolved:
            a.acknowledged_at = now
            a.acknowledged_by = user_id
            alerts_updated += 1

    notifs = [n for n in _plain_notifications(db, current_user.id) if not _notif_is_read(n)]
    notifications_updated = 0
    for n in notifs:
        n.status = "read"
        n.read_at = now
        notifications_updated += 1

    db.commit()
    return {
        "status": "marked_all_read",
        "alerts_updated": alerts_updated,
        "notifications_updated": notifications_updated,
        "updated": alerts_updated + notifications_updated,
    }


# ════════════════════════════════════════════════════════════════════════
# POST /api/inbox/{item_type}/{item_id}/read
# ════════════════════════════════════════════════════════════════════════


@router.post("/{item_type}/{item_id}/read")
def mark_read(
    item_type: str,
    item_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
    clinic_id: int = Depends(get_current_clinic_id),
):
    user_id = get_user_id_as_int(current_user)
    if item_type == "alert":
        ensure_verified_doctor(current_user, db)
        _require_doctor_alert_action(current_user)
        n = _scoped_alert_for_action(db, item_id, clinic_id, user_id)
        if n.acknowledged_at is not None:
            return {"status": "already_read", "item_id": f"alert:{n.id}", "updated": 0}
        ac.acknowledge(n, user_id)
        db.commit()
        return {"status": "acknowledged", "item_id": f"alert:{n.id}", "updated": 1}

    if item_type == "notification":
        n = (
            db.query(Notification)
            .filter(Notification.id == item_id, Notification.user_id == current_user.id)
            .first()
        )
        if not n:
            raise HTTPException(status_code=404, detail="Notification not found")
        if n.status == "read":
            return {"status": "already_read", "item_id": f"notification:{n.id}", "updated": 0}
        n.status = "read"
        n.read_at = datetime.now(timezone.utc)
        db.commit()
        return {"status": "read", "item_id": f"notification:{n.id}", "updated": 1}

    raise HTTPException(status_code=400, detail="Invalid item_type (expected alert|notification)")


# ════════════════════════════════════════════════════════════════════════
# POST /api/inbox/{item_type}/{item_id}/resolve
# ════════════════════════════════════════════════════════════════════════


@router.post("/{item_type}/{item_id}/resolve")
def resolve_item(
    item_type: str,
    item_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
    clinic_id: int = Depends(get_current_clinic_id),
):
    if item_type != "alert":
        raise HTTPException(status_code=400, detail="Only alerts can be resolved")
    ensure_verified_doctor(current_user, db)
    _require_doctor_alert_action(current_user)
    user_id = get_user_id_as_int(current_user)
    n = _scoped_alert_for_action(db, item_id, clinic_id, user_id)
    ac.resolve(n, user_id)
    db.commit()
    return {"status": "resolved", "item_id": f"alert:{n.id}"}


# ════════════════════════════════════════════════════════════════════════
# POST /api/inbox/{item_type}/{item_id}/archive
# ════════════════════════════════════════════════════════════════════════


@router.post("/{item_type}/{item_id}/archive")
def archive_item(
    item_type: str,
    item_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    if item_type != "notification":
        raise HTTPException(status_code=400, detail="Only notifications can be archived")
    n = (
        db.query(Notification)
        .filter(Notification.id == item_id, Notification.user_id == current_user.id)
        .first()
    )
    if not n:
        raise HTTPException(status_code=404, detail="Notification not found")
    n.status = "archived"
    if n.read_at is None:
        n.read_at = datetime.now(timezone.utc)
    db.commit()
    return {"status": "archived", "item_id": f"notification:{n.id}"}
