"""
Occupational Video Registry
============================
Placeholder video URLs for occupational exercises.
Upload actual videos to the URL paths and they will work automatically.
"""

from typing import Dict, Any

# Sprint4: Use centralized config instead of hardcoded URL
from app.core.config import settings

VIDEO_BASE_URL = settings.VIDEO_BASE_URL  # https://videos.myrehab.uz (or env override)


OCCUPATIONAL_VIDEO_REGISTRY: Dict[str, Dict[str, Any]] = {
    "OCC_DRESSING_008": {
        "exercise_id": "OCC_DRESSING_008",
        "video_url": f"{VIDEO_BASE_URL}/occupational/dressing/008.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/occupational/dressing/thumbs/008.jpg",
        "duration_seconds": 90,
    },
    "OCC_DUAL_TASK_010": {
        "exercise_id": "OCC_DUAL_TASK_010",
        "video_url": f"{VIDEO_BASE_URL}/occupational/dual/task_010.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/occupational/dual/thumbs/task_010.jpg",
        "duration_seconds": 90,
    },
    "OCC_ERGO_DESK_SETUP_001": {
        "exercise_id": "OCC_ERGO_DESK_SETUP_001",
        "video_url": f"{VIDEO_BASE_URL}/occupational/ergo/desk_setup_001.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/occupational/ergo/thumbs/desk_setup_001.jpg",
        "duration_seconds": 90,
    },
    "OCC_GRIP_006": {
        "exercise_id": "OCC_GRIP_006",
        "video_url": f"{VIDEO_BASE_URL}/occupational/grip/006.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/occupational/grip/thumbs/006.jpg",
        "duration_seconds": 90,
    },
    "OCC_HANDWRITING_011": {
        "exercise_id": "OCC_HANDWRITING_011",
        "video_url": f"{VIDEO_BASE_URL}/occupational/handwriting/011.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/occupational/handwriting/thumbs/011.jpg",
        "duration_seconds": 90,
    },
    "OCC_KITCHEN_007": {
        "exercise_id": "OCC_KITCHEN_007",
        "video_url": f"{VIDEO_BASE_URL}/occupational/kitchen/007.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/occupational/kitchen/thumbs/007.jpg",
        "duration_seconds": 90,
    },
    "OCC_MANUAL_HANDLING_001": {
        "exercise_id": "OCC_MANUAL_HANDLING_001",
        "video_url": f"{VIDEO_BASE_URL}/occupational/manual/handling_001.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/occupational/manual/thumbs/handling_001.jpg",
        "duration_seconds": 90,
    },
    "OCC_MICRO_BREAK_001": {
        "exercise_id": "OCC_MICRO_BREAK_001",
        "video_url": f"{VIDEO_BASE_URL}/occupational/micro/break_001.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/occupational/micro/thumbs/break_001.jpg",
        "duration_seconds": 90,
    },
    "OCC_RTW_GRADED_001": {
        "exercise_id": "OCC_RTW_GRADED_001",
        "video_url": f"{VIDEO_BASE_URL}/occupational/rtw/graded_001.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/occupational/rtw/thumbs/graded_001.jpg",
        "duration_seconds": 90,
    },
    "OCC_STANDING_009": {
        "exercise_id": "OCC_STANDING_009",
        "video_url": f"{VIDEO_BASE_URL}/occupational/standing/009.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/occupational/standing/thumbs/009.jpg",
        "duration_seconds": 90,
    },
    "OCC_VISUAL_SCAN_013": {
        "exercise_id": "OCC_VISUAL_SCAN_013",
        "video_url": f"{VIDEO_BASE_URL}/occupational/visual/scan_013.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/occupational/visual/thumbs/scan_013.jpg",
        "duration_seconds": 90,
    },
    "OCC_WHEELCHAIR_012": {
        "exercise_id": "OCC_WHEELCHAIR_012",
        "video_url": f"{VIDEO_BASE_URL}/occupational/wheelchair/012.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/occupational/wheelchair/thumbs/012.jpg",
        "duration_seconds": 90,
    },
    "OCC_WRIST_RSI_001": {
        "exercise_id": "OCC_WRIST_RSI_001",
        "video_url": f"{VIDEO_BASE_URL}/occupational/wrist/rsi_001.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/occupational/wrist/thumbs/rsi_001.jpg",
        "duration_seconds": 90,
    },
}


def get_occupational_video(exercise_id: str) -> dict:
    """Get video info for a occupational exercise."""
    return OCCUPATIONAL_VIDEO_REGISTRY.get(exercise_id, {})


def get_all_occupational_video_ids() -> list:
    """Get all exercise IDs with video mappings."""
    return list(OCCUPATIONAL_VIDEO_REGISTRY.keys())
