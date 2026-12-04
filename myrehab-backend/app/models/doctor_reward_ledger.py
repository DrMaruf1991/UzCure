"""Doctor subscription reward ledger — backend-authoritative audit trail."""

from decimal import Decimal

from sqlalchemy import (
    Column,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import relationship
from sqlalchemy.sql import func

from app.db.database import Base


class DoctorRewardLedger(Base):
    """One row per idempotent doctor/patient/subscription-period reward calculation."""

    __tablename__ = "doctor_reward_ledger"
    __table_args__ = (
        UniqueConstraint("idempotency_key", name="uq_doctor_reward_ledger_idempotency"),
        Index("ix_doctor_reward_ledger_doctor_clinic", "doctor_id", "clinic_id"),
        Index("ix_doctor_reward_ledger_patient", "patient_id"),
    )

    id = Column(Integer, primary_key=True, index=True)
    clinic_id = Column(Integer, ForeignKey("clinics.id"), nullable=False, index=True)
    # Nullable for audit-only excluded rows (e.g. enterprise plan) with no assignment.
    doctor_id = Column(Integer, ForeignKey("users.id"), nullable=True, index=True)
    patient_id = Column(Integer, ForeignKey("patients.id"), nullable=False, index=True)

    subscription_id = Column(Integer, nullable=True)
    subscription_reference = Column(String(120), nullable=True)
    subscription_member_id = Column(String(64), nullable=True)

    subscription_period_start = Column(DateTime(timezone=True), nullable=False)
    subscription_period_end = Column(DateTime(timezone=True), nullable=False)

    gross_subscription_amount = Column(Numeric(18, 2), nullable=False, default=Decimal("0"))
    net_eligible_subscription_revenue = Column(Numeric(18, 2), nullable=True)
    allocated_patient_revenue = Column(Numeric(18, 2), nullable=True)
    currency = Column(String(8), nullable=False, default="UZS")
    reward_rate = Column(Numeric(8, 6), nullable=False, default=Decimal("0.33"))
    calculated_reward_amount = Column(Numeric(18, 2), nullable=False, default=Decimal("0"))
    points_awarded = Column(Integer, nullable=True)

    plan_type = Column(String(40), nullable=False, default="individual")
    event_type = Column(String(32), nullable=False, default="payment")

    eligibility_status = Column(String(32), nullable=False, default="pending")
    compliance_status = Column(String(32), nullable=False, default="pending")
    payout_status = Column(String(32), nullable=False, default="pending")

    excluded_reason = Column(String(255), nullable=True)
    calculation_basis = Column(String(120), nullable=True)
    calculation_reason = Column(Text, nullable=True)
    idempotency_key = Column(String(768), nullable=False)

    # WHICH effective-dated policy produced this row (v7 22). `reward_rate`
    # above already preserves the number, which is what keeps historical
    # payments correct when policy changes -- but a number alone cannot answer
    # "under what rule, set by whom, from when". Nullable because rows written
    # before v1076 were calculated under a module constant, and pointing them
    # at the seeded rule would assert a link that was never made.
    billing_rule_id = Column(
        Integer, ForeignKey("billing_rules.id", ondelete="SET NULL"), nullable=True, index=True
    )

    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at = Column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )

    doctor = relationship("User", foreign_keys=[doctor_id], lazy="joined")
    patient = relationship("Patient", foreign_keys=[patient_id], lazy="joined")
