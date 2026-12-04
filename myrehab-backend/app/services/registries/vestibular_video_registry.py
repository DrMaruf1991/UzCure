"""
Vestibular Video Registry
==========================
Placeholder video URLs for vestibular exercises.
Upload actual videos to the URL paths and they will work automatically.
"""

from typing import Dict, Any

# Sprint4: Use centralized config instead of hardcoded URL
from app.core.config import settings

VIDEO_BASE_URL = settings.VIDEO_BASE_URL  # https://videos.myrehab.uz (or env override)


VESTIBULAR_VIDEO_REGISTRY: Dict[str, Dict[str, Any]] = {
    "VEST_BALANCE_DYNAMIC_001": {
        "exercise_id": "VEST_BALANCE_DYNAMIC_001",
        "video_url": f"{VIDEO_BASE_URL}/vestibular/balance/dynamic_001.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/vestibular/balance/thumbs/dynamic_001.jpg",
        "duration_seconds": 90,
    },
    "VEST_BALANCE_STATIC_001": {
        "exercise_id": "VEST_BALANCE_STATIC_001",
        "video_url": f"{VIDEO_BASE_URL}/vestibular/balance/static_001.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/vestibular/balance/thumbs/static_001.jpg",
        "duration_seconds": 90,
    },
    "VEST_BPPV_BBQ_001": {
        "exercise_id": "VEST_BPPV_BBQ_001",
        "video_url": f"{VIDEO_BASE_URL}/vestibular/bppv/bbq_001.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/vestibular/bppv/thumbs/bbq_001.jpg",
        "duration_seconds": 90,
    },
    "VEST_BPPV_BRANDT_DAROFF_001": {
        "exercise_id": "VEST_BPPV_BRANDT_DAROFF_001",
        "video_url": f"{VIDEO_BASE_URL}/vestibular/bppv/brandt_daroff_001.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/vestibular/bppv/thumbs/brandt_daroff_001.jpg",
        "duration_seconds": 90,
    },
    "VEST_BPPV_EPLEY_001": {
        "exercise_id": "VEST_BPPV_EPLEY_001",
        "video_url": f"{VIDEO_BASE_URL}/vestibular/bppv/epley_001.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/vestibular/bppv/thumbs/epley_001.jpg",
        "duration_seconds": 90,
    },
    "VEST_GAZE_WALKING_001": {
        "exercise_id": "VEST_GAZE_WALKING_001",
        "video_url": f"{VIDEO_BASE_URL}/vestibular/gaze/walking_001.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/vestibular/gaze/thumbs/walking_001.jpg",
        "duration_seconds": 90,
    },
    "VEST_HABIT_MOTION_001": {
        "exercise_id": "VEST_HABIT_MOTION_001",
        "video_url": f"{VIDEO_BASE_URL}/vestibular/habit/motion_001.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/vestibular/habit/thumbs/motion_001.jpg",
        "duration_seconds": 90,
    },
    "VEST_OPTOKINETIC_001": {
        "exercise_id": "VEST_OPTOKINETIC_001",
        "video_url": f"{VIDEO_BASE_URL}/vestibular/optokinetic/001.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/vestibular/optokinetic/thumbs/001.jpg",
        "duration_seconds": 90,
    },
    "VEST_VOR_X1_001": {
        "exercise_id": "VEST_VOR_X1_001",
        "video_url": f"{VIDEO_BASE_URL}/vestibular/vor/x1_001.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/vestibular/vor/thumbs/x1_001.jpg",
        "duration_seconds": 90,
    },
    "VEST_VOR_X2_001": {
        "exercise_id": "VEST_VOR_X2_001",
        "video_url": f"{VIDEO_BASE_URL}/vestibular/vor/x2_001.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/vestibular/vor/thumbs/x2_001.jpg",
        "duration_seconds": 90,
    },
}


def get_vestibular_video(exercise_id: str) -> dict:
    """Get video info for a vestibular exercise."""
    return VESTIBULAR_VIDEO_REGISTRY.get(exercise_id, {})


def get_all_vestibular_video_ids() -> list:
    """Get all exercise IDs with video mappings."""
    return list(VESTIBULAR_VIDEO_REGISTRY.keys())
