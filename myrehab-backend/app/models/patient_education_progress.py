"""Patient-specific read tracking for education registry entries."""

from sqlalchemy import Column, Integer, DateTime, ForeignKey, UniqueConstraint
from sqlalchemy.sql import func

from app.db.database import Base


class PatientEducationProgress(Base):
    __tablename__ = "patient_education_progress"
    __table_args__ = (
        UniqueConstraint(
            "patient_id", "education_entry_id", name="uq_patient_education_progress_entry"
        ),
    )

    id = Column(Integer, primary_key=True, index=True)
    patient_id = Column(
        Integer, ForeignKey("patients.id", ondelete="CASCADE"), nullable=False, index=True
    )
    education_entry_id = Column(
        Integer, ForeignKey("education_registry.id", ondelete="CASCADE"), nullable=False, index=True
    )
    read_count = Column(Integer, nullable=False, default=1)
    first_read_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
    last_read_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
    updated_at = Column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )
