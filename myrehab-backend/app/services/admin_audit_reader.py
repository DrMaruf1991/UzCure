"""Read side of the governed administrative audit trail (`audit_logs`).

Writers: app/services/admin_audit.py (admin.*, auth.*, phi.read.*),
cross_clinic.py, territorial_assignment.py. Until this module nothing returned those
rows; the admin audit endpoints read the AI generation audit (AIAuditLog) instead.

PHI safety:
- `ip_address` is never returned.
- `detail` is free text by type. Writers put `key=value` identifiers in it by contract
  but some append a human `reason=` typed by an administrator, which can name a patient.
  Only allowlisted keys whose values are plain identifiers leave the server
  (`detail_redacted`); everything else is dropped.
- Read-only: there is no update or delete path (the table is hash-chained).
"""

from __future__ import annotations

import re
from datetime import datetime
from typing import Any, Optional

from sqlalchemy.orm import Session

from app.core.db_time import as_utc, session_time_zone, to_naive_in
from app.models.audit_log import AuditLog

# Keys writers use for identifiers and flags, never for prose.
DETAIL_ALLOWED_KEYS = (
    "clinic_id",
    "role",
    "approved",
    "sessions_revoked",
    "grant",
    "by_clinic",
    "origin_clinic",
    "domain",
)
_TOKEN = re.compile(r"(?:^|\s)([a-z_]+)=([A-Za-z0-9_.:\-]{1,64})(?=\s|$)")


def redact_detail(detail: Optional[str]) -> dict[str, str]:
    """Allowlisted identifier tokens from `detail`; nothing else."""
    if not detail:
        return {}
    found: dict[str, str] = {}
    for key, value in _TOKEN.findall(detail):
        if key in DETAIL_ALLOWED_KEYS and key not in found:
            found[key] = value
    return found


def _clinic_id(row: AuditLog, detail: dict[str, str]) -> Optional[int]:
    raw = detail.get("clinic_id")
    if raw is None and row.resource_type == "clinic":
        raw = row.resource_id
    try:
        return int(raw) if raw is not None else None
    except (TypeError, ValueError):
        return None


def list_admin_events(
    db: Session,
    *,
    page: int,
    limit: int,
    event_type: Optional[str] = None,
    actor_role: Optional[str] = None,
    actor_id: Optional[int] = None,
    resource_type: Optional[str] = None,
    resource_id: Optional[str] = None,
    success: Optional[bool] = None,
    date_from: Optional[datetime] = None,
    date_to: Optional[datetime] = None,
) -> dict[str, Any]:
    zone = session_time_zone(db)
    query = db.query(AuditLog)
    if event_type:
        query = query.filter(AuditLog.event_type == event_type)
    if actor_role:
        query = query.filter(AuditLog.actor_role == actor_role)
    if actor_id is not None:
        query = query.filter(AuditLog.actor_id == actor_id)
    if resource_type:
        query = query.filter(AuditLog.resource_type == resource_type)
    if resource_id:
        query = query.filter(AuditLog.resource_id == resource_id)
    if success is not None:
        query = query.filter(AuditLog.success == ("true" if success else "false"))
    if date_from is not None:
        query = query.filter(AuditLog.timestamp >= to_naive_in(date_from, zone))
    if date_to is not None:
        query = query.filter(AuditLog.timestamp <= to_naive_in(date_to, zone))

    total = query.count()
    rows = (
        query.order_by(AuditLog.timestamp.desc(), AuditLog.id.desc())
        .offset((page - 1) * limit)
        .limit(limit)
        .all()
    )
    events = []
    for row in rows:
        detail = redact_detail(row.detail)
        events.append(
            {
                "id": row.id,
                "timestamp": as_utc(row.timestamp, zone),
                "event_type": row.event_type,
                "actor_id": row.actor_id,
                "actor_role": row.actor_role,
                "resource_type": row.resource_type,
                "resource_id": row.resource_id,
                "action": row.action,
                "success": (row.success or "").lower() == "true",
                "clinic_id": _clinic_id(row, detail),
                "detail_redacted": detail,
            }
        )
    return {"total": total, "page": page, "limit": limit, "events": events}
