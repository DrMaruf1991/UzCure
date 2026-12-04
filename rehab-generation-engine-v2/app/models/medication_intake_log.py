"""Per-dose intake log for patient medications.

Each row is one "I took my dose" event. Used for adherence and
"taken today" computation. Doctor can also reset/audit.
"""

from sqlalchemy import Column, Date, Integer, ForeignKey, DateTime, Index, String, UniqueConstraint
from sqlalchemy.sql import func

from app.db.database import Base


class MedicationIntakeLog(Base):
    __tablename__ = "medication_intake_logs"
    __table_args__ = (
        Index(
            "ix_medication_intake_logs_patient_taken",
            "patient_id",
            "taken_at",
        ),
        UniqueConstraint(
            "medication_id",
            "intake_date",
            "slot",
            name="uq_medication_intake_logs_med_slot_date",
        ),
    )

    id = Column(Integer, primary_key=True, index=True)
    medication_id = Column(
        Integer,
        ForeignKey("patient_medications.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    patient_id = Column(
        Integer,
        ForeignKey("patients.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    clinic_id = Column(
        Integer,
        ForeignKey("clinics.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    # Scheduled slot label (HH:MM) for the dose this intake fulfils.
    # Empty string for ad-hoc/legacy intakes (pre-slot model).
    slot = Column(String(5), nullable=False, server_default="")
    # Local date the dose belongs to (clinic timezone, GMT+5).
    intake_date = Column(Date, nullable=False, server_default=func.current_date())
    taken_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
    # taken | skipped — patient deliberately skipped a dose vs. took it.
    status = Column(String(10), nullable=False, server_default="taken")
    created_at = Column(DateTime(timezone=True), server_default=func.now())
