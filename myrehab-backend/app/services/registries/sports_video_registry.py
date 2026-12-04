"""
Sports Video Registry
======================
Placeholder video URLs for sports exercises.
Upload actual videos to the URL paths and they will work automatically.
"""

from typing import Dict, Any

# Sprint4: Use centralized config instead of hardcoded URL
from app.core.config import settings

VIDEO_BASE_URL = settings.VIDEO_BASE_URL  # https://videos.myrehab.uz (or env override)


SPORTS_VIDEO_REGISTRY: Dict[str, Dict[str, Any]] = {
    "SPT_ACL_AGILITY_001": {
        "exercise_id": "SPT_ACL_AGILITY_001",
        "video_url": f"{VIDEO_BASE_URL}/sports/acl/agility_001.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/sports/acl/thumbs/agility_001.jpg",
        "duration_seconds": 90,
    },
    "SPT_ACL_HOP_TEST_001": {
        "exercise_id": "SPT_ACL_HOP_TEST_001",
        "video_url": f"{VIDEO_BASE_URL}/sports/acl/hop_test_001.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/sports/acl/thumbs/hop_test_001.jpg",
        "duration_seconds": 90,
    },
    "SPT_ACL_PLYO_PROG_001": {
        "exercise_id": "SPT_ACL_PLYO_PROG_001",
        "video_url": f"{VIDEO_BASE_URL}/sports/acl/plyo_prog_001.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/sports/acl/thumbs/plyo_prog_001.jpg",
        "duration_seconds": 90,
    },
    "SPT_CONCUSSION_RTP_001": {
        "exercise_id": "SPT_CONCUSSION_RTP_001",
        "video_url": f"{VIDEO_BASE_URL}/sports/concussion/rtp_001.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/sports/concussion/thumbs/rtp_001.jpg",
        "duration_seconds": 90,
    },
    "SPT_CONCUSSION_SUBTHRESHOLD_001": {
        "exercise_id": "SPT_CONCUSSION_SUBTHRESHOLD_001",
        "video_url": f"{VIDEO_BASE_URL}/sports/concussion/subthreshold_001.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/sports/concussion/thumbs/subthreshold_001.jpg",
        "duration_seconds": 90,
    },
    "SPT_FIFA11_WARMUP_001": {
        "exercise_id": "SPT_FIFA11_WARMUP_001",
        "video_url": f"{VIDEO_BASE_URL}/sports/fifa11/warmup_001.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/sports/fifa11/thumbs/warmup_001.jpg",
        "duration_seconds": 90,
    },
    "SPT_GROIN_COPENHAGEN_001": {
        "exercise_id": "SPT_GROIN_COPENHAGEN_001",
        "video_url": f"{VIDEO_BASE_URL}/sports/groin/copenhagen_001.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/sports/groin/thumbs/copenhagen_001.jpg",
        "duration_seconds": 90,
    },
    "SPT_HAMSTRING_ASKLING_001": {
        "exercise_id": "SPT_HAMSTRING_ASKLING_001",
        "video_url": f"{VIDEO_BASE_URL}/sports/hamstring/askling_001.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/sports/hamstring/thumbs/askling_001.jpg",
        "duration_seconds": 90,
    },
    "SPT_HAMSTRING_NORDIC_001": {
        "exercise_id": "SPT_HAMSTRING_NORDIC_001",
        "video_url": f"{VIDEO_BASE_URL}/sports/hamstring/nordic_001.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/sports/hamstring/thumbs/nordic_001.jpg",
        "duration_seconds": 90,
    },
    "SPT_THROW_INTERVAL_001": {
        "exercise_id": "SPT_THROW_INTERVAL_001",
        "video_url": f"{VIDEO_BASE_URL}/sports/throw/interval_001.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/sports/throw/thumbs/interval_001.jpg",
        "duration_seconds": 90,
    },
    "SPT_THROW_THROWERS10_001": {
        "exercise_id": "SPT_THROW_THROWERS10_001",
        "video_url": f"{VIDEO_BASE_URL}/sports/throw/throwers10_001.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/sports/throw/thumbs/throwers10_001.jpg",
        "duration_seconds": 90,
    },
}


def get_sports_video(exercise_id: str) -> dict:
    """Get video info for a sports exercise."""
    return SPORTS_VIDEO_REGISTRY.get(exercise_id, {})


def get_all_sports_video_ids() -> list:
    """Get all exercise IDs with video mappings."""
    return list(SPORTS_VIDEO_REGISTRY.keys())
