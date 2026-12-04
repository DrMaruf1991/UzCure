from datetime import datetime, timedelta, timezone
import secrets

from sqlalchemy import Boolean, Column, DateTime, ForeignKey, Integer, String

from app.db.database import Base

SETUP_TOKEN_TTL_HOURS = 48


class PasswordSetupToken(Base):
    __tablename__ = "password_setup_tokens"

    id = Column(Integer, primary_key=True, index=True)
    token = Column(String(64), unique=True, nullable=False, index=True)
    user_id = Column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    is_used = Column(Boolean, nullable=False, default=False)
    created_at = Column(DateTime, nullable=False, default=lambda: datetime.now(timezone.utc))
    expires_at = Column(DateTime, nullable=False)
    used_at = Column(DateTime, nullable=True)

    @classmethod
    def create_for_user(cls, user_id: int) -> "PasswordSetupToken":
        return cls(
            token=secrets.token_urlsafe(24),
            user_id=user_id,
            expires_at=datetime.now(timezone.utc) + timedelta(hours=SETUP_TOKEN_TTL_HOURS),
        )

    def is_valid(self) -> bool:
        if self.is_used:
            return False
        expires = self.expires_at
        if expires.tzinfo is None:
            expires = expires.replace(tzinfo=timezone.utc)
        return datetime.now(timezone.utc) <= expires
