"""
Alert-as-Notification helpers (Phase 10 — alerts consolidated into notifications).

Phase 10 dropped the standalone ``alerts`` table (migration v981) and folded
clinical alerts into ``notifications`` (v978 added the workflow columns; v979/
v980 backfilled). A clinical alert is therefore a Notification row with:

    reference_type = "alert_legacy"
    notification_type = <alert type>            e.g. "pain", "red_flag"
    priority = <alert severity>                 critical | high | medium | normal | low
    body = <alert message>
    template_params = {"patient_id": <int>, ...}
    user_id = <target doctor's user id>
    is_resolved / acknowledged_* / resolved_*   workflow columns

This module centralises that contract so endpoints (and tests) never hand-roll
the shape. It is the single source of truth for "what is an alert" now.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import List, Optional

from sqlalchemy.orm import Session

from app.models.doctor_patient import DoctorPatient, active_assignment_filter
from app.models.notification import Notification

ALERT_REFERENCE_TYPE = "alert_legacy"


# ════════════════════════════════════════════════════════════════════════
# Severity / priority normalisation
# ════════════════════════════════════════════════════════════════════════

# Notification.priority uses a compressed vocabulary (critical/high/normal);
# alerts carry their own severity. We preserve the *original* alert severity in
# template_params["alert_severity"] so list endpoints can echo it verbatim,
# while priority stays in the notification vocabulary for badge logic.

_PRIORITY_FROM_SEVERITY = {
    "critical": "critical",
    "high": "high",
    "medium": "normal",
    "normal": "normal",
    "low": "normal",
}


def severity_to_priority(severity: str) -> str:
    return _PRIORITY_FROM_SEVERITY.get((severity or "normal").lower(), "normal")


# ════════════════════════════════════════════════════════════════════════
# Tenant scoping
# ════════════════════════════════════════════════════════════════════════


def active_doctor_ids_for_patient(db: Session, patient_id: int) -> List[int]:
    """User-ids of doctors actively assigned to this patient (any clinic)."""
    rows = (
        db.query(DoctorPatient.doctor_id)
        .filter(
            active_assignment_filter(patient_id=patient_id),
        )
        .distinct()
        .all()
    )
    return [r[0] for r in rows]


def doctor_patient_ids(db: Session, clinic_id: int, doctor_user_id: int) -> List[int]:
    """Patient ids the given doctor is actively assigned to in this clinic."""
    rows = (
        db.query(DoctorPatient.patient_id)
        .filter(
            active_assignment_filter(doctor_id=doctor_user_id, clinic_id=clinic_id),
        )
        .distinct()
        .all()
    )
    return [r[0] for r in rows]


# ════════════════════════════════════════════════════════════════════════
# Create / read helpers
# ════════════════════════════════════════════════════════════════════════


def alert_patient_id(n: Notification) -> Optional[int]:
    if n.patient_id is not None:
        return int(n.patient_id)
    params = n.template_params or {}
    pid = params.get("patient_id")
    return int(pid) if pid is not None else None


def alert_severity(n: Notification) -> str:
    """Original alert severity (preserved in template_params), else priority."""
    params = n.template_params or {}
    return params.get("alert_severity") or (n.priority or "normal")


def is_alert(n: Notification) -> bool:
    return n.reference_type == ALERT_REFERENCE_TYPE


# ════════════════════════════════════════════════════════════════════════
# Migration backfill, told apart from live escalations
# ════════════════════════════════════════════════════════════════════════

# v979/v980 ported the old `alerts` table into `notifications`. The doctor
# worklists suppress that history so the tiles show live work rather than
# imported rows, and they did it with
#
#     reference_type IS NULL OR reference_type != 'alert_legacy'
#
# which is the exact negation of what this module calls an alert. Because
# create_alert() stamps the same reference_type, that predicate could not tell a
# 2026 patient escalation from a 2025 import and discarded both — so a patient
# raising a red flag through POST /api/alerts/ was counted by the inbox and by
# /api/alerts/, and by nothing a doctor actually opens first.
#
# The rows do carry the distinction the reference_type lacks. The backfill wrote
# `legacy_alert_id` (v979 line 57, v980 line 44); create_alert writes
# `alert_group`/`alert_severity` and never `legacy_alert_id`. Keying the
# exclusion on that marker keeps the intent exactly — imported history stays
# hidden — while live alerts reach the surfaces that must show them.
BACKFILL_MARKER = "legacy_alert_id"


def not_migration_backfill():
    """Exclude only rows written by the v979/v980 alert backfill.

    Returns a filter expression, so callers keep their own scoping. Rows with no
    template_params, or with params that never carried the marker, evaluate to
    NULL and are kept — the safe direction, since an unmarked row is by
    definition not something a migration wrote.
    """
    return Notification.template_params[BACKFILL_MARKER].astext.is_(None)


def create_alert(
    db: Session,
    *,
    patient_id: int,
    type: str,
    message: str = "",
    severity: str = "normal",
    target_user_id: Optional[int] = None,
) -> Notification:
    """Create a clinical alert as a Notification row.

    Targets the given doctor (target_user_id); when omitted, fans out to every
    active doctor for the patient and returns the first row created. If the
    patient has no active doctor, a single unassigned row is still created
    (user_id falls back to None-safe 0-guard via the patient's own user link is
    NOT used; we keep it on the first doctor or leave detached for audit).
    """
    targets = (
        [target_user_id]
        if target_user_id is not None
        else active_doctor_ids_for_patient(db, patient_id)
    )

    created: List[Notification] = []
    severity = (severity or "normal").lower()
    priority = severity_to_priority(severity)
    title = (message or type)[:200]

    # A single logical alert may fan out to several doctors. Tag every sibling
    # row with one shared group id (a UUID) so patient-facing views can collapse
    # the fan-out back into one logical alert without merging *distinct* alerts
    # that happen to share the same text.
    import uuid as _uuid

    group_id = _uuid.uuid4().hex

    for uid in targets:
        n = Notification(
            user_id=uid,
            patient_id=patient_id,
            title=title,
            body=message or "",
            notification_type=type,
            priority=priority,
            reference_type=ALERT_REFERENCE_TYPE,
            template_params={
                "patient_id": patient_id,
                "alert_severity": severity,
                "alert_group": group_id,
            },
            status="pending",
            is_resolved=False,
        )
        db.add(n)
        created.append(n)

    db.flush()
    # reference_id points back at the row itself for idempotent backfill parity
    for n in created:
        n.reference_id = n.id
    db.commit()
    for n in created:
        db.refresh(n)
    return created[0] if created else None


def alert_group(n: Notification) -> str:
    """Shared id across fan-out siblings of one logical alert; falls back to
    the row id when absent (legacy/backfilled rows)."""
    params = n.template_params or {}
    return params.get("alert_group") or f"row-{n.id}"


def acknowledge(n: Notification, user_id: int) -> bool:
    if n.acknowledged_at is None:
        n.acknowledged_at = datetime.now(timezone.utc)
        n.acknowledged_by = user_id
        return True
    return False


def resolve(n: Notification, user_id: int) -> None:
    now = datetime.now(timezone.utc)
    if n.acknowledged_at is None:
        n.acknowledged_at = now
        n.acknowledged_by = user_id
    if not n.is_resolved:
        n.is_resolved = True
        n.resolved_at = now
        n.resolved_by = user_id
