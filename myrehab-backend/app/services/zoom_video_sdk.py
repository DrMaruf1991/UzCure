import logging
import time

import jwt
from app.core.config import settings

logger = logging.getLogger(__name__)

# Reading from settings
SDK_KEY = settings.ZOOM_VIDEO_SDK_KEY
SDK_SECRET = settings.ZOOM_VIDEO_SDK_SECRET


def generate_video_sdk_token(
    session_name: str,
    role: int,  # 1 = host, 0 = participant
    user_identity: str = "",
    session_key: str = "",
    webrtc: bool = False,
) -> str:
    """
    Generate Zoom Video SDK JWT token.
    """
    if not SDK_KEY or not SDK_SECRET:
        logger.error("Missing Zoom Video SDK config (ZOOM_VIDEO_SDK_KEY or ZOOM_VIDEO_SDK_SECRET).")
        # In a real scenario you might want to raise an Exception or return an empty string
        # returning an empty string to gracefully falldown in frontend is sometimes better.
        return ""

    normalized_session_name = (session_name or "").strip()
    if not normalized_session_name:
        logger.error("Zoom Video SDK token generation failed: session_name is required.")
        return ""
    if len(normalized_session_name) > 200:
        logger.error("Zoom Video SDK token generation failed: session_name exceeds 200 chars.")
        return ""
    if role not in (0, 1):
        logger.error("Zoom Video SDK token generation failed: invalid role_type=%s", role)
        return ""

    iat = int(time.time())
    ttl_seconds = settings.ZOOM_VIDEO_SDK_TOKEN_TTL_SECONDS
    exp = iat + ttl_seconds

    payload = {
        "app_key": SDK_KEY,
        "tpc": normalized_session_name,
        "role_type": role,
        "version": 1,
        "iat": iat,
        "exp": exp,
    }

    # Optional claim names aligned with Zoom Video SDK docs.
    if user_identity:
        payload["user_key"] = str(user_identity)
    if session_key:
        payload["session_key"] = str(session_key)
    if webrtc:
        # WebRTC media needs no SharedArrayBuffer, so the page needs no
        # cross-origin isolation headers (Zoom docs, "SharedArrayBuffer").
        payload["video_webrtc_mode"] = 1
        payload["audio_webrtc_mode"] = 1

    try:
        return jwt.encode(payload, SDK_SECRET, algorithm="HS256")
    except Exception:
        logger.exception("Error generating Zoom Video SDK token")
        return ""
