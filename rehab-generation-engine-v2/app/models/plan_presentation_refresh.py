"""One explicit, bounded refresh of the presentations of an edited master."""

from sqlalchemy import (
    Column,
    String,
    Integer,
    DateTime,
    ForeignKey,
    CheckConstraint,
    UniqueConstraint,
    Index,
)
from sqlalchemy.sql import func
from app.core.encryption import EncryptedJSON
from app.db.database import Base


class PlanPresentationRefresh(Base):
    __tablename__ = "plan_presentation_refreshes"
    __table_args__ = (
        UniqueConstraint("job_id", "master_revision", name="uq_presentation_refresh_master"),
        UniqueConstraint("job_id", "idempotency_hash", name="uq_presentation_refresh_request"),
        CheckConstraint(
            "status IN ('queued','running','succeeded','failed','stale','expired')",
            name="ck_presentation_refresh_status",
        ),
        Index("ix_presentation_refresh_queue", "status", "created_at"),
    )
    id = Column(String(32), primary_key=True)
    job_id = Column(
        String(36),
        ForeignKey("plan_generation_jobs.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    clinic_id = Column(Integer, nullable=False)
    doctor_id = Column(Integer, nullable=False)
    master_revision = Column(String(64), nullable=False)
    idempotency_hash = Column(String(64), nullable=False)
    status = Column(String(16), nullable=False, default="queued")
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
    deadline_at = Column(DateTime(timezone=True), nullable=False)
    completed_at = Column(DateTime(timezone=True), nullable=True)
    heartbeat_at = Column(DateTime(timezone=True), nullable=True)
    claim_token = Column(String(32), nullable=True)
    worker_id = Column(String(100), nullable=True)
    attempt_count = Column(Integer, nullable=False, default=0)
    master_snapshot = Column(EncryptedJSON, nullable=False)
    result_snapshot = Column(EncryptedJSON, nullable=True)
    error_code = Column(String(80), nullable=True)
