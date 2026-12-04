"""
Rheumatology Video Registry
============================
Placeholder video URLs for rheumatology exercises.
Upload actual videos to the URL paths and they will work automatically.
"""

from typing import Dict, Any

# Sprint4: Use centralized config instead of hardcoded URL
from app.core.config import settings

VIDEO_BASE_URL = settings.VIDEO_BASE_URL  # https://videos.myrehab.uz (or env override)


RHEUMATOLOGY_VIDEO_REGISTRY: Dict[str, Dict[str, Any]] = {
    "RHEUM_AQUA_008": {
        "exercise_id": "RHEUM_AQUA_008",
        "video_url": f"{VIDEO_BASE_URL}/rheumatology/aqua/008.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/rheumatology/aqua/thumbs/008.jpg",
        "duration_seconds": 90,
    },
    "RHEUM_AS_AEROBIC_001": {
        "exercise_id": "RHEUM_AS_AEROBIC_001",
        "video_url": f"{VIDEO_BASE_URL}/rheumatology/as/aerobic_001.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/rheumatology/as/thumbs/aerobic_001.jpg",
        "duration_seconds": 90,
    },
    "RHEUM_AS_MOBILITY_001": {
        "exercise_id": "RHEUM_AS_MOBILITY_001",
        "video_url": f"{VIDEO_BASE_URL}/rheumatology/as/mobility_001.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/rheumatology/as/thumbs/mobility_001.jpg",
        "duration_seconds": 90,
    },
    "RHEUM_AS_POSTURE_001": {
        "exercise_id": "RHEUM_AS_POSTURE_001",
        "video_url": f"{VIDEO_BASE_URL}/rheumatology/as/posture_001.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/rheumatology/as/thumbs/posture_001.jpg",
        "duration_seconds": 90,
    },
    "RHEUM_CERV_ISO_014": {
        "exercise_id": "RHEUM_CERV_ISO_014",
        "video_url": f"{VIDEO_BASE_URL}/rheumatology/cerv/iso_014.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/rheumatology/cerv/thumbs/iso_014.jpg",
        "duration_seconds": 90,
    },
    "RHEUM_CYCLING_011": {
        "exercise_id": "RHEUM_CYCLING_011",
        "video_url": f"{VIDEO_BASE_URL}/rheumatology/cycling/011.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/rheumatology/cycling/thumbs/011.jpg",
        "duration_seconds": 90,
    },
    "RHEUM_FOOT_015": {
        "exercise_id": "RHEUM_FOOT_015",
        "video_url": f"{VIDEO_BASE_URL}/rheumatology/foot/015.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/rheumatology/foot/thumbs/015.jpg",
        "duration_seconds": 90,
    },
    "RHEUM_GOUT_EXERCISE_001": {
        "exercise_id": "RHEUM_GOUT_EXERCISE_001",
        "video_url": f"{VIDEO_BASE_URL}/rheumatology/gout/exercise_001.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/rheumatology/gout/thumbs/exercise_001.jpg",
        "duration_seconds": 90,
    },
    "RHEUM_HAND_ISO_010": {
        "exercise_id": "RHEUM_HAND_ISO_010",
        "video_url": f"{VIDEO_BASE_URL}/rheumatology/hand/iso_010.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/rheumatology/hand/thumbs/iso_010.jpg",
        "duration_seconds": 90,
    },
    "RHEUM_HIP_BAND_013": {
        "exercise_id": "RHEUM_HIP_BAND_013",
        "video_url": f"{VIDEO_BASE_URL}/rheumatology/hip/band_013.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/rheumatology/hip/thumbs/band_013.jpg",
        "duration_seconds": 90,
    },
    "RHEUM_JOINT_PROTECT_012": {
        "exercise_id": "RHEUM_JOINT_PROTECT_012",
        "video_url": f"{VIDEO_BASE_URL}/rheumatology/joint/protect_012.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/rheumatology/joint/thumbs/protect_012.jpg",
        "duration_seconds": 90,
    },
    "RHEUM_RA_AQUATIC_001": {
        "exercise_id": "RHEUM_RA_AQUATIC_001",
        "video_url": f"{VIDEO_BASE_URL}/rheumatology/ra/aquatic_001.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/rheumatology/ra/thumbs/aquatic_001.jpg",
        "duration_seconds": 90,
    },
    "RHEUM_RA_HAND_001": {
        "exercise_id": "RHEUM_RA_HAND_001",
        "video_url": f"{VIDEO_BASE_URL}/rheumatology/ra/hand_001.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/rheumatology/ra/thumbs/hand_001.jpg",
        "duration_seconds": 90,
    },
    "RHEUM_RA_RESISTANCE_001": {
        "exercise_id": "RHEUM_RA_RESISTANCE_001",
        "video_url": f"{VIDEO_BASE_URL}/rheumatology/ra/resistance_001.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/rheumatology/ra/thumbs/resistance_001.jpg",
        "duration_seconds": 90,
    },
    "RHEUM_TAI_CHI_009": {
        "exercise_id": "RHEUM_TAI_CHI_009",
        "video_url": f"{VIDEO_BASE_URL}/rheumatology/tai/chi_009.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/rheumatology/tai/thumbs/chi_009.jpg",
        "duration_seconds": 90,
    },
}


def get_rheumatology_video(exercise_id: str) -> dict:
    """Get video info for a rheumatology exercise."""
    return RHEUMATOLOGY_VIDEO_REGISTRY.get(exercise_id, {})


def get_all_rheumatology_video_ids() -> list:
    """Get all exercise IDs with video mappings."""
    return list(RHEUMATOLOGY_VIDEO_REGISTRY.keys())
