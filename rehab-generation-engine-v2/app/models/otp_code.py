from datetime import datetime, timezone
from sqlalchemy import Boolean, Column, DateTime, Integer, String
from app.db.database import Base


class OTPCode(Base):
    __tablename__ = "otp_codes"

    id = Column(String, primary_key=True)
    phone_hash = Column(String(64), nullable=False, index=True)
    code = Column(String(64), nullable=False)  # SHA-256 hash, not plaintext
    created_at = Column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False
    )
    expires_at = Column(DateTime(timezone=True), nullable=False)
    used = Column(Boolean, default=False, nullable=False)
    # Failed-verification counter for DB-path brute-force lockout (mirrors the
    # in-memory fallback's MAX_ATTEMPTS gate).
    attempts = Column(Integer, default=0, nullable=False, server_default="0")

    def __repr__(self) -> str:
        return f"<OTPCode(id={self.id}, used={self.used})>"
