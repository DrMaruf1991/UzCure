"""
Oncology Video Registry
========================
Placeholder video URLs for oncology exercises.
Upload actual videos to the URL paths and they will work automatically.
"""

from typing import Dict, Any

# Sprint4: Use centralized config instead of hardcoded URL
from app.core.config import settings

VIDEO_BASE_URL = settings.VIDEO_BASE_URL  # https://videos.myrehab.uz (or env override)


ONCOLOGY_VIDEO_REGISTRY: Dict[str, Dict[str, Any]] = {
    "ONCO_BALANCE_NEURO_013": {
        "exercise_id": "ONCO_BALANCE_NEURO_013",
        "video_url": f"{VIDEO_BASE_URL}/oncology/balance/neuro_013.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/oncology/balance/thumbs/neuro_013.jpg",
        "duration_seconds": 90,
    },
    "ONCO_INTERVAL_WALK_009": {
        "exercise_id": "ONCO_INTERVAL_WALK_009",
        "video_url": f"{VIDEO_BASE_URL}/oncology/interval/walk_009.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/oncology/interval/thumbs/walk_009.jpg",
        "duration_seconds": 90,
    },
    "ONCO_LYMPH_DRAIN_010": {
        "exercise_id": "ONCO_LYMPH_DRAIN_010",
        "video_url": f"{VIDEO_BASE_URL}/oncology/lymph/drain_010.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/oncology/lymph/thumbs/drain_010.jpg",
        "duration_seconds": 90,
    },
    "ONCO_PELVIC_012": {
        "exercise_id": "ONCO_PELVIC_012",
        "video_url": f"{VIDEO_BASE_URL}/oncology/pelvic/012.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/oncology/pelvic/thumbs/012.jpg",
        "duration_seconds": 90,
    },
    "ONCO_RESIST_011": {
        "exercise_id": "ONCO_RESIST_011",
        "video_url": f"{VIDEO_BASE_URL}/oncology/resist/011.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/oncology/resist/thumbs/011.jpg",
        "duration_seconds": 90,
    },
    "ONCO_WALL_PUSH_008": {
        "exercise_id": "ONCO_WALL_PUSH_008",
        "video_url": f"{VIDEO_BASE_URL}/oncology/wall/push_008.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/oncology/wall/thumbs/push_008.jpg",
        "duration_seconds": 90,
    },
    "ONCO_YOGA_007": {
        "exercise_id": "ONCO_YOGA_007",
        "video_url": f"{VIDEO_BASE_URL}/oncology/yoga/007.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/oncology/yoga/thumbs/007.jpg",
        "duration_seconds": 90,
    },
    "ONC_BONE_MET_SAFE_001": {
        "exercise_id": "ONC_BONE_MET_SAFE_001",
        "video_url": f"{VIDEO_BASE_URL}/oncology/bone/met_safe_001.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/oncology/bone/thumbs/met_safe_001.jpg",
        "duration_seconds": 90,
    },
    "ONC_CIPN_BALANCE_001": {
        "exercise_id": "ONC_CIPN_BALANCE_001",
        "video_url": f"{VIDEO_BASE_URL}/oncology/cipn/balance_001.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/oncology/cipn/thumbs/balance_001.jpg",
        "duration_seconds": 90,
    },
    "ONC_FATIGUE_AEROBIC_001": {
        "exercise_id": "ONC_FATIGUE_AEROBIC_001",
        "video_url": f"{VIDEO_BASE_URL}/oncology/fatigue/aerobic_001.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/oncology/fatigue/thumbs/aerobic_001.jpg",
        "duration_seconds": 90,
    },
    "ONC_PREHAB_001": {
        "exercise_id": "ONC_PREHAB_001",
        "video_url": f"{VIDEO_BASE_URL}/oncology/prehab/001.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/oncology/prehab/thumbs/001.jpg",
        "duration_seconds": 90,
    },
    "ONC_RADIATION_FIBROSIS_001": {
        "exercise_id": "ONC_RADIATION_FIBROSIS_001",
        "video_url": f"{VIDEO_BASE_URL}/oncology/radiation/fibrosis_001.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/oncology/radiation/thumbs/fibrosis_001.jpg",
        "duration_seconds": 90,
    },
    "ONC_RESISTANCE_001": {
        "exercise_id": "ONC_RESISTANCE_001",
        "video_url": f"{VIDEO_BASE_URL}/oncology/resistance/001.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/oncology/resistance/thumbs/001.jpg",
        "duration_seconds": 90,
    },
}


def get_oncology_video(exercise_id: str) -> dict:
    """Get video info for a oncology exercise."""
    return ONCOLOGY_VIDEO_REGISTRY.get(exercise_id, {})


def get_all_oncology_video_ids() -> list:
    """Get all exercise IDs with video mappings."""
    return list(ONCOLOGY_VIDEO_REGISTRY.keys())
