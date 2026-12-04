"""Shared fail-closed session/account guard for authenticated connections."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from sqlalchemy.orm import Session

from app.models.user_session import UserSession


def _session_revoked(db: Session, *, user_id: int, sid: Any) -> bool:
    """Return true unless sid identifies an active, unexpired session for user."""
    try:
        sid_int = int(sid)
        if sid_int <= 0:
            return True
    except (TypeError, ValueError):
        return True

    row = (
        db.query(UserSession)
        .filter(UserSession.id == sid_int, UserSession.user_id == user_id)
        .first()
    )
    if row is None or row.revoked_at is not None or row.is_active is not True:
        return True

    expires_at = row.expires_at
    if expires_at is None:
        return True
    if expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=timezone.utc)
    return expires_at <= datetime.now(timezone.utc)


def session_auth_failure(db: Session, *, user: Any, sid: Any) -> str | None:
    """Return a PHI-free failure reason, or None when the session may proceed."""
    if user is None:
        return "invalid_token"
    if not getattr(user, "is_active", False):
        return "account_deactivated"
    if _session_revoked(db, user_id=user.id, sid=sid):
        return "session_revoked"
    return None
