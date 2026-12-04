"""
Chronic Pain Video Registry
============================
Placeholder video URLs for chronic_pain exercises.
Upload actual videos to the URL paths and they will work automatically.
"""

from typing import Dict, Any

# Sprint4: Use centralized config instead of hardcoded URL
from app.core.config import settings

VIDEO_BASE_URL = settings.VIDEO_BASE_URL  # https://videos.myrehab.uz (or env override)


CHRONIC_PAIN_VIDEO_REGISTRY: Dict[str, Dict[str, Any]] = {
    "CP_CRPS_DESENSIT_001": {
        "exercise_id": "CP_CRPS_DESENSIT_001",
        "video_url": f"{VIDEO_BASE_URL}/chronic_pain/crps/desensit_001.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/chronic_pain/crps/thumbs/desensit_001.jpg",
        "duration_seconds": 90,
    },
    "CP_CRPS_GMI_IMAGERY_001": {
        "exercise_id": "CP_CRPS_GMI_IMAGERY_001",
        "video_url": f"{VIDEO_BASE_URL}/chronic_pain/crps/gmi_imagery_001.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/chronic_pain/crps/thumbs/gmi_imagery_001.jpg",
        "duration_seconds": 90,
    },
    "CP_CRPS_GMI_LATERALITY_001": {
        "exercise_id": "CP_CRPS_GMI_LATERALITY_001",
        "video_url": f"{VIDEO_BASE_URL}/chronic_pain/crps/gmi_laterality_001.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/chronic_pain/crps/thumbs/gmi_laterality_001.jpg",
        "duration_seconds": 90,
    },
    "CP_CRPS_GMI_MIRROR_001": {
        "exercise_id": "CP_CRPS_GMI_MIRROR_001",
        "video_url": f"{VIDEO_BASE_URL}/chronic_pain/crps/gmi_mirror_001.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/chronic_pain/crps/thumbs/gmi_mirror_001.jpg",
        "duration_seconds": 90,
    },
    "CP_CRPS_GRADED_EXPOSURE_001": {
        "exercise_id": "CP_CRPS_GRADED_EXPOSURE_001",
        "video_url": f"{VIDEO_BASE_URL}/chronic_pain/crps/graded_exposure_001.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/chronic_pain/crps/thumbs/graded_exposure_001.jpg",
        "duration_seconds": 90,
    },
    "CP_CRPS_STRESS_LOADING_001": {
        "exercise_id": "CP_CRPS_STRESS_LOADING_001",
        "video_url": f"{VIDEO_BASE_URL}/chronic_pain/crps/stress_loading_001.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/chronic_pain/crps/thumbs/stress_loading_001.jpg",
        "duration_seconds": 90,
    },
    "CP_CS_BODY_SCAN_001": {
        "exercise_id": "CP_CS_BODY_SCAN_001",
        "video_url": f"{VIDEO_BASE_URL}/chronic_pain/cs/body_scan_001.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/chronic_pain/cs/thumbs/body_scan_001.jpg",
        "duration_seconds": 90,
    },
    "CP_CS_GRADED_ACTIVITY_001": {
        "exercise_id": "CP_CS_GRADED_ACTIVITY_001",
        "video_url": f"{VIDEO_BASE_URL}/chronic_pain/cs/graded_activity_001.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/chronic_pain/cs/thumbs/graded_activity_001.jpg",
        "duration_seconds": 90,
    },
    "CP_FMS_AQUATIC_001": {
        "exercise_id": "CP_FMS_AQUATIC_001",
        "video_url": f"{VIDEO_BASE_URL}/chronic_pain/fms/aquatic_001.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/chronic_pain/fms/thumbs/aquatic_001.jpg",
        "duration_seconds": 90,
    },
    "CP_FMS_PACING_001": {
        "exercise_id": "CP_FMS_PACING_001",
        "video_url": f"{VIDEO_BASE_URL}/chronic_pain/fms/pacing_001.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/chronic_pain/fms/thumbs/pacing_001.jpg",
        "duration_seconds": 90,
    },
    "CP_FMS_RESISTANCE_001": {
        "exercise_id": "CP_FMS_RESISTANCE_001",
        "video_url": f"{VIDEO_BASE_URL}/chronic_pain/fms/resistance_001.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/chronic_pain/fms/thumbs/resistance_001.jpg",
        "duration_seconds": 90,
    },
    "CP_FMS_SLEEP_HYGIENE_001": {
        "exercise_id": "CP_FMS_SLEEP_HYGIENE_001",
        "video_url": f"{VIDEO_BASE_URL}/chronic_pain/fms/sleep_hygiene_001.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/chronic_pain/fms/thumbs/sleep_hygiene_001.jpg",
        "duration_seconds": 90,
    },
    "CP_FMS_STRETCH_001": {
        "exercise_id": "CP_FMS_STRETCH_001",
        "video_url": f"{VIDEO_BASE_URL}/chronic_pain/fms/stretch_001.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/chronic_pain/fms/thumbs/stretch_001.jpg",
        "duration_seconds": 90,
    },
    "CP_FMS_TAI_CHI_001": {
        "exercise_id": "CP_FMS_TAI_CHI_001",
        "video_url": f"{VIDEO_BASE_URL}/chronic_pain/fms/tai_chi_001.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/chronic_pain/fms/thumbs/tai_chi_001.jpg",
        "duration_seconds": 90,
    },
    "CP_FMS_WALK_001": {
        "exercise_id": "CP_FMS_WALK_001",
        "video_url": f"{VIDEO_BASE_URL}/chronic_pain/fms/walk_001.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/chronic_pain/fms/thumbs/walk_001.jpg",
        "duration_seconds": 90,
    },
    "CP_FMS_YOGA_001": {
        "exercise_id": "CP_FMS_YOGA_001",
        "video_url": f"{VIDEO_BASE_URL}/chronic_pain/fms/yoga_001.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/chronic_pain/fms/thumbs/yoga_001.jpg",
        "duration_seconds": 90,
    },
    "CP_MFP_FOAM_ROLL_001": {
        "exercise_id": "CP_MFP_FOAM_ROLL_001",
        "video_url": f"{VIDEO_BASE_URL}/chronic_pain/mfp/foam_roll_001.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/chronic_pain/mfp/thumbs/foam_roll_001.jpg",
        "duration_seconds": 90,
    },
    "CP_MFP_POSTURE_001": {
        "exercise_id": "CP_MFP_POSTURE_001",
        "video_url": f"{VIDEO_BASE_URL}/chronic_pain/mfp/posture_001.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/chronic_pain/mfp/thumbs/posture_001.jpg",
        "duration_seconds": 90,
    },
    "CP_MFP_SELF_RELEASE_001": {
        "exercise_id": "CP_MFP_SELF_RELEASE_001",
        "video_url": f"{VIDEO_BASE_URL}/chronic_pain/mfp/self_release_001.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/chronic_pain/mfp/thumbs/self_release_001.jpg",
        "duration_seconds": 90,
    },
    "CP_MFP_STRETCH_SPRAY_001": {
        "exercise_id": "CP_MFP_STRETCH_SPRAY_001",
        "video_url": f"{VIDEO_BASE_URL}/chronic_pain/mfp/stretch_spray_001.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/chronic_pain/mfp/thumbs/stretch_spray_001.jpg",
        "duration_seconds": 90,
    },
    "CP_PNE_EDUCATION_001": {
        "exercise_id": "CP_PNE_EDUCATION_001",
        "video_url": f"{VIDEO_BASE_URL}/chronic_pain/pne/education_001.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/chronic_pain/pne/thumbs/education_001.jpg",
        "duration_seconds": 90,
    },
    "CP_TMD_JAW_OPENING_001": {
        "exercise_id": "CP_TMD_JAW_OPENING_001",
        "video_url": f"{VIDEO_BASE_URL}/chronic_pain/tmd/jaw_opening_001.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/chronic_pain/tmd/thumbs/jaw_opening_001.jpg",
        "duration_seconds": 90,
    },
    "CP_TMD_LATERAL_001": {
        "exercise_id": "CP_TMD_LATERAL_001",
        "video_url": f"{VIDEO_BASE_URL}/chronic_pain/tmd/lateral_001.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/chronic_pain/tmd/thumbs/lateral_001.jpg",
        "duration_seconds": 90,
    },
    "CP_TMD_MASSETER_RELEASE_001": {
        "exercise_id": "CP_TMD_MASSETER_RELEASE_001",
        "video_url": f"{VIDEO_BASE_URL}/chronic_pain/tmd/masseter_release_001.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/chronic_pain/tmd/thumbs/masseter_release_001.jpg",
        "duration_seconds": 90,
    },
    "CP_TMD_RELAXED_JAW_001": {
        "exercise_id": "CP_TMD_RELAXED_JAW_001",
        "video_url": f"{VIDEO_BASE_URL}/chronic_pain/tmd/relaxed_jaw_001.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/chronic_pain/tmd/thumbs/relaxed_jaw_001.jpg",
        "duration_seconds": 90,
    },
}


def get_chronic_pain_video(exercise_id: str) -> dict:
    """Get video info for a chronic_pain exercise."""
    return CHRONIC_PAIN_VIDEO_REGISTRY.get(exercise_id, {})


def get_all_chronic_pain_video_ids() -> list:
    """Get all exercise IDs with video mappings."""
    return list(CHRONIC_PAIN_VIDEO_REGISTRY.keys())
