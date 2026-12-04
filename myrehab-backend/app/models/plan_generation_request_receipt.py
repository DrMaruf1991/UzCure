"""Durable submission intents, independent of shared in-flight clinical work."""

from datetime import datetime, timezone

from sqlalchemy import Column, DateTime, ForeignKey, Integer, String

from app.db.database import Base


class PlanGenerationRequestReceipt(Base):
    __tablename__ = "plan_generation_request_receipts"

    clinic_id = Column(Integer, primary_key=True)
    doctor_id = Column(Integer, primary_key=True)
    key_sha256 = Column(String(64), primary_key=True)
    patient_id = Column(Integer, nullable=False)
    client_request_hash = Column(String(64), nullable=False)
    request_hash = Column(String(64), nullable=False)
    job_id = Column(
        String(36),
        ForeignKey("plan_generation_jobs.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    created_at = Column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(timezone.utc)
    )
