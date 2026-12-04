"""Bind persisted/displayed identity to the job's authoritative patient."""

from sqlalchemy.orm import Session

from app.features.plan_generation.domain.errors import PatientNotFound
from app.models.patient import Patient
from app.models.user import User


def bind_plan_patient_identity(
    db: Session, plan, *, patient_id: int | None, clinic_id: int
) -> None:
    if patient_id is None:
        plan.plan_metadata.patient_id = ""
        plan.plan_metadata.patient_name = ""
        return
    row = (
        db.query(Patient.id, User.encrypted_full_name.label("full_name"))
        .outerjoin(User, User.id == Patient.user_id)
        .filter(Patient.id == patient_id, Patient.clinic_id == clinic_id)
        .first()
    )
    if row is None:
        raise PatientNotFound("The generation patient is no longer available in this clinic.")
    # Clinical content stays unchanged. Neither an empty model placeholder nor
    # a model-supplied different identity is authoritative at this boundary.
    plan.plan_metadata.patient_id = str(row.id)
    plan.plan_metadata.patient_name = (row.full_name or "").strip()
