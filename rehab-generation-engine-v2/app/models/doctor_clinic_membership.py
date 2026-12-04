from sqlalchemy import (
    Boolean,
    Column,
    DateTime,
    ForeignKey,
    Integer,
    String,
    UniqueConstraint,
    CheckConstraint,
)
from sqlalchemy.sql import func
from app.db.database import Base


class DoctorClinicMembership(Base):
    __tablename__ = "doctor_clinic_memberships"
    __table_args__ = (
        UniqueConstraint("doctor_user_id", "clinic_id", name="uq_doctor_clinic_membership"),
        # INVARIANT, enforced by the DB on every write: an 'active' membership has
        # not left (left_at IS NULL). get_active_doctor_membership authorizes
        # clinic actions on status='active' alone, so a stale 'active' row with a
        # set left_at would let a departed/suspended doctor keep acting. The code
        # sets the two together; this makes that inconsistency impossible.
        CheckConstraint(
            "status <> 'active' OR left_at IS NULL",
            name="ck_membership_active_not_left",
        ),
    )

    id = Column(Integer, primary_key=True, index=True)
    doctor_user_id = Column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    clinic_id = Column(
        Integer, ForeignKey("clinics.id", ondelete="CASCADE"), nullable=False, index=True
    )
    status = Column(
        String(20), default="active", nullable=False, index=True
    )  # invited | active | suspended | left
    initiated_by = Column(String(20), default="admin", nullable=False)  # admin | doctor
    title = Column(String(100), nullable=True)
    employment_type = Column(
        String(30), default="employee", nullable=False
    )  # employee | contractor | consultant | visiting
    is_primary_membership = Column(Boolean, default=False, nullable=False)
    invited_by_user_id = Column(Integer, ForeignKey("users.id"), nullable=True, index=True)
    joined_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    left_at = Column(DateTime(timezone=True), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)

    def __repr__(self) -> str:
        return f"<DoctorClinicMembership(doctor={self.doctor_user_id}, clinic={self.clinic_id}, status={self.status})>"
