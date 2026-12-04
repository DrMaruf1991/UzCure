"""
Plan Delivery Confirmation - v6.1
Tracks delivery -> opened -> read_time -> acknowledged lifecycle.
"""

from sqlalchemy import Column, Integer, String, DateTime, ForeignKey, Index
from sqlalchemy.sql import func
from app.db.database import Base


class PlanDeliveryConfirmation(Base):
    __tablename__ = "plan_delivery_confirmation"
    # IDENTITY, enforced by the DB (v1211): one delivery lifecycle per (plan,
    # patient). Writers insert-if-absent on this key; readers may take the row.
    __table_args__ = (
        Index("uq_plan_delivery_confirmation_plan_patient", "plan_id", "patient_id", unique=True),
    )

    id = Column(Integer, primary_key=True, index=True)
    plan_id = Column(Integer, ForeignKey("rehab_plans.id", ondelete="CASCADE"), nullable=False, index=True)
    patient_id = Column(Integer, ForeignKey("patients.id"), nullable=False, index=True)

    # Tenancy denormalization (migration v947_tenancy_denorm_batch3): nullable=True
    # to match the migration (NOT NULL deferred until backfill completes). Written
    # by the deliver path; ORM model historically omitted it.
    clinic_id = Column(
        Integer, ForeignKey("clinics.id", ondelete="CASCADE"), nullable=True, index=True
    )
    delivered_at = Column(DateTime(timezone=True), server_default=func.now())
    opened_at = Column(DateTime(timezone=True), nullable=True)
    read_time_seconds = Column(Integer, nullable=True)
    acknowledged_at = Column(DateTime(timezone=True), nullable=True)
    language_viewed = Column(String(35), nullable=True)
    device_type = Column(String(30), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
