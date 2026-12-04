"""D-13 consolidation: shared query helpers for doctor-scoped listings.

The ``GET /api/plans/pending`` (mobile) and ``GET /doctor/approvals``
(dashboard) endpoints both start with "fetch this doctor's assigned
patients for this clinic, then list their plans". Response shapes differ
between the two consumers so full merging would break API contracts, but
the upstream query is identical and belongs in one place.
"""

from __future__ import annotations

from typing import Dict, List

from sqlalchemy.orm import Session

from app.models.doctor_patient import DoctorPatient, active_assignment_filter
from app.models.patient import Patient
from app.models.user import User


def get_assigned_patient_ids(
    db: Session,
    *,
    doctor_id: int,
    clinic_id: int,
    active_only: bool = True,
    require_enrolled_patient: bool = False,
) -> List[int]:
    """Return patient IDs assigned to ``doctor_id`` inside ``clinic_id``.

    Args:
        active_only: restrict to LIVE assignments. Defaults to True because
            this is an authorization scope and the safe behaviour must not be
            opt-in. It defaulted to False, and `/api/plans/pending` inherited
            that: measured against production 2026-07-27 the loose scope
            returned 98 patients where the guarded one returns 82, including a
            patient whose nine assignments had all ended. Pass False explicitly
            for analytics that genuinely want historical assignments.
        require_enrolled_patient: when True, require the patient row to have
            ``enrollment_status='active'`` and match the same clinic (matches
            the dashboard query). Mobile's /pending does not filter on this.
    """
    query = db.query(DoctorPatient.patient_id).filter(
        DoctorPatient.doctor_id == doctor_id,
        DoctorPatient.clinic_id == clinic_id,
    )
    if active_only:
        query = query.filter(active_assignment_filter())
    if require_enrolled_patient:
        query = query.join(Patient, Patient.id == DoctorPatient.patient_id).filter(
            Patient.clinic_id == clinic_id,
            Patient.enrollment_status == "active",
        )
    return [row.patient_id for row in query.all()]


def get_assigned_patient_name_map(
    db: Session,
    *,
    doctor_id: int,
    clinic_id: int,
) -> Dict[int, str]:
    """Return ``{patient_id: display_name}`` for the dashboard endpoint.

    Uses the strict dashboard filter (active assignments + enrolled patients)
    and falls back to ``f"Patient #{id}"`` when the name column is blank.
    """
    rows = (
        db.query(DoctorPatient.patient_id, User.encrypted_full_name.label("name"))
        .join(Patient, Patient.id == DoctorPatient.patient_id)
        .outerjoin(User, User.id == Patient.user_id)
        .filter(
            active_assignment_filter(doctor_id=doctor_id, clinic_id=clinic_id),
            Patient.clinic_id == clinic_id,
            Patient.enrollment_status == "active",
        )
        .all()
    )
    return {row.patient_id: (row.name or f"Patient #{row.patient_id}") for row in rows}
