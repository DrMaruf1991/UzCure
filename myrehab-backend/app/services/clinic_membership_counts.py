"""Counts of clinic members by role, from doctor_clinic_memberships.

The membership table scopes clinic administrators as well as doctors (the name is
historical). Counting its active rows as "doctors" over-counted every clinic by its
administrators and by deactivated doctor accounts, and disagreed with the clinic's
own statistics (clinic_admin.py get_clinic_stats -> _active_doctor_memberships).

One definition for every such count: an ACTIVE membership whose user is ACTIVE and has
the role being counted. tests/unit/test_clinic_membership_counts_guard.py fails if an
endpoint counts membership rows directly again.
"""

from __future__ import annotations

from typing import Iterable, Optional

from sqlalchemy import func
from sqlalchemy.orm import Session

from app.models.doctor_clinic_membership import DoctorClinicMembership
from app.models.user import User


def active_member_counts(
    db: Session, role: str, clinic_ids: Optional[Iterable[int]] = None
) -> dict[int, int]:
    """clinic_id -> number of active members with `role` (active user accounts only)."""
    query = (
        db.query(DoctorClinicMembership.clinic_id, func.count(DoctorClinicMembership.id))
        .join(User, User.id == DoctorClinicMembership.doctor_user_id)
        .filter(
            DoctorClinicMembership.status == "active",
            User.role == role,
            User.is_active.is_(True),
        )
    )
    if clinic_ids is not None:
        ids = list(clinic_ids)
        if not ids:
            return {}
        query = query.filter(DoctorClinicMembership.clinic_id.in_(ids))
    return {
        int(clinic_id): int(count)
        for clinic_id, count in query.group_by(DoctorClinicMembership.clinic_id).all()
    }


def active_doctor_counts(db: Session, clinic_ids: Optional[Iterable[int]] = None) -> dict[int, int]:
    return active_member_counts(db, "doctor", clinic_ids)


def active_clinic_admin_counts(
    db: Session, clinic_ids: Optional[Iterable[int]] = None
) -> dict[int, int]:
    return active_member_counts(db, "clinic_admin", clinic_ids)
