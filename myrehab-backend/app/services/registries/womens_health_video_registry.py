"""
Womens Health Video Registry
=============================
Placeholder video URLs for womens_health exercises.
Upload actual videos to the URL paths and they will work automatically.
"""

from typing import Dict, Any

# Sprint4: Use centralized config instead of hardcoded URL
from app.core.config import settings

VIDEO_BASE_URL = settings.VIDEO_BASE_URL  # https://videos.myrehab.uz (or env override)


WOMENS_HEALTH_VIDEO_REGISTRY: Dict[str, Dict[str, Any]] = {
    "WH_CANCER_AEROBIC_001": {
        "exercise_id": "WH_CANCER_AEROBIC_001",
        "video_url": f"{VIDEO_BASE_URL}/womens_health/cancer/aerobic_001.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/womens_health/cancer/thumbs/aerobic_001.jpg",
        "duration_seconds": 90,
    },
    "WH_DRA_AVOID_001": {
        "exercise_id": "WH_DRA_AVOID_001",
        "video_url": f"{VIDEO_BASE_URL}/womens_health/dra/avoid_001.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/womens_health/dra/thumbs/avoid_001.jpg",
        "duration_seconds": 90,
    },
    "WH_DRA_CHECK_001": {
        "exercise_id": "WH_DRA_CHECK_001",
        "video_url": f"{VIDEO_BASE_URL}/womens_health/dra/check_001.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/womens_health/dra/thumbs/check_001.jpg",
        "duration_seconds": 90,
    },
    "WH_DRA_DEAD_BUG_001": {
        "exercise_id": "WH_DRA_DEAD_BUG_001",
        "video_url": f"{VIDEO_BASE_URL}/womens_health/dra/dead_bug_001.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/womens_health/dra/thumbs/dead_bug_001.jpg",
        "duration_seconds": 90,
    },
    "WH_LYMPH_DECONGEST_001": {
        "exercise_id": "WH_LYMPH_DECONGEST_001",
        "video_url": f"{VIDEO_BASE_URL}/womens_health/lymph/decongest_001.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/womens_health/lymph/thumbs/decongest_001.jpg",
        "duration_seconds": 90,
    },
    "WH_LYMPH_RESISTANCE_001": {
        "exercise_id": "WH_LYMPH_RESISTANCE_001",
        "video_url": f"{VIDEO_BASE_URL}/womens_health/lymph/resistance_001.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/womens_health/lymph/thumbs/resistance_001.jpg",
        "duration_seconds": 90,
    },
    "WH_MAST_ROM_001": {
        "exercise_id": "WH_MAST_ROM_001",
        "video_url": f"{VIDEO_BASE_URL}/womens_health/mast/rom_001.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/womens_health/mast/thumbs/rom_001.jpg",
        "duration_seconds": 90,
    },
    "WH_MENO_CARDIO_001": {
        "exercise_id": "WH_MENO_CARDIO_001",
        "video_url": f"{VIDEO_BASE_URL}/womens_health/meno/cardio_001.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/womens_health/meno/thumbs/cardio_001.jpg",
        "duration_seconds": 90,
    },
    "WH_MENO_IMPACT_001": {
        "exercise_id": "WH_MENO_IMPACT_001",
        "video_url": f"{VIDEO_BASE_URL}/womens_health/meno/impact_001.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/womens_health/meno/thumbs/impact_001.jpg",
        "duration_seconds": 90,
    },
    "WH_MENO_RESISTANCE_001": {
        "exercise_id": "WH_MENO_RESISTANCE_001",
        "video_url": f"{VIDEO_BASE_URL}/womens_health/meno/resistance_001.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/womens_health/meno/thumbs/resistance_001.jpg",
        "duration_seconds": 90,
    },
    "WH_PF_BRIDGE_PFM_001": {
        "exercise_id": "WH_PF_BRIDGE_PFM_001",
        "video_url": f"{VIDEO_BASE_URL}/womens_health/pf/bridge_pfm_001.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/womens_health/pf/thumbs/bridge_pfm_001.jpg",
        "duration_seconds": 90,
    },
    "WH_PF_DILATOR_001": {
        "exercise_id": "WH_PF_DILATOR_001",
        "video_url": f"{VIDEO_BASE_URL}/womens_health/pf/dilator_001.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/womens_health/pf/thumbs/dilator_001.jpg",
        "duration_seconds": 90,
    },
    "WH_PF_KEGEL_BASIC_001": {
        "exercise_id": "WH_PF_KEGEL_BASIC_001",
        "video_url": f"{VIDEO_BASE_URL}/womens_health/pf/kegel_basic_001.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/womens_health/pf/thumbs/kegel_basic_001.jpg",
        "duration_seconds": 90,
    },
    "WH_PF_KEGEL_QUICK_001": {
        "exercise_id": "WH_PF_KEGEL_QUICK_001",
        "video_url": f"{VIDEO_BASE_URL}/womens_health/pf/kegel_quick_001.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/womens_health/pf/thumbs/kegel_quick_001.jpg",
        "duration_seconds": 90,
    },
    "WH_PF_KNACK_001": {
        "exercise_id": "WH_PF_KNACK_001",
        "video_url": f"{VIDEO_BASE_URL}/womens_health/pf/knack_001.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/womens_health/pf/thumbs/knack_001.jpg",
        "duration_seconds": 90,
    },
    "WH_PF_RELAXATION_001": {
        "exercise_id": "WH_PF_RELAXATION_001",
        "video_url": f"{VIDEO_BASE_URL}/womens_health/pf/relaxation_001.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/womens_health/pf/thumbs/relaxation_001.jpg",
        "duration_seconds": 90,
    },
    "WH_PF_URGE_SUPPRESS_001": {
        "exercise_id": "WH_PF_URGE_SUPPRESS_001",
        "video_url": f"{VIDEO_BASE_URL}/womens_health/pf/urge_suppress_001.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/womens_health/pf/thumbs/urge_suppress_001.jpg",
        "duration_seconds": 90,
    },
    "WH_PP_BREATHING_001": {
        "exercise_id": "WH_PP_BREATHING_001",
        "video_url": f"{VIDEO_BASE_URL}/womens_health/pp/breathing_001.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/womens_health/pp/thumbs/breathing_001.jpg",
        "duration_seconds": 90,
    },
    "WH_PP_CSECTION_SCAR_001": {
        "exercise_id": "WH_PP_CSECTION_SCAR_001",
        "video_url": f"{VIDEO_BASE_URL}/womens_health/pp/csection_scar_001.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/womens_health/pp/thumbs/csection_scar_001.jpg",
        "duration_seconds": 90,
    },
    "WH_PP_HEEL_SLIDE_001": {
        "exercise_id": "WH_PP_HEEL_SLIDE_001",
        "video_url": f"{VIDEO_BASE_URL}/womens_health/pp/heel_slide_001.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/womens_health/pp/thumbs/heel_slide_001.jpg",
        "duration_seconds": 90,
    },
    "WH_PREG_KEGEL_001": {
        "exercise_id": "WH_PREG_KEGEL_001",
        "video_url": f"{VIDEO_BASE_URL}/womens_health/preg/kegel_001.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/womens_health/preg/thumbs/kegel_001.jpg",
        "duration_seconds": 90,
    },
    "WH_PREG_PELVIC_TILT_001": {
        "exercise_id": "WH_PREG_PELVIC_TILT_001",
        "video_url": f"{VIDEO_BASE_URL}/womens_health/preg/pelvic_tilt_001.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/womens_health/preg/thumbs/pelvic_tilt_001.jpg",
        "duration_seconds": 90,
    },
    "WH_PREG_SIDELYING_001": {
        "exercise_id": "WH_PREG_SIDELYING_001",
        "video_url": f"{VIDEO_BASE_URL}/womens_health/preg/sidelying_001.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/womens_health/preg/thumbs/sidelying_001.jpg",
        "duration_seconds": 90,
    },
    "WH_PREG_SQUAT_001": {
        "exercise_id": "WH_PREG_SQUAT_001",
        "video_url": f"{VIDEO_BASE_URL}/womens_health/preg/squat_001.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/womens_health/preg/thumbs/squat_001.jpg",
        "duration_seconds": 90,
    },
    "WH_PREG_SWIM_001": {
        "exercise_id": "WH_PREG_SWIM_001",
        "video_url": f"{VIDEO_BASE_URL}/womens_health/preg/swim_001.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/womens_health/preg/thumbs/swim_001.jpg",
        "duration_seconds": 90,
    },
    "WH_PREG_WALK_001": {
        "exercise_id": "WH_PREG_WALK_001",
        "video_url": f"{VIDEO_BASE_URL}/womens_health/preg/walk_001.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/womens_health/preg/thumbs/walk_001.jpg",
        "duration_seconds": 90,
    },
}


def get_womens_health_video(exercise_id: str) -> dict:
    """Get video info for a womens_health exercise."""
    return WOMENS_HEALTH_VIDEO_REGISTRY.get(exercise_id, {})


def get_all_womens_health_video_ids() -> list:
    """Get all exercise IDs with video mappings."""
    return list(WOMENS_HEALTH_VIDEO_REGISTRY.keys())
