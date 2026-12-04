"""
Pediatric Video Registry
=========================
Placeholder video URLs for pediatric exercises.
Upload actual videos to the URL paths and they will work automatically.
"""

from typing import Dict, Any

# Sprint4: Use centralized config instead of hardcoded URL
from app.core.config import settings

VIDEO_BASE_URL = settings.VIDEO_BASE_URL  # https://videos.myrehab.uz (or env override)


PEDIATRIC_VIDEO_REGISTRY: Dict[str, Dict[str, Any]] = {
    "PED_CMT_SIDELYING_001": {
        "exercise_id": "PED_CMT_SIDELYING_001",
        "video_url": f"{VIDEO_BASE_URL}/pediatric/cmt/sidelying_001.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/pediatric/cmt/thumbs/sidelying_001.jpg",
        "duration_seconds": 90,
    },
    "PED_CMT_STRETCH_001": {
        "exercise_id": "PED_CMT_STRETCH_001",
        "video_url": f"{VIDEO_BASE_URL}/pediatric/cmt/stretch_001.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/pediatric/cmt/thumbs/stretch_001.jpg",
        "duration_seconds": 90,
    },
    "PED_CMT_TUMMY_TIME_001": {
        "exercise_id": "PED_CMT_TUMMY_TIME_001",
        "video_url": f"{VIDEO_BASE_URL}/pediatric/cmt/tummy_time_001.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/pediatric/cmt/thumbs/tummy_time_001.jpg",
        "duration_seconds": 90,
    },
    "PED_CP_CIMT_001": {
        "exercise_id": "PED_CP_CIMT_001",
        "video_url": f"{VIDEO_BASE_URL}/pediatric/cp/cimt_001.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/pediatric/cp/thumbs/cimt_001.jpg",
        "duration_seconds": 90,
    },
    "PED_CP_GOAL_DIRECTED_001": {
        "exercise_id": "PED_CP_GOAL_DIRECTED_001",
        "video_url": f"{VIDEO_BASE_URL}/pediatric/cp/goal_directed_001.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/pediatric/cp/thumbs/goal_directed_001.jpg",
        "duration_seconds": 90,
    },
    "PED_CP_HIPPO_001": {
        "exercise_id": "PED_CP_HIPPO_001",
        "video_url": f"{VIDEO_BASE_URL}/pediatric/cp/hippo_001.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/pediatric/cp/thumbs/hippo_001.jpg",
        "duration_seconds": 90,
    },
    "PED_CP_STEP_UP_001": {
        "exercise_id": "PED_CP_STEP_UP_001",
        "video_url": f"{VIDEO_BASE_URL}/pediatric/cp/step_up_001.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/pediatric/cp/thumbs/step_up_001.jpg",
        "duration_seconds": 90,
    },
    "PED_CP_STRENGTH_SQUAT_001": {
        "exercise_id": "PED_CP_STRENGTH_SQUAT_001",
        "video_url": f"{VIDEO_BASE_URL}/pediatric/cp/strength_squat_001.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/pediatric/cp/thumbs/strength_squat_001.jpg",
        "duration_seconds": 90,
    },
    "PED_CP_STRETCH_HAMSTRING_001": {
        "exercise_id": "PED_CP_STRETCH_HAMSTRING_001",
        "video_url": f"{VIDEO_BASE_URL}/pediatric/cp/stretch_hamstring_001.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/pediatric/cp/thumbs/stretch_hamstring_001.jpg",
        "duration_seconds": 90,
    },
    "PED_CP_TREADMILL_001": {
        "exercise_id": "PED_CP_TREADMILL_001",
        "video_url": f"{VIDEO_BASE_URL}/pediatric/cp/treadmill_001.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/pediatric/cp/thumbs/treadmill_001.jpg",
        "duration_seconds": 90,
    },
    "PED_DEV_CRAWL_001": {
        "exercise_id": "PED_DEV_CRAWL_001",
        "video_url": f"{VIDEO_BASE_URL}/pediatric/dev/crawl_001.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/pediatric/dev/thumbs/crawl_001.jpg",
        "duration_seconds": 90,
    },
    "PED_DEV_ROLLING_001": {
        "exercise_id": "PED_DEV_ROLLING_001",
        "video_url": f"{VIDEO_BASE_URL}/pediatric/dev/rolling_001.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/pediatric/dev/thumbs/rolling_001.jpg",
        "duration_seconds": 90,
    },
    "PED_DEV_SITTING_001": {
        "exercise_id": "PED_DEV_SITTING_001",
        "video_url": f"{VIDEO_BASE_URL}/pediatric/dev/sitting_001.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/pediatric/dev/thumbs/sitting_001.jpg",
        "duration_seconds": 90,
    },
    "PED_DMD_FUNCTIONAL_001": {
        "exercise_id": "PED_DMD_FUNCTIONAL_001",
        "video_url": f"{VIDEO_BASE_URL}/pediatric/dmd/functional_001.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/pediatric/dmd/thumbs/functional_001.jpg",
        "duration_seconds": 90,
    },
    "PED_DMD_STRETCH_001": {
        "exercise_id": "PED_DMD_STRETCH_001",
        "video_url": f"{VIDEO_BASE_URL}/pediatric/dmd/stretch_001.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/pediatric/dmd/thumbs/stretch_001.jpg",
        "duration_seconds": 90,
    },
    "PED_JIA_AQUATIC_001": {
        "exercise_id": "PED_JIA_AQUATIC_001",
        "video_url": f"{VIDEO_BASE_URL}/pediatric/jia/aquatic_001.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/pediatric/jia/thumbs/aquatic_001.jpg",
        "duration_seconds": 90,
    },
    "PED_JIA_ROM_001": {
        "exercise_id": "PED_JIA_ROM_001",
        "video_url": f"{VIDEO_BASE_URL}/pediatric/jia/rom_001.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/pediatric/jia/thumbs/rom_001.jpg",
        "duration_seconds": 90,
    },
    "PED_SCOL_ADL_POSTURE_001": {
        "exercise_id": "PED_SCOL_ADL_POSTURE_001",
        "video_url": f"{VIDEO_BASE_URL}/pediatric/scol/adl_posture_001.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/pediatric/scol/thumbs/adl_posture_001.jpg",
        "duration_seconds": 90,
    },
    "PED_SCOL_ROTATIONAL_BREATHING_001": {
        "exercise_id": "PED_SCOL_ROTATIONAL_BREATHING_001",
        "video_url": f"{VIDEO_BASE_URL}/pediatric/scol/rotational_breathing_001.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/pediatric/scol/thumbs/rotational_breathing_001.jpg",
        "duration_seconds": 90,
    },
    "PED_SCOL_SCHROTH_ELONGATION_001": {
        "exercise_id": "PED_SCOL_SCHROTH_ELONGATION_001",
        "video_url": f"{VIDEO_BASE_URL}/pediatric/scol/schroth_elongation_001.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/pediatric/scol/thumbs/schroth_elongation_001.jpg",
        "duration_seconds": 90,
    },
    "PED_SCOL_SIDE_SHIFT_001": {
        "exercise_id": "PED_SCOL_SIDE_SHIFT_001",
        "video_url": f"{VIDEO_BASE_URL}/pediatric/scol/side_shift_001.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/pediatric/scol/thumbs/side_shift_001.jpg",
        "duration_seconds": 90,
    },
    "PED_SPORT_LANDING_001": {
        "exercise_id": "PED_SPORT_LANDING_001",
        "video_url": f"{VIDEO_BASE_URL}/pediatric/sport/landing_001.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/pediatric/sport/thumbs/landing_001.jpg",
        "duration_seconds": 90,
    },
    "PED_SPORT_NEUROMUSCULAR_001": {
        "exercise_id": "PED_SPORT_NEUROMUSCULAR_001",
        "video_url": f"{VIDEO_BASE_URL}/pediatric/sport/neuromuscular_001.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/pediatric/sport/thumbs/neuromuscular_001.jpg",
        "duration_seconds": 90,
    },
    "PED_SPORT_OSGOOD_001": {
        "exercise_id": "PED_SPORT_OSGOOD_001",
        "video_url": f"{VIDEO_BASE_URL}/pediatric/sport/osgood_001.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/pediatric/sport/thumbs/osgood_001.jpg",
        "duration_seconds": 90,
    },
}


def get_pediatric_video(exercise_id: str) -> dict:
    """Get video info for a pediatric exercise."""
    return PEDIATRIC_VIDEO_REGISTRY.get(exercise_id, {})


def get_all_pediatric_video_ids() -> list:
    """Get all exercise IDs with video mappings."""
    return list(PEDIATRIC_VIDEO_REGISTRY.keys())
