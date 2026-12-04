"""Short-lived, cross-instance media capacity reservations; no downloaded bytes."""

from sqlalchemy import Column, DateTime, ForeignKey, Index, Integer, String
from app.db.database import Base


class PlanMediaImport(Base):
    __tablename__ = "plan_media_imports"
    __table_args__ = (Index("ix_plan_media_import_scope", "doctor_id", "job_id", "expires_at"),)
    id = Column(String(36), primary_key=True)
    # Indexed for the cascade from plan_generation_jobs (v1211).
    job_id = Column(
        String(36), ForeignKey("plan_generation_jobs.id", ondelete="CASCADE"), nullable=False, index=True
    )
    clinic_id = Column(Integer, nullable=False)
    doctor_id = Column(Integer, nullable=False)
    expires_at = Column(DateTime(timezone=True), nullable=False)
