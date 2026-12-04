"""Technical receipt of one explicit approval + activation transaction."""

from sqlalchemy import Column, DateTime, Float, ForeignKey, Integer, String
from app.db.database import Base


class PlanActivationReceipt(Base):
    __tablename__ = "plan_activation_receipts"

    job_id = Column(
        String(36), ForeignKey("plan_generation_jobs.id", ondelete="CASCADE"), primary_key=True
    )
    plan_id = Column(
        Integer, ForeignKey("rehab_plans.id", ondelete="CASCADE"), nullable=False, unique=True
    )
    patient_id = Column(Integer, ForeignKey("patients.id", ondelete="CASCADE"), nullable=False, index=True)
    doctor_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    clinic_id = Column(Integer, ForeignKey("clinics.id", ondelete="CASCADE"), nullable=False)
    reviewed_edit_count = Column(Integer, nullable=False)
    activated_edit_count = Column(Integer, nullable=False)
    request_digest = Column(String(64), nullable=False)
    version_number = Column(Float, nullable=False)
    approved_at = Column(DateTime(timezone=True), nullable=False)
    delivered_at = Column(DateTime(timezone=True), nullable=False)
    output_language = Column(String(10), nullable=False)
