"""
Cross-Clinic Access Grant Model
===============================
Audited, revocable READ-ACROSS grant that lets one clinic (the "viewing" clinic)
read another clinic's (the "origin" clinic) clinical record for a SHARED patient
identity (same users.id), under the referral model.

This is a PRINCIPLED EXCEPTION to tenant isolation, not a weakening of it:
  * The default boundary (a clinic sees only its own patients) is unchanged.
  * Each grant is scoped to ONE patient, ONE origin clinic, ONE viewing clinic.
  * Each grant is attributable (granted_by_user_id) and revocable (revoked_at).
  * Read-across is READ-ONLY: the viewing clinic reads the origin Patient row;
    it always WRITES to its own enrollment (viewing_patient_id).

Schema parity note: this model is also created by create_all in the test harness,
so the columns here must match the migration (v1007_cross_clinic_access) exactly.
"""

from sqlalchemy import (
    Column,
    Integer,
    String,
    DateTime,
    ForeignKey,
    Index,
    UniqueConstraint,
)
from sqlalchemy.sql import func
from sqlalchemy.orm import relationship
from app.db.database import Base


class CrossClinicAccess(Base):
    __tablename__ = "cross_clinic_access"
    __table_args__ = (
        UniqueConstraint(
            "patient_user_id",
            "origin_clinic_id",
            "viewing_clinic_id",
            name="uq_cross_clinic_active_grant",
        ),
        Index("ix_cca_viewing_origin_patient", "viewing_clinic_id", "origin_patient_id"),
        Index("ix_cca_patient_user", "patient_user_id"),
        {"extend_existing": True},
    )

    id = Column(Integer, primary_key=True, index=True)

    patient_user_id = Column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )

    origin_clinic_id = Column(
        Integer, ForeignKey("clinics.id", ondelete="CASCADE"), nullable=False, index=True
    )
    origin_patient_id = Column(
        Integer, ForeignKey("patients.id", ondelete="CASCADE"), nullable=False, index=True
    )

    viewing_clinic_id = Column(
        Integer, ForeignKey("clinics.id", ondelete="CASCADE"), nullable=False, index=True
    )
    viewing_patient_id = Column(
        Integer, ForeignKey("patients.id", ondelete="SET NULL"), nullable=True, index=True
    )

    granted_by_user_id = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    granted_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    revoked_at = Column(DateTime(timezone=True), nullable=True)
    revoked_by_user_id = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    reason = Column(String(200), nullable=True)

    origin_patient = relationship("Patient", foreign_keys=[origin_patient_id], uselist=False)
    viewing_patient = relationship("Patient", foreign_keys=[viewing_patient_id], uselist=False)

    @property
    def is_active(self) -> bool:
        return self.revoked_at is None

    def __repr__(self) -> str:
        state = "active" if self.revoked_at is None else "revoked"
        return (
            f"<CrossClinicAccess(id={self.id}, user={self.patient_user_id}, "
            f"origin_clinic={self.origin_clinic_id}, viewing_clinic={self.viewing_clinic_id}, "
            f"{state})>"
        )
