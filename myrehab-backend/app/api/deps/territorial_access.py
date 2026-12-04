"""Territorial basis for patient access.

Nurse access was visit-scoped: `assert_patient_access` granted a nurse a patient
only when a `nurse_visits` row already named her. That is unreachable for the
workflow this system exists to support. A patient from a rural catchment enrols
while being treated in Tashkent; no visit exists yet; the territorial nurse
therefore cannot see the patient, and so cannot create the first visit. The
patient is invisible to the team that owns their territory until someone else
manually books a visit — which is precisely the gap that loses people to
follow-up.

This module supplies the missing basis. It is deliberately NOT "the patient
lives in your area". An address is not authorisation. A grant requires all of:

  1. an ACTIVE territorial assignment for the patient — someone has actually
     been made responsible, and exactly one team holds that responsibility;
  2. an ORGANISATIONAL relationship — the requester is a current member of the
     organisation that holds the assignment, in a role whose scope covers the
     request, or is the named holder, or is formally covering for the holder;
  3. a ROLE whose scope includes community follow-up.

Membership must be effective now: a nurse who has left the organisation, or
whose cover period has ended, loses access without anyone editing assignments.

Scope is returned rather than assumed. The caller decides what to disclose,
because a patronage nurse and a family doctor need different slices of the same
record and "may access" is not "may see everything".
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Literal, Optional

from sqlalchemy import or_
from sqlalchemy.orm import Session

from app.models.territory import CareOrganizationMember, TerritorialAssignment

# Roles whose duties include community follow-up. A specialist reaches patients
# through their clinical assignment, not through territory, so `doctor` is
# absent by design.
TERRITORIAL_ROLES: dict[str, str] = {
    "nurse": "patronage_nurse",
    "gp": "gp",
}

AccessScope = Literal["patronage_nurse", "gp"]


@dataclass(frozen=True)
class TerritorialGrant:
    """Why access was granted, so the caller can shape and audit the response."""

    assignment_id: int
    organization_id: int
    territory_id: int
    scope: AccessScope
    # "named_holder" | "organization_member" | "covering"
    basis: str


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _membership_is_current(member: CareOrganizationMember, now: datetime) -> bool:
    """Effective-dated membership, evaluated defensively.

    Rows may carry naive datetimes depending on the backend, so a naive value is
    read as UTC rather than raising or being silently treated as "not current" —
    losing access because of a timezone detail would be a safety problem, and
    granting it because of one would be a security problem. Comparing in UTC is
    the only reading that is correct in both directions.
    """
    if not member.is_active:
        return False

    def _utc(value: Optional[datetime]) -> Optional[datetime]:
        if value is None:
            return None
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)

    starts = _utc(member.effective_from)
    ends = _utc(member.effective_to)
    if starts and starts > now:
        return False
    if ends and ends <= now:
        return False
    return True


def territorial_grant(
    db: Session, *, user_id: int, role: str, patient_id: int
) -> Optional[TerritorialGrant]:
    """Return the grant that authorises this user for this patient, or None.

    None means "no territorial basis"; the caller must then fall through to its
    other rules and ultimately deny. This function never raises for an ordinary
    denial, because it is one input to an access decision rather than the whole
    decision.
    """
    scope = TERRITORIAL_ROLES.get(role)
    if scope is None:
        return None

    assignment = (
        db.query(TerritorialAssignment)
        .filter(
            TerritorialAssignment.patient_id == patient_id,
            TerritorialAssignment.status == "active",
        )
        .first()
    )
    if assignment is None:
        return None

    named_holder_id = (
        assignment.nurse_user_id if scope == "patronage_nurse" else assignment.gp_user_id
    )

    # Membership in the holding organisation, in the matching role. Fetched even
    # for the named holder: someone who has left the organisation must not keep
    # access merely because an old assignment still carries their name.
    memberships = (
        db.query(CareOrganizationMember)
        .filter(
            CareOrganizationMember.organization_id == assignment.organization_id,
            CareOrganizationMember.member_role == scope,
            or_(
                CareOrganizationMember.user_id == user_id,
                CareOrganizationMember.covering_for_user_id == named_holder_id
                if named_holder_id is not None
                else False,
            ),
        )
        .all()
    )

    now = _now()
    own = [m for m in memberships if m.user_id == user_id and _membership_is_current(m, now)]
    if not own:
        return None

    if named_holder_id == user_id:
        basis = "named_holder"
    elif (
        any(m.covering_for_user_id == named_holder_id for m in own) and named_holder_id is not None
    ):
        basis = "covering"
    else:
        # A current member of the responsible organisation, in the right role.
        # This is what keeps the service running when the named holder is absent
        # and nobody has recorded formal cover.
        basis = "organization_member"

    return TerritorialGrant(
        assignment_id=assignment.id,
        organization_id=assignment.organization_id,
        territory_id=assignment.territory_id,
        scope=scope,  # type: ignore[arg-type]
        basis=basis,
    )


def has_territorial_access(db: Session, *, user_id: int, role: str, patient_id: int) -> bool:
    """Boolean form, for guards that only need yes or no."""
    return territorial_grant(db, user_id=user_id, role=role, patient_id=patient_id) is not None
