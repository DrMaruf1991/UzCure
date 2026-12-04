"""
Burns Video Registry
=====================
Placeholder video URLs for burns exercises.
Upload actual videos to the URL paths and they will work automatically.
"""

from typing import Dict, Any

# Sprint4: Use centralized config instead of hardcoded URL
from app.core.config import settings

VIDEO_BASE_URL = settings.VIDEO_BASE_URL  # https://videos.myrehab.uz (or env override)


BURNS_VIDEO_REGISTRY: Dict[str, Dict[str, Any]] = {
    "BURN_AEROBIC_001": {
        "exercise_id": "BURN_AEROBIC_001",
        "video_url": f"{VIDEO_BASE_URL}/burns/aerobic/001.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/burns/aerobic/thumbs/001.jpg",
        "duration_seconds": 90,
    },
    "BURN_DIAPHRAGM_012": {
        "exercise_id": "BURN_DIAPHRAGM_012",
        "video_url": f"{VIDEO_BASE_URL}/burns/diaphragm/012.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/burns/diaphragm/thumbs/012.jpg",
        "duration_seconds": 90,
    },
    "BURN_GRAFT_AMBULATION_015": {
        "exercise_id": "BURN_GRAFT_AMBULATION_015",
        "video_url": f"{VIDEO_BASE_URL}/burns/graft/ambulation_015.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/burns/graft/thumbs/ambulation_015.jpg",
        "duration_seconds": 90,
    },
    "BURN_GRAFT_IMMOB_001": {
        "exercise_id": "BURN_GRAFT_IMMOB_001",
        "video_url": f"{VIDEO_BASE_URL}/burns/graft/immob_001.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/burns/graft/thumbs/immob_001.jpg",
        "duration_seconds": 90,
    },
    "BURN_HAND_PUTTY_014": {
        "exercise_id": "BURN_HAND_PUTTY_014",
        "video_url": f"{VIDEO_BASE_URL}/burns/hand/putty_014.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/burns/hand/thumbs/putty_014.jpg",
        "duration_seconds": 90,
    },
    "BURN_HYDRO_010": {
        "exercise_id": "BURN_HYDRO_010",
        "video_url": f"{VIDEO_BASE_URL}/burns/hydro/010.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/burns/hydro/thumbs/010.jpg",
        "duration_seconds": 90,
    },
    "BURN_POSITIONING_001": {
        "exercise_id": "BURN_POSITIONING_001",
        "video_url": f"{VIDEO_BASE_URL}/burns/positioning/001.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/burns/positioning/thumbs/001.jpg",
        "duration_seconds": 90,
    },
    "BURN_PRESSURE_GARMENT_001": {
        "exercise_id": "BURN_PRESSURE_GARMENT_001",
        "video_url": f"{VIDEO_BASE_URL}/burns/pressure/garment_001.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/burns/pressure/thumbs/garment_001.jpg",
        "duration_seconds": 90,
    },
    "BURN_PRESSURE_WALK_009": {
        "exercise_id": "BURN_PRESSURE_WALK_009",
        "video_url": f"{VIDEO_BASE_URL}/burns/pressure/walk_009.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/burns/pressure/thumbs/walk_009.jpg",
        "duration_seconds": 90,
    },
    "BURN_RESISTANCE_001": {
        "exercise_id": "BURN_RESISTANCE_001",
        "video_url": f"{VIDEO_BASE_URL}/burns/resistance/001.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/burns/resistance/thumbs/001.jpg",
        "duration_seconds": 90,
    },
    "BURN_RESIST_BAND_011": {
        "exercise_id": "BURN_RESIST_BAND_011",
        "video_url": f"{VIDEO_BASE_URL}/burns/resist/band_011.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/burns/resist/thumbs/band_011.jpg",
        "duration_seconds": 90,
    },
    "BURN_ROM_ACTIVE_001": {
        "exercise_id": "BURN_ROM_ACTIVE_001",
        "video_url": f"{VIDEO_BASE_URL}/burns/rom/active_001.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/burns/rom/thumbs/active_001.jpg",
        "duration_seconds": 90,
    },
    "BURN_SCAR_MASSAGE_001": {
        "exercise_id": "BURN_SCAR_MASSAGE_001",
        "video_url": f"{VIDEO_BASE_URL}/burns/scar/massage_001.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/burns/scar/thumbs/massage_001.jpg",
        "duration_seconds": 90,
    },
    "BURN_SCAR_MASSAGE_013": {
        "exercise_id": "BURN_SCAR_MASSAGE_013",
        "video_url": f"{VIDEO_BASE_URL}/burns/scar/massage_013.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/burns/scar/thumbs/massage_013.jpg",
        "duration_seconds": 90,
    },
    "BURN_SCAR_STRETCH_008": {
        "exercise_id": "BURN_SCAR_STRETCH_008",
        "video_url": f"{VIDEO_BASE_URL}/burns/scar/stretch_008.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/burns/scar/thumbs/stretch_008.jpg",
        "duration_seconds": 90,
    },
}


def get_burns_video(exercise_id: str) -> dict:
    """Get video info for a burns exercise."""
    return BURNS_VIDEO_REGISTRY.get(exercise_id, {})


def get_all_burns_video_ids() -> list:
    """Get all exercise IDs with video mappings."""
    return list(BURNS_VIDEO_REGISTRY.keys())
