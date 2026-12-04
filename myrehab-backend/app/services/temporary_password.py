"""Administrator-issued one-time passwords (admin-hierarchy spec §2).

The plaintext exists only in the return value of `issue_temporary_password`.
Callers put it in exactly one HTTP response body: never a log line, an audit
detail, or an SMS.
"""

from __future__ import annotations

import secrets
from datetime import datetime, timedelta, timezone

from sqlalchemy.orm import Session

from app.core.security import get_password_hash
from app.models.user import User
from app.models.user_session import UserSession

TEMP_PASSWORD_TTL = timedelta(hours=72)
# No 0/O or 1/l/I: an administrator reads this aloud or copies it off a screen.
_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnpqrstuvwxyz23456789"


def generate_temporary_password() -> str:
    """Three groups of four, e.g. ``Xk7p-Q2m9-Rt4w``: 12 random symbols, ~69 bits."""
    return "-".join("".join(secrets.choice(_ALPHABET) for _ in range(4)) for _ in range(3))


def issue_temporary_password(user: User, *, now: datetime | None = None) -> tuple[str, datetime]:
    now = now or datetime.now(timezone.utc)
    password = generate_temporary_password()
    user.hashed_password = get_password_hash(password)
    user.must_change_password = True
    user.temp_password_expires_at = now + TEMP_PASSWORD_TTL
    return password, user.temp_password_expires_at


def clear_temporary_password(user: User) -> None:
    user.must_change_password = False
    user.temp_password_expires_at = None


def temporary_password_expired(user: User, *, now: datetime | None = None) -> bool:
    expires_at = user.temp_password_expires_at
    if not user.must_change_password or expires_at is None:
        return False
    if expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=timezone.utc)
    return expires_at <= (now or datetime.now(timezone.utc))


def revoke_all_sessions(db: Session, user: User, *, now: datetime | None = None) -> int:
    now = now or datetime.now(timezone.utc)
    user.refresh_token_hash = None
    user.refresh_token_jti = None
    user.refresh_token_expires_at = None
    return (
        db.query(UserSession)
        .filter(
            UserSession.user_id == user.id,
            UserSession.revoked_at.is_(None),
            UserSession.is_active.is_(True),
        )
        .update(
            {UserSession.is_active: False, UserSession.revoked_at: now}, synchronize_session=False
        )
    )
