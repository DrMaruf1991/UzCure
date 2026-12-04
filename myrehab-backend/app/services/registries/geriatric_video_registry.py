"""
Geriatric Video Registry
=========================
Placeholder video URLs for geriatric exercises.
Upload actual videos to the URL paths and they will work automatically.
"""

from typing import Dict, Any

# Sprint4: Use centralized config instead of hardcoded URL
from app.core.config import settings

VIDEO_BASE_URL = settings.VIDEO_BASE_URL  # https://videos.myrehab.uz (or env override)


GERIATRIC_VIDEO_REGISTRY: Dict[str, Dict[str, Any]] = {
    "GER_DECON_EARLY_MOBIL_001": {
        "exercise_id": "GER_DECON_EARLY_MOBIL_001",
        "video_url": f"{VIDEO_BASE_URL}/geriatric/decon/early_mobil_001.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/geriatric/decon/thumbs/early_mobil_001.jpg",
        "duration_seconds": 90,
    },
    "GER_DECON_HOME_PROGRAM_001": {
        "exercise_id": "GER_DECON_HOME_PROGRAM_001",
        "video_url": f"{VIDEO_BASE_URL}/geriatric/decon/home_program_001.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/geriatric/decon/thumbs/home_program_001.jpg",
        "duration_seconds": 90,
    },
    "GER_DECON_STANDING_PROG_001": {
        "exercise_id": "GER_DECON_STANDING_PROG_001",
        "video_url": f"{VIDEO_BASE_URL}/geriatric/decon/standing_prog_001.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/geriatric/decon/thumbs/standing_prog_001.jpg",
        "duration_seconds": 90,
    },
    "GER_DEM_GUIDED_WALK_001": {
        "exercise_id": "GER_DEM_GUIDED_WALK_001",
        "video_url": f"{VIDEO_BASE_URL}/geriatric/dem/guided_walk_001.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/geriatric/dem/thumbs/guided_walk_001.jpg",
        "duration_seconds": 90,
    },
    "GER_DEM_MUSIC_MOVE_001": {
        "exercise_id": "GER_DEM_MUSIC_MOVE_001",
        "video_url": f"{VIDEO_BASE_URL}/geriatric/dem/music_move_001.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/geriatric/dem/thumbs/music_move_001.jpg",
        "duration_seconds": 90,
    },
    "GER_DEM_SEATED_GROUP_001": {
        "exercise_id": "GER_DEM_SEATED_GROUP_001",
        "video_url": f"{VIDEO_BASE_URL}/geriatric/dem/seated_group_001.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/geriatric/dem/thumbs/seated_group_001.jpg",
        "duration_seconds": 90,
    },
    "GER_FALL_BACKWARD_WALK_001": {
        "exercise_id": "GER_FALL_BACKWARD_WALK_001",
        "video_url": f"{VIDEO_BASE_URL}/geriatric/fall/backward_walk_001.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/geriatric/fall/thumbs/backward_walk_001.jpg",
        "duration_seconds": 90,
    },
    "GER_FALL_CALF_RAISE_001": {
        "exercise_id": "GER_FALL_CALF_RAISE_001",
        "video_url": f"{VIDEO_BASE_URL}/geriatric/fall/calf_raise_001.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/geriatric/fall/thumbs/calf_raise_001.jpg",
        "duration_seconds": 90,
    },
    "GER_FALL_DUAL_TASK_001": {
        "exercise_id": "GER_FALL_DUAL_TASK_001",
        "video_url": f"{VIDEO_BASE_URL}/geriatric/fall/dual_task_001.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/geriatric/fall/thumbs/dual_task_001.jpg",
        "duration_seconds": 90,
    },
    "GER_FALL_GETUP_FLOOR_001": {
        "exercise_id": "GER_FALL_GETUP_FLOOR_001",
        "video_url": f"{VIDEO_BASE_URL}/geriatric/fall/getup_floor_001.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/geriatric/fall/thumbs/getup_floor_001.jpg",
        "duration_seconds": 90,
    },
    "GER_FALL_HEAD_TURN_001": {
        "exercise_id": "GER_FALL_HEAD_TURN_001",
        "video_url": f"{VIDEO_BASE_URL}/geriatric/fall/head_turn_001.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/geriatric/fall/thumbs/head_turn_001.jpg",
        "duration_seconds": 90,
    },
    "GER_FALL_HEEL_TOE_WALK_001": {
        "exercise_id": "GER_FALL_HEEL_TOE_WALK_001",
        "video_url": f"{VIDEO_BASE_URL}/geriatric/fall/heel_toe_walk_001.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/geriatric/fall/thumbs/heel_toe_walk_001.jpg",
        "duration_seconds": 90,
    },
    "GER_FALL_KNEE_BEND_001": {
        "exercise_id": "GER_FALL_KNEE_BEND_001",
        "video_url": f"{VIDEO_BASE_URL}/geriatric/fall/knee_bend_001.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/geriatric/fall/thumbs/knee_bend_001.jpg",
        "duration_seconds": 90,
    },
    "GER_FALL_OBSTACLE_WALK_001": {
        "exercise_id": "GER_FALL_OBSTACLE_WALK_001",
        "video_url": f"{VIDEO_BASE_URL}/geriatric/fall/obstacle_walk_001.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/geriatric/fall/thumbs/obstacle_walk_001.jpg",
        "duration_seconds": 90,
    },
    "GER_FALL_SIDE_STEP_001": {
        "exercise_id": "GER_FALL_SIDE_STEP_001",
        "video_url": f"{VIDEO_BASE_URL}/geriatric/fall/side_step_001.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/geriatric/fall/thumbs/side_step_001.jpg",
        "duration_seconds": 90,
    },
    "GER_FALL_SINGLE_LEG_001": {
        "exercise_id": "GER_FALL_SINGLE_LEG_001",
        "video_url": f"{VIDEO_BASE_URL}/geriatric/fall/single_leg_001.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/geriatric/fall/thumbs/single_leg_001.jpg",
        "duration_seconds": 90,
    },
    "GER_FALL_SIT_STAND_001": {
        "exercise_id": "GER_FALL_SIT_STAND_001",
        "video_url": f"{VIDEO_BASE_URL}/geriatric/fall/sit_stand_001.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/geriatric/fall/thumbs/sit_stand_001.jpg",
        "duration_seconds": 90,
    },
    "GER_FALL_STAIR_TRAIN_001": {
        "exercise_id": "GER_FALL_STAIR_TRAIN_001",
        "video_url": f"{VIDEO_BASE_URL}/geriatric/fall/stair_train_001.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/geriatric/fall/thumbs/stair_train_001.jpg",
        "duration_seconds": 90,
    },
    "GER_FALL_TAI_CHI_001": {
        "exercise_id": "GER_FALL_TAI_CHI_001",
        "video_url": f"{VIDEO_BASE_URL}/geriatric/fall/tai_chi_001.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/geriatric/fall/thumbs/tai_chi_001.jpg",
        "duration_seconds": 90,
    },
    "GER_FALL_TANDEM_STAND_001": {
        "exercise_id": "GER_FALL_TANDEM_STAND_001",
        "video_url": f"{VIDEO_BASE_URL}/geriatric/fall/tandem_stand_001.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/geriatric/fall/thumbs/tandem_stand_001.jpg",
        "duration_seconds": 90,
    },
    "GER_FRAIL_BAND_SEATED_001": {
        "exercise_id": "GER_FRAIL_BAND_SEATED_001",
        "video_url": f"{VIDEO_BASE_URL}/geriatric/frail/band_seated_001.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/geriatric/frail/thumbs/band_seated_001.jpg",
        "duration_seconds": 90,
    },
    "GER_FRAIL_BED_EXERCISES_001": {
        "exercise_id": "GER_FRAIL_BED_EXERCISES_001",
        "video_url": f"{VIDEO_BASE_URL}/geriatric/frail/bed_exercises_001.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/geriatric/frail/thumbs/bed_exercises_001.jpg",
        "duration_seconds": 90,
    },
    "GER_FRAIL_GAIT_SPEED_001": {
        "exercise_id": "GER_FRAIL_GAIT_SPEED_001",
        "video_url": f"{VIDEO_BASE_URL}/geriatric/frail/gait_speed_001.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/geriatric/frail/thumbs/gait_speed_001.jpg",
        "duration_seconds": 90,
    },
    "GER_FRAIL_SEATED_MARCH_001": {
        "exercise_id": "GER_FRAIL_SEATED_MARCH_001",
        "video_url": f"{VIDEO_BASE_URL}/geriatric/frail/seated_march_001.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/geriatric/frail/thumbs/seated_march_001.jpg",
        "duration_seconds": 90,
    },
    "GER_FRAIL_WALL_PUSHUP_001": {
        "exercise_id": "GER_FRAIL_WALL_PUSHUP_001",
        "video_url": f"{VIDEO_BASE_URL}/geriatric/frail/wall_pushup_001.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/geriatric/frail/thumbs/wall_pushup_001.jpg",
        "duration_seconds": 90,
    },
    "GER_OSTEO_AVOID_FLEX_001": {
        "exercise_id": "GER_OSTEO_AVOID_FLEX_001",
        "video_url": f"{VIDEO_BASE_URL}/geriatric/osteo/avoid_flex_001.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/geriatric/osteo/thumbs/avoid_flex_001.jpg",
        "duration_seconds": 90,
    },
    "GER_OSTEO_BACK_EXT_001": {
        "exercise_id": "GER_OSTEO_BACK_EXT_001",
        "video_url": f"{VIDEO_BASE_URL}/geriatric/osteo/back_ext_001.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/geriatric/osteo/thumbs/back_ext_001.jpg",
        "duration_seconds": 90,
    },
    "GER_OSTEO_HEEL_DROP_001": {
        "exercise_id": "GER_OSTEO_HEEL_DROP_001",
        "video_url": f"{VIDEO_BASE_URL}/geriatric/osteo/heel_drop_001.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/geriatric/osteo/thumbs/heel_drop_001.jpg",
        "duration_seconds": 90,
    },
    "GER_OSTEO_SQUAT_001": {
        "exercise_id": "GER_OSTEO_SQUAT_001",
        "video_url": f"{VIDEO_BASE_URL}/geriatric/osteo/squat_001.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/geriatric/osteo/thumbs/squat_001.jpg",
        "duration_seconds": 90,
    },
    "GER_OSTEO_WEIGHT_BEAR_001": {
        "exercise_id": "GER_OSTEO_WEIGHT_BEAR_001",
        "video_url": f"{VIDEO_BASE_URL}/geriatric/osteo/weight_bear_001.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/geriatric/osteo/thumbs/weight_bear_001.jpg",
        "duration_seconds": 90,
    },
    "GER_SARC_CHEST_PRESS_001": {
        "exercise_id": "GER_SARC_CHEST_PRESS_001",
        "video_url": f"{VIDEO_BASE_URL}/geriatric/sarc/chest_press_001.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/geriatric/sarc/thumbs/chest_press_001.jpg",
        "duration_seconds": 90,
    },
    "GER_SARC_DEADLIFT_001": {
        "exercise_id": "GER_SARC_DEADLIFT_001",
        "video_url": f"{VIDEO_BASE_URL}/geriatric/sarc/deadlift_001.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/geriatric/sarc/thumbs/deadlift_001.jpg",
        "duration_seconds": 90,
    },
    "GER_SARC_KNEE_EXT_001": {
        "exercise_id": "GER_SARC_KNEE_EXT_001",
        "video_url": f"{VIDEO_BASE_URL}/geriatric/sarc/knee_ext_001.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/geriatric/sarc/thumbs/knee_ext_001.jpg",
        "duration_seconds": 90,
    },
    "GER_SARC_LEG_PRESS_001": {
        "exercise_id": "GER_SARC_LEG_PRESS_001",
        "video_url": f"{VIDEO_BASE_URL}/geriatric/sarc/leg_press_001.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/geriatric/sarc/thumbs/leg_press_001.jpg",
        "duration_seconds": 90,
    },
    "GER_SARC_ROW_001": {
        "exercise_id": "GER_SARC_ROW_001",
        "video_url": f"{VIDEO_BASE_URL}/geriatric/sarc/row_001.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/geriatric/sarc/thumbs/row_001.jpg",
        "duration_seconds": 90,
    },
}


def get_geriatric_video(exercise_id: str) -> dict:
    """Get video info for a geriatric exercise."""
    return GERIATRIC_VIDEO_REGISTRY.get(exercise_id, {})


def get_all_geriatric_video_ids() -> list:
    """Get all exercise IDs with video mappings."""
    return list(GERIATRIC_VIDEO_REGISTRY.keys())
