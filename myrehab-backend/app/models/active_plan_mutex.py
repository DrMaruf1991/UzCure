"""
Active Plan Mutex — v6.1 Table 30
Prevents concurrent plan generation for same patient. 30s TTL lock.
"""

from sqlalchemy import Column, Integer, DateTime, ForeignKey
from sqlalchemy.dialects.postgresql import UUID
from app.db.database import Base


class ActivePlanMutex(Base):
    __tablename__ = "active_plan_mutex"

    patient_id = Column(Integer, primary_key=True)
    # Tenancy denormalization (migration v947_tenancy_denorm_batch3): clinic_id
    # for direct clinic-scoped filtering. nullable=True to match the migration
    # (NOT NULL deferred until backfill). Added so the ORM model the test harness
    # builds via create_all matches the real (migration-built) schema.
    clinic_id = Column(
        Integer, ForeignKey("clinics.id", ondelete="CASCADE"), nullable=True, index=True
    )
    active_plan_id = Column(UUID(as_uuid=True), nullable=True)
    generation_lock_until = Column(DateTime(timezone=True), nullable=True)
    locked_by_user_id = Column(Integer, nullable=True)
    locked_at = Column(DateTime(timezone=True), nullable=True)
