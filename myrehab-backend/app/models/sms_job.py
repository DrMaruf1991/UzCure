"""SMS outbox job model for reliable async delivery."""

from datetime import datetime, timezone

from sqlalchemy import Column, DateTime, Integer, String, Text, Index

from app.core.encryption import EncryptedString
from app.db.database import Base


class SMSJob(Base):
    __tablename__ = "sms_jobs"
    __table_args__ = (
        Index("ix_sms_jobs_status_next_retry", "status", "next_retry_at"),
        Index("ix_sms_jobs_dedupe_key", "dedupe_key", unique=True),
    )

    id = Column(Integer, primary_key=True, index=True)
    # PHI at rest. v1058 encrypted the stored values; this column type is what
    # DECRYPTS them on read. Shipping the migration without this is what broke
    # SMS delivery — the app read `gAAAAABqddhZ...` as a phone number — and it is
    # the same failure v951 made (columns the model layer never adopted).
    # Not indexed: an index cannot serve an equality lookup on ciphertext, and
    # there are no lookups on this column (verified: 0 query sites). v1058 drops
    # the old index.
    phone = Column(EncryptedString(512), nullable=False)
    message = Column(Text, nullable=True)  # SECURITY: Nullable for template-based approach
    template_name = Column(String(100), nullable=True)
    template_params = Column(
        Text, nullable=True
    )  # SECURITY: JSON params for template (cleared after send)

    status = Column(String(20), nullable=False, default="queued", index=True)
    attempts = Column(Integer, nullable=False, default=0)
    max_attempts = Column(Integer, nullable=False, default=5)

    next_retry_at = Column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(timezone.utc)
    )
    sent_at = Column(DateTime(timezone=True), nullable=True)

    provider_request_id = Column(String(100), nullable=True)
    provider_response = Column(Text, nullable=True)
    last_error = Column(Text, nullable=True)

    dedupe_key = Column(String(200), nullable=True)

    created_at = Column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(timezone.utc)
    )
    updated_at = Column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
    )
