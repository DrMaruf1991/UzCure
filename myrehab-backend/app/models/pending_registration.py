from datetime import datetime, timezone
from sqlalchemy import Boolean, Column, DateTime, Integer, String, event
from app.db.database import Base
from app.core.encryption import EncryptedString, hash_field


class PendingRegistration(Base):
    __tablename__ = "pending_registrations"

    id = Column(String(36), primary_key=True)
    phone = Column(EncryptedString(512), nullable=False)
    phone_hash = Column(String(64), index=True, nullable=True)
    role = Column(String(20), nullable=False)
    full_name = Column(EncryptedString(512), nullable=False)
    password_hash = Column(String(255), nullable=False)
    otp_hash = Column(String(64), nullable=False)
    otp_expires_at = Column(DateTime(timezone=True), nullable=False)
    attempts = Column(Integer, default=0, nullable=False)
    is_verified = Column(Boolean, default=False, nullable=False)
    created_at = Column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        nullable=False,
    )
    updated_at = Column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
        nullable=False,
    )
    verified_at = Column(DateTime(timezone=True), nullable=True)

    def __repr__(self) -> str:
        return f"<PendingRegistration(id={self.id}, verified={self.is_verified})>"


@event.listens_for(PendingRegistration, "before_insert")
@event.listens_for(PendingRegistration, "before_update")
def _populate_phone_hash(mapper, connection, target):
    target.phone_hash = hash_field(target.phone) if target.phone else None
