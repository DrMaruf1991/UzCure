"""Security audit logging for privileged administrative mutations.

This generalizes the per-handler audit pattern (originally inline in
``app/api/endpoints/cross_clinic.py``) so that *every* privileged admin /
clinic-admin state mutation writes a row to the canonical ``audit_logs`` table
(the :class:`app.models.audit_log.AuditLog` model).

Design contract:
  * **Best-effort and non-fatal.** An audit-write failure is logged and
    swallowed; it must never affect the administrative action itself. This
    mirrors the existing ``cross_clinic._audit`` behaviour.
  * **Records the security 5W:** WHO (``actor_id`` / ``actor_role``), WHAT
    (``action`` + ``resource_type``), WHOM (``resource_id``), WHEN (timestamp,
    via the model's server-side default) and SUCCESS.
  * **No PHI in ``detail``.** Callers pass identifiers and short action
    descriptions only -- never patient names, contact details, or clinical
    content. ``resource_id`` is an opaque id, not a name.

The recurrence gate in ``tests/api/test_admin_audit_coverage.py`` asserts that
every privileged mutating admin/clinic_admin route calls this helper (or is in a
reviewed, justified allowlist), so the "privileged mutation without an audit
trail" bug class cannot silently reappear.
"""

from __future__ import annotations

import logging
from typing import Any, Optional

from sqlalchemy.orm import Session

logger = logging.getLogger(__name__)


def _client_ip(request: Any) -> Optional[str]:
    """Best-effort extraction of the caller IP from a Starlette/FastAPI request."""
    try:
        if request is None:
            return None
        client = getattr(request, "client", None)
        host = getattr(client, "host", None)
        return str(host) if host else None
    except Exception:  # pragma: no cover - never let IP extraction break auditing
        return None


def record_admin_action(
    db: Session,
    *,
    actor: Any,
    action: str,
    resource_type: str,
    resource_id: Any = None,
    detail: Optional[str] = None,
    success: bool = True,
    request: Any = None,
) -> None:
    """Write one security audit row for a privileged administrative mutation.

    Non-fatal by contract: this function never raises. On any failure it rolls
    back its own pending audit insert (leaving the caller's already-committed
    action untouched) and logs a warning.

    Args:
        db: The request's SQLAlchemy session (the action is expected to already
            be committed; this writes the audit row in a separate commit).
        actor: The authenticated admin/clinic-admin user (anything exposing
            ``id`` and ``role``); ``None`` is tolerated (records an anonymous
            actor, e.g. for a rejected/unauthenticated attempt).
        action: Short verb, e.g. ``"create"``, ``"update"``, ``"delete"``,
            ``"verify"``, ``"assign"``, ``"topup"``.
        resource_type: The kind of resource acted on, e.g. ``"user"``,
            ``"doctor"``, ``"patient"``, ``"clinic"``, ``"clinic_admin"``.
        resource_id: Opaque identifier of the affected resource (never a name).
        detail: Optional short, PHI-free description.
        success: Whether the action succeeded.
        request: Optional FastAPI ``Request`` for IP capture.
    """
    _record_event(
        db,
        event_type=f"admin.{resource_type}.{action}",
        actor=actor,
        action=action,
        resource_type=resource_type,
        resource_id=resource_id,
        detail=detail,
        success=success,
        request=request,
    )


def record_auth_event(
    db: Session,
    *,
    action: str,
    user: Any = None,
    detail: Optional[str] = None,
    success: bool = True,
    request: Any = None,
) -> None:
    """Write one security audit row for an authentication event.

    Covers login success, login failure, login denial (deactivated account),
    and logout. Rows land in the hash-chained ``audit_logs`` table, so auth
    history becomes tamper-evident (see app/services/audit_chain.py,
    SECURITY_CHAIN). PHI-free by contract: never pass the phone number or any
    credential in ``detail`` — reasons and opaque ids only.

    Args:
        action: ``"login"`` or ``"logout"``.
        user: The matched user if one exists (failed logins for unknown
            identifiers pass ``None`` — recording which phone was tried would
            leak PHI).
        detail: Short PHI-free reason, e.g. ``"invalid_credentials"``.
        success: Whether authentication succeeded.
        request: Optional FastAPI ``Request`` for IP capture.
    """
    _record_event(
        db,
        event_type=f"auth.{action}",
        actor=user,
        action=action,
        resource_type="auth",
        resource_id=getattr(user, "id", None),
        detail=detail,
        success=success,
        request=request,
    )


def record_phi_read(
    db: Session,
    *,
    actor: Any,
    patient_id: Any,
    resource: str,
    detail: Optional[str] = None,
    request: Any = None,
) -> None:
    """Write one security audit row for a PHI read access.

    Records WHO (actor) read WHOSE (patient_id) protected health information
    and WHAT kind (resource, e.g. ``"patient"``, ``"medical_history"``). Rows
    land in the hash-chained ``audit_logs`` table so the access trail is
    tamper-evident. ``detail`` must stay PHI-free (identifiers only, never
    names or clinical content).
    """
    _record_event(
        db,
        event_type=f"phi.read.{resource}",
        actor=actor,
        action="read",
        resource_type=resource,
        resource_id=patient_id,
        detail=detail,
        success=True,
        request=request,
    )


def _record_event(
    db: Session,
    *,
    event_type: str,
    actor: Any,
    action: str,
    resource_type: str,
    resource_id: Any = None,
    detail: Optional[str] = None,
    success: bool = True,
    request: Any = None,
) -> None:
    """Shared best-effort writer: one row into ``audit_logs``, own commit,
    never raises (an audit failure must not affect the audited operation)."""
    try:
        from app.models.audit_log import AuditLog

        db.add(
            AuditLog(
                event_type=event_type,
                actor_id=getattr(actor, "id", None),
                actor_role=getattr(actor, "role", None),
                resource_type=resource_type,
                resource_id=str(resource_id) if resource_id is not None else None,
                action=action,
                detail=detail,
                ip_address=_client_ip(request),
                success="true" if success else "false",
            )
        )
        db.commit()
    except Exception as exc:  # pragma: no cover - audit is best-effort, never fatal
        try:
            db.rollback()
        except Exception:
            pass
        logger.warning(
            "audit write failed (%s actor=%s): %s",
            event_type,
            getattr(actor, "id", None),
            exc,
        )
