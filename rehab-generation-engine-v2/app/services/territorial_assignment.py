"""Deterministic materialization of community-care responsibility.

This service contains no geographic or clinical inference.  It creates an
assignment only when the patient's persisted ``region_code`` resolves to one
active territory and that territory has exactly one active serving
organization.  Ambiguity and missing configuration fail closed.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Literal

from sqlalchemy.orm import Session

from app.models.audit_log import AuditLog
from app.models.patient import Patient
from app.models.territory import (
    CareOrganization,
    CareOrganizationMember,
    TerritorialAssignment,
    TerritorialAssignmentEvent,
    Territory,
)


AssignmentStatus = Literal[
    "created",
    "existing",
    "patient_missing",
    "region_missing",
    "territory_unresolved",
    "organization_unresolved",
]


@dataclass(frozen=True)
class AssignmentResolution:
    status: AssignmentStatus
    assignment_id: int | None = None


def _unresolved(
    db: Session, *, status: AssignmentStatus, patient_id: int, actor_user_id: int
) -> AssignmentResolution:
    db.add(
        AuditLog(
            event_type="territorial_assignment_resolution",
            actor_id=actor_user_id,
            actor_role="doctor",
            resource_type="patient",
            resource_id=str(patient_id),
            action="resolve",
            detail=f"status={status}; trigger=plan_delivered",
            success="false",
        )
    )
    db.flush()
    return AssignmentResolution(status)


def _utc(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def _current_member_id(
    db: Session, *, organization_id: int, member_role: str, now: datetime
) -> int | None:
    members = (
        db.query(CareOrganizationMember)
        .filter(
            CareOrganizationMember.organization_id == organization_id,
            CareOrganizationMember.member_role == member_role,
            CareOrganizationMember.is_active.is_(True),
        )
        .all()
    )
    current = [
        member
        for member in members
        if (_utc(member.effective_from) is None or _utc(member.effective_from) <= now)
        and (_utc(member.effective_to) is None or _utc(member.effective_to) > now)
    ]
    return current[0].user_id if len(current) == 1 else None


def ensure_assignment_for_delivered_plan(
    db: Session, *, patient_id: int, actor_user_id: int, now: datetime | None = None
) -> AssignmentResolution:
    """Create the patient's territorial chain of custody when unambiguous.

    The caller owns the transaction.  No commit occurs here, allowing plan
    delivery, responsibility creation, and its event to succeed or roll back
    together.
    """
    existing = (
        db.query(TerritorialAssignment)
        .filter(
            TerritorialAssignment.patient_id == patient_id,
            TerritorialAssignment.status == "active",
        )
        .first()
    )
    if existing is not None:
        return AssignmentResolution("existing", existing.id)

    patient = db.query(Patient).filter(Patient.id == patient_id).first()
    if patient is None:
        return _unresolved(
            db,
            status="patient_missing",
            patient_id=patient_id,
            actor_user_id=actor_user_id,
        )
    region_code = str(patient.region_code or "").strip()
    if not region_code:
        return _unresolved(
            db,
            status="region_missing",
            patient_id=patient_id,
            actor_user_id=actor_user_id,
        )

    territories = (
        db.query(Territory)
        .filter(Territory.code == region_code, Territory.is_active.is_(True))
        .all()
    )
    if len(territories) != 1:
        return _unresolved(
            db,
            status="territory_unresolved",
            patient_id=patient_id,
            actor_user_id=actor_user_id,
        )
    territory = territories[0]

    organizations = (
        db.query(CareOrganization)
        .filter(
            CareOrganization.territory_id == territory.id,
            CareOrganization.is_active.is_(True),
        )
        .all()
    )
    if len(organizations) != 1:
        return _unresolved(
            db,
            status="organization_unresolved",
            patient_id=patient_id,
            actor_user_id=actor_user_id,
        )
    organization = organizations[0]
    resolved_at = now or datetime.now(timezone.utc)

    assignment = TerritorialAssignment(
        patient_id=patient_id,
        territory_id=territory.id,
        organization_id=organization.id,
        gp_user_id=_current_member_id(
            db, organization_id=organization.id, member_role="gp", now=resolved_at
        ),
        nurse_user_id=_current_member_id(
            db,
            organization_id=organization.id,
            member_role="patronage_nurse",
            now=resolved_at,
        ),
        handover_state="treatment_center",
        status="active",
        resolved_by="region_code",
        effective_from=resolved_at,
        created_by_user_id=actor_user_id,
        created_at=resolved_at,
    )
    db.add(assignment)
    db.flush()
    db.add(
        TerritorialAssignmentEvent(
            assignment_id=assignment.id,
            patient_id=patient_id,
            event_type="created",
            new_value="treatment_center",
            reason="plan_delivered_region_code_resolution",
            actor_user_id=actor_user_id,
            happened_at=resolved_at,
        )
    )
    db.flush()
    return AssignmentResolution("created", assignment.id)
