"""Push device token registration.

The mobile clients had no way to hand us a token at all: the only writer of
``NotificationPreference.push_token`` was ``PUT /api/notifications/preferences``
on the full API, which is not mounted on the mobile service. Every mobile push
therefore took the ``no_push_token`` skip branch.

One token per user is deliberate for now — ``push_token`` is a single column,
so registering a second device replaces the first.
ponytail: single-device; promote to a `device_tokens` table when a real user
needs phone + tablet at once.
"""

from __future__ import annotations

import logging
from typing import Optional

from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.core.config import settings
from app.models.notification import NotificationPreference

logger = logging.getLogger(__name__)

SUPPORTED_PLATFORMS = ("fcm", "apns")

# `push_token` is String(500); reject longer rather than letting the database
# truncate a token into one that silently never delivers.
MAX_TOKEN_LENGTH = 500


def prefs_for(db: Session, user_id: int) -> NotificationPreference:
    """Get-or-create this user's preference row.

    Public because the settings endpoint needs the same row and the same
    create-on-first-write behaviour; a second copy of this get-or-create is how
    two writers end up racing to insert a row with a UNIQUE user_id.
    """
    prefs = (
        db.query(NotificationPreference).filter(NotificationPreference.user_id == user_id).first()
    )
    if not prefs:
        prefs = NotificationPreference(user_id=user_id)
        db.add(prefs)
        db.flush()
    return prefs


def register_push_token(db: Session, user_id: int, token: str, platform: str) -> None:
    """Attach an FCM/APNS token to this user, validated at the boundary."""
    token = (token or "").strip()
    platform = (platform or "").strip().lower()

    if not token:
        raise HTTPException(status_code=422, detail="push token must not be empty")
    if len(token) > MAX_TOKEN_LENGTH:
        raise HTTPException(
            status_code=422,
            detail=f"push token exceeds {MAX_TOKEN_LENGTH} characters",
        )
    if platform not in SUPPORTED_PLATFORMS:
        raise HTTPException(
            status_code=422,
            detail=f"platform must be one of {', '.join(SUPPORTED_PLATFORMS)}",
        )
    if platform == "apns" and not settings.APNS_BUNDLE_ID:
        # Fail HERE rather than at push time. An accepted-but-undeliverable
        # token would park every iOS notification at delivery_state='failed',
        # which is the signal reserved for a provider outage.
        raise HTTPException(
            status_code=422,
            detail="iOS push is not configured on this deployment; APNS tokens are not accepted",
        )

    # A handset can be handed between accounts (shared family phone, a
    # reinstall on a clinic demo device). FCM keeps issuing the SAME token to
    # that installation, so without this the previous owner's row would still
    # point at it and they would keep receiving the new user's notifications —
    # PHI delivered to the wrong person. The token belongs to whoever
    # registered it last.
    stolen = (
        db.query(NotificationPreference)
        .filter(
            NotificationPreference.push_token == token,
            NotificationPreference.user_id != user_id,
        )
        .all()
    )
    for other in stolen:
        logger.info("[Push] token reassigned from user %s to user %s", other.user_id, user_id)
        other.push_token = None
        other.push_platform = None

    prefs = prefs_for(db, user_id)
    prefs.push_token = token
    prefs.push_platform = platform
    db.commit()


def clear_push_token(db: Session, user_id: int) -> None:
    """Detach the token. Called on logout, and on a dead-token bounce."""
    prefs = (
        db.query(NotificationPreference).filter(NotificationPreference.user_id == user_id).first()
    )
    if prefs is None:
        return
    prefs.push_token = None
    prefs.push_platform = None
    db.commit()


def push_token_status(db: Session, user_id: int) -> tuple[bool, Optional[str]]:
    """(linked, platform) — never returns the token itself."""
    prefs = (
        db.query(NotificationPreference).filter(NotificationPreference.user_id == user_id).first()
    )
    if prefs is None:
        return False, None
    return bool(prefs.push_token), prefs.push_platform
