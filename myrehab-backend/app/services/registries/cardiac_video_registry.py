"""
Cardiac Video Registry v1.0
===========================
Video mappings for all cardiac rehabilitation exercises.

Created: January 2026
Version: 1.0.0
"""

from typing import Dict, Optional, Any

# Sprint4: Use centralized config instead of hardcoded URL
from app.core.config import settings

VIDEO_BASE_URL = settings.VIDEO_BASE_URL  # https://videos.myrehab.uz (or env override)


CARDIAC_VIDEO_REGISTRY: Dict[str, Dict[str, Any]] = {
    # ========================================================================
    # WARM-UP EXERCISES (15)
    # ========================================================================
    "CR_WARMUP_SEATED_MARCH_001": {
        "exercise_id": "CR_WARMUP_SEATED_MARCH_001",
        "video_url": f"{VIDEO_BASE_URL}/cardiac/warmup/seated_march.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/cardiac/warmup/thumbs/seated_march.jpg",
        "duration_seconds": 60,
    },
    "CR_WARMUP_STANDING_MARCH_001": {
        "exercise_id": "CR_WARMUP_STANDING_MARCH_001",
        "video_url": f"{VIDEO_BASE_URL}/cardiac/warmup/standing_march.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/cardiac/warmup/thumbs/standing_march.jpg",
        "duration_seconds": 60,
    },
    "CR_WARMUP_ANKLE_PUMPS_001": {
        "exercise_id": "CR_WARMUP_ANKLE_PUMPS_001",
        "video_url": f"{VIDEO_BASE_URL}/cardiac/warmup/ankle_pumps.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/cardiac/warmup/thumbs/ankle_pumps.jpg",
        "duration_seconds": 45,
    },
    "CR_WARMUP_ANKLE_CIRCLES_001": {
        "exercise_id": "CR_WARMUP_ANKLE_CIRCLES_001",
        "video_url": f"{VIDEO_BASE_URL}/cardiac/warmup/ankle_circles.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/cardiac/warmup/thumbs/ankle_circles.jpg",
        "duration_seconds": 45,
    },
    "CR_WARMUP_SHOULDER_ROLLS_001": {
        "exercise_id": "CR_WARMUP_SHOULDER_ROLLS_001",
        "video_url": f"{VIDEO_BASE_URL}/cardiac/warmup/shoulder_rolls.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/cardiac/warmup/thumbs/shoulder_rolls.jpg",
        "duration_seconds": 45,
    },
    "CR_WARMUP_ARM_CIRCLES_001": {
        "exercise_id": "CR_WARMUP_ARM_CIRCLES_001",
        "video_url": f"{VIDEO_BASE_URL}/cardiac/warmup/arm_circles.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/cardiac/warmup/thumbs/arm_circles.jpg",
        "duration_seconds": 45,
    },
    "CR_WARMUP_TRUNK_ROTATION_001": {
        "exercise_id": "CR_WARMUP_TRUNK_ROTATION_001",
        "video_url": f"{VIDEO_BASE_URL}/cardiac/warmup/trunk_rotation.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/cardiac/warmup/thumbs/trunk_rotation.jpg",
        "duration_seconds": 45,
    },
    "CR_WARMUP_HEEL_TOE_ROCK_001": {
        "exercise_id": "CR_WARMUP_HEEL_TOE_ROCK_001",
        "video_url": f"{VIDEO_BASE_URL}/cardiac/warmup/heel_toe_rock.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/cardiac/warmup/thumbs/heel_toe_rock.jpg",
        "duration_seconds": 45,
    },
    "CR_WARMUP_SIDE_STEP_001": {
        "exercise_id": "CR_WARMUP_SIDE_STEP_001",
        "video_url": f"{VIDEO_BASE_URL}/cardiac/warmup/side_step.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/cardiac/warmup/thumbs/side_step.jpg",
        "duration_seconds": 60,
    },
    "CR_WARMUP_STEP_TOUCH_001": {
        "exercise_id": "CR_WARMUP_STEP_TOUCH_001",
        "video_url": f"{VIDEO_BASE_URL}/cardiac/warmup/step_touch.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/cardiac/warmup/thumbs/step_touch.jpg",
        "duration_seconds": 60,
    },
    "CR_WARMUP_ARM_SWINGS_001": {
        "exercise_id": "CR_WARMUP_ARM_SWINGS_001",
        "video_url": f"{VIDEO_BASE_URL}/cardiac/warmup/arm_swings.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/cardiac/warmup/thumbs/arm_swings.jpg",
        "duration_seconds": 45,
    },
    "CR_WARMUP_SHOULDER_SHRUGS_001": {
        "exercise_id": "CR_WARMUP_SHOULDER_SHRUGS_001",
        "video_url": f"{VIDEO_BASE_URL}/cardiac/warmup/shoulder_shrugs.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/cardiac/warmup/thumbs/shoulder_shrugs.jpg",
        "duration_seconds": 45,
    },
    "CR_WARMUP_NECK_TURNS_001": {
        "exercise_id": "CR_WARMUP_NECK_TURNS_001",
        "video_url": f"{VIDEO_BASE_URL}/cardiac/warmup/neck_turns.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/cardiac/warmup/thumbs/neck_turns.jpg",
        "duration_seconds": 45,
    },
    "CR_WARMUP_WRIST_CIRCLES_001": {
        "exercise_id": "CR_WARMUP_WRIST_CIRCLES_001",
        "video_url": f"{VIDEO_BASE_URL}/cardiac/warmup/wrist_circles.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/cardiac/warmup/thumbs/wrist_circles.jpg",
        "duration_seconds": 30,
    },
    "CR_WARMUP_HIP_CIRCLES_001": {
        "exercise_id": "CR_WARMUP_HIP_CIRCLES_001",
        "video_url": f"{VIDEO_BASE_URL}/cardiac/warmup/hip_circles.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/cardiac/warmup/thumbs/hip_circles.jpg",
        "duration_seconds": 45,
    },
    # ========================================================================
    # AEROBIC EXERCISES (25)
    # ========================================================================
    "CR_WALK_TREADMILL_FLAT_001": {
        "exercise_id": "CR_WALK_TREADMILL_FLAT_001",
        "video_url": f"{VIDEO_BASE_URL}/cardiac/aerobic/treadmill_flat.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/cardiac/aerobic/thumbs/treadmill_flat.jpg",
        "duration_seconds": 120,
    },
    "CR_WALK_TREADMILL_INCLINE_001": {
        "exercise_id": "CR_WALK_TREADMILL_INCLINE_001",
        "video_url": f"{VIDEO_BASE_URL}/cardiac/aerobic/treadmill_incline.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/cardiac/aerobic/thumbs/treadmill_incline.jpg",
        "duration_seconds": 120,
    },
    "CR_WALK_OVERGROUND_STEADY_001": {
        "exercise_id": "CR_WALK_OVERGROUND_STEADY_001",
        "video_url": f"{VIDEO_BASE_URL}/cardiac/aerobic/overground_walk.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/cardiac/aerobic/thumbs/overground_walk.jpg",
        "duration_seconds": 90,
    },
    "CR_WALK_INTERVAL_001": {
        "exercise_id": "CR_WALK_INTERVAL_001",
        "video_url": f"{VIDEO_BASE_URL}/cardiac/aerobic/interval_walk.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/cardiac/aerobic/thumbs/interval_walk.jpg",
        "duration_seconds": 120,
    },
    "CR_WALK_OUTDOOR_001": {
        "exercise_id": "CR_WALK_OUTDOOR_001",
        "video_url": f"{VIDEO_BASE_URL}/cardiac/aerobic/outdoor_walk.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/cardiac/aerobic/thumbs/outdoor_walk.jpg",
        "duration_seconds": 90,
    },
    "CR_WALK_NORDIC_001": {
        "exercise_id": "CR_WALK_NORDIC_001",
        "video_url": f"{VIDEO_BASE_URL}/cardiac/aerobic/nordic_walk.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/cardiac/aerobic/thumbs/nordic_walk.jpg",
        "duration_seconds": 120,
    },
    "CR_WALK_BRISK_001": {
        "exercise_id": "CR_WALK_BRISK_001",
        "video_url": f"{VIDEO_BASE_URL}/cardiac/aerobic/brisk_walk.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/cardiac/aerobic/thumbs/brisk_walk.jpg",
        "duration_seconds": 90,
    },
    "CR_WALK_HILL_001": {
        "exercise_id": "CR_WALK_HILL_001",
        "video_url": f"{VIDEO_BASE_URL}/cardiac/aerobic/hill_walk.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/cardiac/aerobic/thumbs/hill_walk.jpg",
        "duration_seconds": 90,
    },
    "CR_WALK_SPEED_PLAY_001": {
        "exercise_id": "CR_WALK_SPEED_PLAY_001",
        "video_url": f"{VIDEO_BASE_URL}/cardiac/aerobic/speed_play.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/cardiac/aerobic/thumbs/speed_play.jpg",
        "duration_seconds": 120,
    },
    "CR_WALK_STOPS_TURNS_001": {
        "exercise_id": "CR_WALK_STOPS_TURNS_001",
        "video_url": f"{VIDEO_BASE_URL}/cardiac/aerobic/stops_turns.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/cardiac/aerobic/thumbs/stops_turns.jpg",
        "duration_seconds": 90,
    },
    "CR_WALK_CARRY_001": {
        "exercise_id": "CR_WALK_CARRY_001",
        "video_url": f"{VIDEO_BASE_URL}/cardiac/aerobic/walk_carry.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/cardiac/aerobic/thumbs/walk_carry.jpg",
        "duration_seconds": 90,
    },
    "CR_AEROBIC_ELLIPTICAL_001": {
        "exercise_id": "CR_AEROBIC_ELLIPTICAL_001",
        "video_url": f"{VIDEO_BASE_URL}/cardiac/aerobic/elliptical.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/cardiac/aerobic/thumbs/elliptical.jpg",
        "duration_seconds": 120,
    },
    "CR_AEROBIC_STEPPER_001": {
        "exercise_id": "CR_AEROBIC_STEPPER_001",
        "video_url": f"{VIDEO_BASE_URL}/cardiac/aerobic/recumbent_stepper.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/cardiac/aerobic/thumbs/recumbent_stepper.jpg",
        "duration_seconds": 120,
    },
    "CR_AEROBIC_SEATED_001": {
        "exercise_id": "CR_AEROBIC_SEATED_001",
        "video_url": f"{VIDEO_BASE_URL}/cardiac/aerobic/seated_aerobics.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/cardiac/aerobic/thumbs/seated_aerobics.jpg",
        "duration_seconds": 180,
    },
    "CR_AEROBIC_ROWING_001": {
        "exercise_id": "CR_AEROBIC_ROWING_001",
        "video_url": f"{VIDEO_BASE_URL}/cardiac/aerobic/rowing.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/cardiac/aerobic/thumbs/rowing.jpg",
        "duration_seconds": 120,
    },
    "CR_AEROBIC_STAIRS_001": {
        "exercise_id": "CR_AEROBIC_STAIRS_001",
        "video_url": f"{VIDEO_BASE_URL}/cardiac/aerobic/stair_climb.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/cardiac/aerobic/thumbs/stair_climb.jpg",
        "duration_seconds": 90,
    },
    "CR_AEROBIC_LOW_IMPACT_001": {
        "exercise_id": "CR_AEROBIC_LOW_IMPACT_001",
        "video_url": f"{VIDEO_BASE_URL}/cardiac/aerobic/low_impact_circuit.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/cardiac/aerobic/thumbs/low_impact_circuit.jpg",
        "duration_seconds": 180,
    },
    "CR_AEROBIC_DANCE_001": {
        "exercise_id": "CR_AEROBIC_DANCE_001",
        "video_url": f"{VIDEO_BASE_URL}/cardiac/aerobic/dance_cardio.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/cardiac/aerobic/thumbs/dance_cardio.jpg",
        "duration_seconds": 180,
    },
    "CR_AEROBIC_SHADOW_BOX_001": {
        "exercise_id": "CR_AEROBIC_SHADOW_BOX_001",
        "video_url": f"{VIDEO_BASE_URL}/cardiac/aerobic/shadow_box.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/cardiac/aerobic/thumbs/shadow_box.jpg",
        "duration_seconds": 120,
    },
    "CR_AEROBIC_HIIT_001": {
        "exercise_id": "CR_AEROBIC_HIIT_001",
        "video_url": f"{VIDEO_BASE_URL}/cardiac/aerobic/hiit_protocol.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/cardiac/aerobic/thumbs/hiit_protocol.jpg",
        "duration_seconds": 240,
    },
    "CR_AEROBIC_MICRO_BOUT_001": {
        "exercise_id": "CR_AEROBIC_MICRO_BOUT_001",
        "video_url": f"{VIDEO_BASE_URL}/cardiac/aerobic/micro_bout.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/cardiac/aerobic/thumbs/micro_bout.jpg",
        "duration_seconds": 90,
    },
    "CR_AEROBIC_ARM_ERGOMETER_001": {
        "exercise_id": "CR_AEROBIC_ARM_ERGOMETER_001",
        "video_url": f"{VIDEO_BASE_URL}/cardiac/aerobic/arm_ergometer.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/cardiac/aerobic/thumbs/arm_ergometer.jpg",
        "duration_seconds": 120,
    },
    "CR_AEROBIC_WATER_WALK_001": {
        "exercise_id": "CR_AEROBIC_WATER_WALK_001",
        "video_url": f"{VIDEO_BASE_URL}/cardiac/aerobic/water_walk.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/cardiac/aerobic/thumbs/water_walk.jpg",
        "duration_seconds": 120,
    },
    "CR_AEROBIC_AQUA_001": {
        "exercise_id": "CR_AEROBIC_AQUA_001",
        "video_url": f"{VIDEO_BASE_URL}/cardiac/aerobic/aqua_aerobics.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/cardiac/aerobic/thumbs/aqua_aerobics.jpg",
        "duration_seconds": 180,
    },
    # ========================================================================
    # CYCLING EXERCISES (12)
    # ========================================================================
    "CR_CYCLE_UPRIGHT_STEADY_001": {
        "exercise_id": "CR_CYCLE_UPRIGHT_STEADY_001",
        "video_url": f"{VIDEO_BASE_URL}/cardiac/cycling/upright_steady.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/cardiac/cycling/thumbs/upright_steady.jpg",
        "duration_seconds": 120,
    },
    "CR_CYCLE_RECUMBENT_STEADY_001": {
        "exercise_id": "CR_CYCLE_RECUMBENT_STEADY_001",
        "video_url": f"{VIDEO_BASE_URL}/cardiac/cycling/recumbent_steady.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/cardiac/cycling/thumbs/recumbent_steady.jpg",
        "duration_seconds": 120,
    },
    "CR_CYCLE_INTERVAL_001": {
        "exercise_id": "CR_CYCLE_INTERVAL_001",
        "video_url": f"{VIDEO_BASE_URL}/cardiac/cycling/cycle_intervals.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/cardiac/cycling/thumbs/cycle_intervals.jpg",
        "duration_seconds": 120,
    },
    "CR_CYCLE_WARMUP_RAMP_001": {
        "exercise_id": "CR_CYCLE_WARMUP_RAMP_001",
        "video_url": f"{VIDEO_BASE_URL}/cardiac/cycling/warmup_ramp.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/cardiac/cycling/thumbs/warmup_ramp.jpg",
        "duration_seconds": 90,
    },
    "CR_CYCLE_COOLDOWN_TAPER_001": {
        "exercise_id": "CR_CYCLE_COOLDOWN_TAPER_001",
        "video_url": f"{VIDEO_BASE_URL}/cardiac/cycling/cooldown_taper.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/cardiac/cycling/thumbs/cooldown_taper.jpg",
        "duration_seconds": 90,
    },
    "CR_CYCLE_CADENCE_001": {
        "exercise_id": "CR_CYCLE_CADENCE_001",
        "video_url": f"{VIDEO_BASE_URL}/cardiac/cycling/cadence_drills.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/cardiac/cycling/thumbs/cadence_drills.jpg",
        "duration_seconds": 90,
    },
    "CR_CYCLE_LOW_RPM_001": {
        "exercise_id": "CR_CYCLE_LOW_RPM_001",
        "video_url": f"{VIDEO_BASE_URL}/cardiac/cycling/low_rpm.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/cardiac/cycling/thumbs/low_rpm.jpg",
        "duration_seconds": 90,
    },
    "CR_CYCLE_RECUMBENT_HF_001": {
        "exercise_id": "CR_CYCLE_RECUMBENT_HF_001",
        "video_url": f"{VIDEO_BASE_URL}/cardiac/cycling/recumbent_hf.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/cardiac/cycling/thumbs/recumbent_hf.jpg",
        "duration_seconds": 120,
    },
    "CR_CYCLE_UPRIGHT_PROG_001": {
        "exercise_id": "CR_CYCLE_UPRIGHT_PROG_001",
        "video_url": f"{VIDEO_BASE_URL}/cardiac/cycling/upright_prog.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/cardiac/cycling/thumbs/upright_prog.jpg",
        "duration_seconds": 120,
    },
    "CR_CYCLE_DUAL_ACTION_001": {
        "exercise_id": "CR_CYCLE_DUAL_ACTION_001",
        "video_url": f"{VIDEO_BASE_URL}/cardiac/cycling/dual_action.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/cardiac/cycling/thumbs/dual_action.jpg",
        "duration_seconds": 120,
    },
    "CR_CYCLE_OUTDOOR_001": {
        "exercise_id": "CR_CYCLE_OUTDOOR_001",
        "video_url": f"{VIDEO_BASE_URL}/cardiac/cycling/outdoor_cycle.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/cardiac/cycling/thumbs/outdoor_cycle.jpg",
        "duration_seconds": 120,
    },
    "CR_CYCLE_LEMOND_001": {
        "exercise_id": "CR_CYCLE_LEMOND_001",
        "video_url": f"{VIDEO_BASE_URL}/cardiac/cycling/lemond.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/cardiac/cycling/thumbs/lemond.jpg",
        "duration_seconds": 120,
    },
    # ========================================================================
    # RESISTANCE EXERCISES (28)
    # ========================================================================
    "CR_RESIST_SIT_STAND_001": {
        "exercise_id": "CR_RESIST_SIT_STAND_001",
        "video_url": f"{VIDEO_BASE_URL}/cardiac/resistance/sit_stand.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/cardiac/resistance/thumbs/sit_stand.jpg",
        "duration_seconds": 60,
    },
    "CR_RESIST_WALL_PUSHUP_001": {
        "exercise_id": "CR_RESIST_WALL_PUSHUP_001",
        "video_url": f"{VIDEO_BASE_URL}/cardiac/resistance/wall_pushup.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/cardiac/resistance/thumbs/wall_pushup.jpg",
        "duration_seconds": 60,
    },
    "CR_RESIST_MINI_SQUAT_001": {
        "exercise_id": "CR_RESIST_MINI_SQUAT_001",
        "video_url": f"{VIDEO_BASE_URL}/cardiac/resistance/mini_squat.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/cardiac/resistance/thumbs/mini_squat.jpg",
        "duration_seconds": 60,
    },
    "CR_RESIST_STEP_UP_001": {
        "exercise_id": "CR_RESIST_STEP_UP_001",
        "video_url": f"{VIDEO_BASE_URL}/cardiac/resistance/step_up.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/cardiac/resistance/thumbs/step_up.jpg",
        "duration_seconds": 60,
    },
    "CR_RESIST_CALF_RAISE_001": {
        "exercise_id": "CR_RESIST_CALF_RAISE_001",
        "video_url": f"{VIDEO_BASE_URL}/cardiac/resistance/calf_raise.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/cardiac/resistance/thumbs/calf_raise.jpg",
        "duration_seconds": 45,
    },
    "CR_RESIST_BICEP_CURL_001": {
        "exercise_id": "CR_RESIST_BICEP_CURL_001",
        "video_url": f"{VIDEO_BASE_URL}/cardiac/resistance/bicep_curl.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/cardiac/resistance/thumbs/bicep_curl.jpg",
        "duration_seconds": 60,
    },
    "CR_RESIST_TRICEP_EXT_001": {
        "exercise_id": "CR_RESIST_TRICEP_EXT_001",
        "video_url": f"{VIDEO_BASE_URL}/cardiac/resistance/tricep_ext.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/cardiac/resistance/thumbs/tricep_ext.jpg",
        "duration_seconds": 60,
    },
    "CR_RESIST_SEATED_ROW_001": {
        "exercise_id": "CR_RESIST_SEATED_ROW_001",
        "video_url": f"{VIDEO_BASE_URL}/cardiac/resistance/seated_row.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/cardiac/resistance/thumbs/seated_row.jpg",
        "duration_seconds": 60,
    },
    "CR_RESIST_SCAP_RETRACT_001": {
        "exercise_id": "CR_RESIST_SCAP_RETRACT_001",
        "video_url": f"{VIDEO_BASE_URL}/cardiac/resistance/scap_retract.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/cardiac/resistance/thumbs/scap_retract.jpg",
        "duration_seconds": 45,
    },
    "CR_RESIST_KNEE_EXT_001": {
        "exercise_id": "CR_RESIST_KNEE_EXT_001",
        "video_url": f"{VIDEO_BASE_URL}/cardiac/resistance/knee_ext.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/cardiac/resistance/thumbs/knee_ext.jpg",
        "duration_seconds": 60,
    },
    "CR_RESIST_HIP_ABD_001": {
        "exercise_id": "CR_RESIST_HIP_ABD_001",
        "video_url": f"{VIDEO_BASE_URL}/cardiac/resistance/hip_abd.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/cardiac/resistance/thumbs/hip_abd.jpg",
        "duration_seconds": 60,
    },
    "CR_RESIST_GLUTE_BRIDGE_001": {
        "exercise_id": "CR_RESIST_GLUTE_BRIDGE_001",
        "video_url": f"{VIDEO_BASE_URL}/cardiac/resistance/glute_bridge.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/cardiac/resistance/thumbs/glute_bridge.jpg",
        "duration_seconds": 60,
    },
    "CR_RESIST_HIP_HINGE_001": {
        "exercise_id": "CR_RESIST_HIP_HINGE_001",
        "video_url": f"{VIDEO_BASE_URL}/cardiac/resistance/hip_hinge.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/cardiac/resistance/thumbs/hip_hinge.jpg",
        "duration_seconds": 60,
    },
    "CR_RESIST_HAMSTRING_CURL_001": {
        "exercise_id": "CR_RESIST_HAMSTRING_CURL_001",
        "video_url": f"{VIDEO_BASE_URL}/cardiac/resistance/hamstring_curl.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/cardiac/resistance/thumbs/hamstring_curl.jpg",
        "duration_seconds": 60,
    },
    "CR_RESIST_HIP_EXT_001": {
        "exercise_id": "CR_RESIST_HIP_EXT_001",
        "video_url": f"{VIDEO_BASE_URL}/cardiac/resistance/hip_ext.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/cardiac/resistance/thumbs/hip_ext.jpg",
        "duration_seconds": 60,
    },
    "CR_RESIST_SPLIT_SQUAT_001": {
        "exercise_id": "CR_RESIST_SPLIT_SQUAT_001",
        "video_url": f"{VIDEO_BASE_URL}/cardiac/resistance/split_squat.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/cardiac/resistance/thumbs/split_squat.jpg",
        "duration_seconds": 60,
    },
    "CR_RESIST_LEG_PRESS_001": {
        "exercise_id": "CR_RESIST_LEG_PRESS_001",
        "video_url": f"{VIDEO_BASE_URL}/cardiac/resistance/leg_press.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/cardiac/resistance/thumbs/leg_press.jpg",
        "duration_seconds": 60,
    },
    "CR_RESIST_WALL_SIT_001": {
        "exercise_id": "CR_RESIST_WALL_SIT_001",
        "video_url": f"{VIDEO_BASE_URL}/cardiac/resistance/wall_sit.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/cardiac/resistance/thumbs/wall_sit.jpg",
        "duration_seconds": 60,
    },
    "CR_RESIST_CHEST_PRESS_001": {
        "exercise_id": "CR_RESIST_CHEST_PRESS_001",
        "video_url": f"{VIDEO_BASE_URL}/cardiac/resistance/chest_press.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/cardiac/resistance/thumbs/chest_press.jpg",
        "duration_seconds": 60,
    },
    "CR_RESIST_LAT_RAISE_001": {
        "exercise_id": "CR_RESIST_LAT_RAISE_001",
        "video_url": f"{VIDEO_BASE_URL}/cardiac/resistance/lat_raise.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/cardiac/resistance/thumbs/lat_raise.jpg",
        "duration_seconds": 60,
    },
    "CR_RESIST_FRONT_RAISE_001": {
        "exercise_id": "CR_RESIST_FRONT_RAISE_001",
        "video_url": f"{VIDEO_BASE_URL}/cardiac/resistance/front_raise.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/cardiac/resistance/thumbs/front_raise.jpg",
        "duration_seconds": 60,
    },
    "CR_RESIST_EXT_ROT_001": {
        "exercise_id": "CR_RESIST_EXT_ROT_001",
        "video_url": f"{VIDEO_BASE_URL}/cardiac/resistance/ext_rotation.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/cardiac/resistance/thumbs/ext_rotation.jpg",
        "duration_seconds": 60,
    },
    "CR_RESIST_ROW_MACHINE_001": {
        "exercise_id": "CR_RESIST_ROW_MACHINE_001",
        "video_url": f"{VIDEO_BASE_URL}/cardiac/resistance/row_machine.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/cardiac/resistance/thumbs/row_machine.jpg",
        "duration_seconds": 60,
    },
    "CR_RESIST_CHEST_MACHINE_001": {
        "exercise_id": "CR_RESIST_CHEST_MACHINE_001",
        "video_url": f"{VIDEO_BASE_URL}/cardiac/resistance/chest_machine.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/cardiac/resistance/thumbs/chest_machine.jpg",
        "duration_seconds": 60,
    },
    "CR_RESIST_LAT_PULL_001": {
        "exercise_id": "CR_RESIST_LAT_PULL_001",
        "video_url": f"{VIDEO_BASE_URL}/cardiac/resistance/lat_pulldown.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/cardiac/resistance/thumbs/lat_pulldown.jpg",
        "duration_seconds": 60,
    },
    "CR_RESIST_FARMER_CARRY_001": {
        "exercise_id": "CR_RESIST_FARMER_CARRY_001",
        "video_url": f"{VIDEO_BASE_URL}/cardiac/resistance/farmer_carry.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/cardiac/resistance/thumbs/farmer_carry.jpg",
        "duration_seconds": 60,
    },
    "CR_RESIST_ABD_BRACE_001": {
        "exercise_id": "CR_RESIST_ABD_BRACE_001",
        "video_url": f"{VIDEO_BASE_URL}/cardiac/resistance/abd_brace.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/cardiac/resistance/thumbs/abd_brace.jpg",
        "duration_seconds": 45,
    },
    "CR_RESIST_PELVIC_TILT_001": {
        "exercise_id": "CR_RESIST_PELVIC_TILT_001",
        "video_url": f"{VIDEO_BASE_URL}/cardiac/resistance/pelvic_tilt.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/cardiac/resistance/thumbs/pelvic_tilt.jpg",
        "duration_seconds": 45,
    },
    # ========================================================================
    # BALANCE EXERCISES (12)
    # ========================================================================
    "CR_BAL_FEET_APART_001": {
        "exercise_id": "CR_BAL_FEET_APART_001",
        "video_url": f"{VIDEO_BASE_URL}/cardiac/balance/feet_apart.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/cardiac/balance/thumbs/feet_apart.jpg",
        "duration_seconds": 45,
    },
    "CR_BAL_FEET_TOGETHER_001": {
        "exercise_id": "CR_BAL_FEET_TOGETHER_001",
        "video_url": f"{VIDEO_BASE_URL}/cardiac/balance/feet_together.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/cardiac/balance/thumbs/feet_together.jpg",
        "duration_seconds": 45,
    },
    "CR_BAL_SINGLE_LEG_001": {
        "exercise_id": "CR_BAL_SINGLE_LEG_001",
        "video_url": f"{VIDEO_BASE_URL}/cardiac/balance/single_leg.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/cardiac/balance/thumbs/single_leg.jpg",
        "duration_seconds": 60,
    },
    "CR_BAL_TANDEM_001": {
        "exercise_id": "CR_BAL_TANDEM_001",
        "video_url": f"{VIDEO_BASE_URL}/cardiac/balance/tandem_stance.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/cardiac/balance/thumbs/tandem_stance.jpg",
        "duration_seconds": 60,
    },
    "CR_BAL_HEEL_TOE_WALK_001": {
        "exercise_id": "CR_BAL_HEEL_TOE_WALK_001",
        "video_url": f"{VIDEO_BASE_URL}/cardiac/balance/heel_toe_walk.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/cardiac/balance/thumbs/heel_toe_walk.jpg",
        "duration_seconds": 60,
    },
    "CR_BAL_WEIGHT_SHIFT_001": {
        "exercise_id": "CR_BAL_WEIGHT_SHIFT_001",
        "video_url": f"{VIDEO_BASE_URL}/cardiac/balance/weight_shift.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/cardiac/balance/thumbs/weight_shift.jpg",
        "duration_seconds": 60,
    },
    "CR_BAL_STEP_OVER_001": {
        "exercise_id": "CR_BAL_STEP_OVER_001",
        "video_url": f"{VIDEO_BASE_URL}/cardiac/balance/step_over.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/cardiac/balance/thumbs/step_over.jpg",
        "duration_seconds": 60,
    },
    "CR_BAL_CLOCK_TAPS_001": {
        "exercise_id": "CR_BAL_CLOCK_TAPS_001",
        "video_url": f"{VIDEO_BASE_URL}/cardiac/balance/clock_taps.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/cardiac/balance/thumbs/clock_taps.jpg",
        "duration_seconds": 60,
    },
    "CR_BAL_SIT_STAND_HOLD_001": {
        "exercise_id": "CR_BAL_SIT_STAND_HOLD_001",
        "video_url": f"{VIDEO_BASE_URL}/cardiac/balance/sit_stand_hold.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/cardiac/balance/thumbs/sit_stand_hold.jpg",
        "duration_seconds": 60,
    },
    "CR_BAL_LATERAL_STEP_001": {
        "exercise_id": "CR_BAL_LATERAL_STEP_001",
        "video_url": f"{VIDEO_BASE_URL}/cardiac/balance/lateral_step.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/cardiac/balance/thumbs/lateral_step.jpg",
        "duration_seconds": 60,
    },
    "CR_BAL_REACH_001": {
        "exercise_id": "CR_BAL_REACH_001",
        "video_url": f"{VIDEO_BASE_URL}/cardiac/balance/functional_reach.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/cardiac/balance/thumbs/functional_reach.jpg",
        "duration_seconds": 60,
    },
    "CR_BAL_GRAPEVINE_001": {
        "exercise_id": "CR_BAL_GRAPEVINE_001",
        "video_url": f"{VIDEO_BASE_URL}/cardiac/balance/grapevine.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/cardiac/balance/thumbs/grapevine.jpg",
        "duration_seconds": 60,
    },
    # ========================================================================
    # BREATHING EXERCISES (15)
    # ========================================================================
    "CR_BREATH_DIAPHRAGM_001": {
        "exercise_id": "CR_BREATH_DIAPHRAGM_001",
        "video_url": f"{VIDEO_BASE_URL}/cardiac/breathing/diaphragmatic.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/cardiac/breathing/thumbs/diaphragmatic.jpg",
        "duration_seconds": 120,
    },
    "CR_BREATH_PURSED_LIP_001": {
        "exercise_id": "CR_BREATH_PURSED_LIP_001",
        "video_url": f"{VIDEO_BASE_URL}/cardiac/breathing/pursed_lip.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/cardiac/breathing/thumbs/pursed_lip.jpg",
        "duration_seconds": 90,
    },
    "CR_BREATH_THORACIC_EXP_001": {
        "exercise_id": "CR_BREATH_THORACIC_EXP_001",
        "video_url": f"{VIDEO_BASE_URL}/cardiac/breathing/thoracic_exp.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/cardiac/breathing/thumbs/thoracic_exp.jpg",
        "duration_seconds": 90,
    },
    "CR_BREATH_PACED_SLOW_001": {
        "exercise_id": "CR_BREATH_PACED_SLOW_001",
        "video_url": f"{VIDEO_BASE_URL}/cardiac/breathing/paced_slow.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/cardiac/breathing/thumbs/paced_slow.jpg",
        "duration_seconds": 120,
    },
    "CR_BREATH_RECOVERY_001": {
        "exercise_id": "CR_BREATH_RECOVERY_001",
        "video_url": f"{VIDEO_BASE_URL}/cardiac/breathing/recovery.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/cardiac/breathing/thumbs/recovery.jpg",
        "duration_seconds": 90,
    },
    "CR_BREATH_INCENTIVE_001": {
        "exercise_id": "CR_BREATH_INCENTIVE_001",
        "video_url": f"{VIDEO_BASE_URL}/cardiac/breathing/incentive_spirometry.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/cardiac/breathing/thumbs/incentive_spirometry.jpg",
        "duration_seconds": 90,
    },
    "CR_BREATH_IMT_001": {
        "exercise_id": "CR_BREATH_IMT_001",
        "video_url": f"{VIDEO_BASE_URL}/cardiac/breathing/imt_training.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/cardiac/breathing/thumbs/imt_training.jpg",
        "duration_seconds": 180,
    },
    "CR_BREATH_COUGH_SPLINT_001": {
        "exercise_id": "CR_BREATH_COUGH_SPLINT_001",
        "video_url": f"{VIDEO_BASE_URL}/cardiac/breathing/cough_splint.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/cardiac/breathing/thumbs/cough_splint.jpg",
        "duration_seconds": 60,
    },
    "CR_BREATH_DEEP_BREATH_001": {
        "exercise_id": "CR_BREATH_DEEP_BREATH_001",
        "video_url": f"{VIDEO_BASE_URL}/cardiac/breathing/deep_breath.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/cardiac/breathing/thumbs/deep_breath.jpg",
        "duration_seconds": 90,
    },
    "CR_BREATH_SEGMENTAL_001": {
        "exercise_id": "CR_BREATH_SEGMENTAL_001",
        "video_url": f"{VIDEO_BASE_URL}/cardiac/breathing/segmental.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/cardiac/breathing/thumbs/segmental.jpg",
        "duration_seconds": 90,
    },
    "CR_BREATH_HUFF_001": {
        "exercise_id": "CR_BREATH_HUFF_001",
        "video_url": f"{VIDEO_BASE_URL}/cardiac/breathing/huff_cough.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/cardiac/breathing/thumbs/huff_cough.jpg",
        "duration_seconds": 60,
    },
    "CR_BREATH_RELAXATION_001": {
        "exercise_id": "CR_BREATH_RELAXATION_001",
        "video_url": f"{VIDEO_BASE_URL}/cardiac/breathing/relaxation.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/cardiac/breathing/thumbs/relaxation.jpg",
        "duration_seconds": 120,
    },
    "CR_BREATH_4_7_8_001": {
        "exercise_id": "CR_BREATH_4_7_8_001",
        "video_url": f"{VIDEO_BASE_URL}/cardiac/breathing/4_7_8.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/cardiac/breathing/thumbs/4_7_8.jpg",
        "duration_seconds": 90,
    },
    "CR_BREATH_BOX_001": {
        "exercise_id": "CR_BREATH_BOX_001",
        "video_url": f"{VIDEO_BASE_URL}/cardiac/breathing/box_breathing.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/cardiac/breathing/thumbs/box_breathing.jpg",
        "duration_seconds": 90,
    },
    "CR_BREATH_SINGING_001": {
        "exercise_id": "CR_BREATH_SINGING_001",
        "video_url": f"{VIDEO_BASE_URL}/cardiac/breathing/singing_lung.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/cardiac/breathing/thumbs/singing_lung.jpg",
        "duration_seconds": 180,
    },
    # ========================================================================
    # POST-STERNOTOMY EXERCISES (18)
    # ========================================================================
    "CR_STERN_LOG_ROLL_001": {
        "exercise_id": "CR_STERN_LOG_ROLL_001",
        "video_url": f"{VIDEO_BASE_URL}/cardiac/sternotomy/log_roll.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/cardiac/sternotomy/thumbs/log_roll.jpg",
        "duration_seconds": 90,
    },
    "CR_STERN_SIT_STAND_SAFE_001": {
        "exercise_id": "CR_STERN_SIT_STAND_SAFE_001",
        "video_url": f"{VIDEO_BASE_URL}/cardiac/sternotomy/sit_stand_safe.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/cardiac/sternotomy/thumbs/sit_stand_safe.jpg",
        "duration_seconds": 60,
    },
    "CR_STERN_SHOULDER_ROM_001": {
        "exercise_id": "CR_STERN_SHOULDER_ROM_001",
        "video_url": f"{VIDEO_BASE_URL}/cardiac/sternotomy/shoulder_rom.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/cardiac/sternotomy/thumbs/shoulder_rom.jpg",
        "duration_seconds": 90,
    },
    "CR_STERN_SCAP_SETTING_001": {
        "exercise_id": "CR_STERN_SCAP_SETTING_001",
        "video_url": f"{VIDEO_BASE_URL}/cardiac/sternotomy/scap_setting.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/cardiac/sternotomy/thumbs/scap_setting.jpg",
        "duration_seconds": 60,
    },
    "CR_STERN_WALK_SHORT_001": {
        "exercise_id": "CR_STERN_WALK_SHORT_001",
        "video_url": f"{VIDEO_BASE_URL}/cardiac/sternotomy/walk_short.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/cardiac/sternotomy/thumbs/walk_short.jpg",
        "duration_seconds": 90,
    },
    "CR_STERN_ELBOW_CLOSE_001": {
        "exercise_id": "CR_STERN_ELBOW_CLOSE_001",
        "video_url": f"{VIDEO_BASE_URL}/cardiac/sternotomy/elbow_close.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/cardiac/sternotomy/thumbs/elbow_close.jpg",
        "duration_seconds": 60,
    },
    "CR_STERN_HAND_CLASP_001": {
        "exercise_id": "CR_STERN_HAND_CLASP_001",
        "video_url": f"{VIDEO_BASE_URL}/cardiac/sternotomy/hand_clasp.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/cardiac/sternotomy/thumbs/hand_clasp.jpg",
        "duration_seconds": 60,
    },
    "CR_STERN_WAND_001": {
        "exercise_id": "CR_STERN_WAND_001",
        "video_url": f"{VIDEO_BASE_URL}/cardiac/sternotomy/wand_exercise.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/cardiac/sternotomy/thumbs/wand_exercise.jpg",
        "duration_seconds": 90,
    },
    "CR_STERN_CORE_INTEGRATE_001": {
        "exercise_id": "CR_STERN_CORE_INTEGRATE_001",
        "video_url": f"{VIDEO_BASE_URL}/cardiac/sternotomy/core_integrate.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/cardiac/sternotomy/thumbs/core_integrate.jpg",
        "duration_seconds": 90,
    },
    "CR_STERN_GRAD_UE_001": {
        "exercise_id": "CR_STERN_GRAD_UE_001",
        "video_url": f"{VIDEO_BASE_URL}/cardiac/sternotomy/grad_ue.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/cardiac/sternotomy/thumbs/grad_ue.jpg",
        "duration_seconds": 120,
    },
    "CR_STERN_AVOID_PUSH_001": {
        "exercise_id": "CR_STERN_AVOID_PUSH_001",
        "video_url": f"{VIDEO_BASE_URL}/cardiac/sternotomy/avoid_push.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/cardiac/sternotomy/thumbs/avoid_push.jpg",
        "duration_seconds": 60,
    },
    "CR_STERN_PILLOW_HUG_001": {
        "exercise_id": "CR_STERN_PILLOW_HUG_001",
        "video_url": f"{VIDEO_BASE_URL}/cardiac/sternotomy/pillow_hug.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/cardiac/sternotomy/thumbs/pillow_hug.jpg",
        "duration_seconds": 60,
    },
    "CR_STERN_DOOR_AVOID_001": {
        "exercise_id": "CR_STERN_DOOR_AVOID_001",
        "video_url": f"{VIDEO_BASE_URL}/cardiac/sternotomy/door_avoid.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/cardiac/sternotomy/thumbs/door_avoid.jpg",
        "duration_seconds": 45,
    },
    "CR_STERN_LIFT_PROGRESS_001": {
        "exercise_id": "CR_STERN_LIFT_PROGRESS_001",
        "video_url": f"{VIDEO_BASE_URL}/cardiac/sternotomy/lift_progress.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/cardiac/sternotomy/thumbs/lift_progress.jpg",
        "duration_seconds": 90,
    },
    "CR_STERN_DRIVING_EDUCATION_001": {
        "exercise_id": "CR_STERN_DRIVING_EDUCATION_001",
        "video_url": f"{VIDEO_BASE_URL}/cardiac/sternotomy/driving_education.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/cardiac/sternotomy/thumbs/driving_education.jpg",
        "duration_seconds": 120,
    },
    "CR_STERN_SCAR_MOB_001": {
        "exercise_id": "CR_STERN_SCAR_MOB_001",
        "video_url": f"{VIDEO_BASE_URL}/cardiac/sternotomy/scar_mob.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/cardiac/sternotomy/thumbs/scar_mob.jpg",
        "duration_seconds": 90,
    },
    "CR_STERN_SLEEP_POSITION_001": {
        "exercise_id": "CR_STERN_SLEEP_POSITION_001",
        "video_url": f"{VIDEO_BASE_URL}/cardiac/sternotomy/sleep_position.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/cardiac/sternotomy/thumbs/sleep_position.jpg",
        "duration_seconds": 60,
    },
    "CR_STERN_RETURN_ACTIVITY_001": {
        "exercise_id": "CR_STERN_RETURN_ACTIVITY_001",
        "video_url": f"{VIDEO_BASE_URL}/cardiac/sternotomy/return_activity.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/cardiac/sternotomy/thumbs/return_activity.jpg",
        "duration_seconds": 180,
    },
    # ========================================================================
    # PAD / CLAUDICATION EXERCISES (10)
    # ========================================================================
    "CR_PAD_WALK_CLAUDICATION_001": {
        "exercise_id": "CR_PAD_WALK_CLAUDICATION_001",
        "video_url": f"{VIDEO_BASE_URL}/cardiac/pad/claudication_walk.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/cardiac/pad/thumbs/claudication_walk.jpg",
        "duration_seconds": 180,
    },
    "CR_PAD_TREADMILL_001": {
        "exercise_id": "CR_PAD_TREADMILL_001",
        "video_url": f"{VIDEO_BASE_URL}/cardiac/pad/treadmill_pad.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/cardiac/pad/thumbs/treadmill_pad.jpg",
        "duration_seconds": 120,
    },
    "CR_PAD_HOME_WALK_001": {
        "exercise_id": "CR_PAD_HOME_WALK_001",
        "video_url": f"{VIDEO_BASE_URL}/cardiac/pad/home_walk.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/cardiac/pad/thumbs/home_walk.jpg",
        "duration_seconds": 90,
    },
    "CR_PAD_HEEL_RAISE_001": {
        "exercise_id": "CR_PAD_HEEL_RAISE_001",
        "video_url": f"{VIDEO_BASE_URL}/cardiac/pad/heel_raise.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/cardiac/pad/thumbs/heel_raise.jpg",
        "duration_seconds": 60,
    },
    "CR_PAD_ARM_ERGOMETER_001": {
        "exercise_id": "CR_PAD_ARM_ERGOMETER_001",
        "video_url": f"{VIDEO_BASE_URL}/cardiac/pad/arm_ergometer.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/cardiac/pad/thumbs/arm_ergometer.jpg",
        "duration_seconds": 90,
    },
    "CR_PAD_CYCLE_001": {
        "exercise_id": "CR_PAD_CYCLE_001",
        "video_url": f"{VIDEO_BASE_URL}/cardiac/pad/cycle_pad.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/cardiac/pad/thumbs/cycle_pad.jpg",
        "duration_seconds": 90,
    },
    "CR_PAD_POLE_WALK_001": {
        "exercise_id": "CR_PAD_POLE_WALK_001",
        "video_url": f"{VIDEO_BASE_URL}/cardiac/pad/pole_walk.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/cardiac/pad/thumbs/pole_walk.jpg",
        "duration_seconds": 120,
    },
    "CR_PAD_FOOT_CARE_001": {
        "exercise_id": "CR_PAD_FOOT_CARE_001",
        "video_url": f"{VIDEO_BASE_URL}/cardiac/pad/foot_care.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/cardiac/pad/thumbs/foot_care.jpg",
        "duration_seconds": 90,
    },
    "CR_PAD_ANKLE_EXERCISE_001": {
        "exercise_id": "CR_PAD_ANKLE_EXERCISE_001",
        "video_url": f"{VIDEO_BASE_URL}/cardiac/pad/ankle_exercise.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/cardiac/pad/thumbs/ankle_exercise.jpg",
        "duration_seconds": 60,
    },
    "CR_PAD_RESISTANCE_001": {
        "exercise_id": "CR_PAD_RESISTANCE_001",
        "video_url": f"{VIDEO_BASE_URL}/cardiac/pad/resistance_pad.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/cardiac/pad/thumbs/resistance_pad.jpg",
        "duration_seconds": 90,
    },
    # ========================================================================
    # FLEXIBILITY EXERCISES (15)
    # ========================================================================
    "CR_FLEX_CALF_WALL_001": {
        "exercise_id": "CR_FLEX_CALF_WALL_001",
        "video_url": f"{VIDEO_BASE_URL}/cardiac/flexibility/calf_wall.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/cardiac/flexibility/thumbs/calf_wall.jpg",
        "duration_seconds": 60,
    },
    "CR_FLEX_HAMSTRING_001": {
        "exercise_id": "CR_FLEX_HAMSTRING_001",
        "video_url": f"{VIDEO_BASE_URL}/cardiac/flexibility/hamstring_seated.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/cardiac/flexibility/thumbs/hamstring_seated.jpg",
        "duration_seconds": 60,
    },
    "CR_FLEX_HIP_FLEXOR_001": {
        "exercise_id": "CR_FLEX_HIP_FLEXOR_001",
        "video_url": f"{VIDEO_BASE_URL}/cardiac/flexibility/hip_flexor.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/cardiac/flexibility/thumbs/hip_flexor.jpg",
        "duration_seconds": 60,
    },
    "CR_FLEX_QUAD_001": {
        "exercise_id": "CR_FLEX_QUAD_001",
        "video_url": f"{VIDEO_BASE_URL}/cardiac/flexibility/quad_standing.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/cardiac/flexibility/thumbs/quad_standing.jpg",
        "duration_seconds": 60,
    },
    "CR_FLEX_CHEST_DOOR_001": {
        "exercise_id": "CR_FLEX_CHEST_DOOR_001",
        "video_url": f"{VIDEO_BASE_URL}/cardiac/flexibility/chest_door.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/cardiac/flexibility/thumbs/chest_door.jpg",
        "duration_seconds": 60,
    },
    "CR_FLEX_THORACIC_ROT_001": {
        "exercise_id": "CR_FLEX_THORACIC_ROT_001",
        "video_url": f"{VIDEO_BASE_URL}/cardiac/flexibility/thoracic_rot.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/cardiac/flexibility/thumbs/thoracic_rot.jpg",
        "duration_seconds": 60,
    },
    "CR_FLEX_SHOULDER_FLEX_001": {
        "exercise_id": "CR_FLEX_SHOULDER_FLEX_001",
        "video_url": f"{VIDEO_BASE_URL}/cardiac/flexibility/shoulder_flex.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/cardiac/flexibility/thumbs/shoulder_flex.jpg",
        "duration_seconds": 60,
    },
    "CR_FLEX_NECK_001": {
        "exercise_id": "CR_FLEX_NECK_001",
        "video_url": f"{VIDEO_BASE_URL}/cardiac/flexibility/neck_rom.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/cardiac/flexibility/thumbs/neck_rom.jpg",
        "duration_seconds": 60,
    },
    "CR_FLEX_SIDE_BEND_001": {
        "exercise_id": "CR_FLEX_SIDE_BEND_001",
        "video_url": f"{VIDEO_BASE_URL}/cardiac/flexibility/side_bend.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/cardiac/flexibility/thumbs/side_bend.jpg",
        "duration_seconds": 60,
    },
    "CR_FLEX_COOLDOWN_WALK_001": {
        "exercise_id": "CR_FLEX_COOLDOWN_WALK_001",
        "video_url": f"{VIDEO_BASE_URL}/cardiac/flexibility/cooldown_walk.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/cardiac/flexibility/thumbs/cooldown_walk.jpg",
        "duration_seconds": 120,
    },
    "CR_FLEX_PIRIFORMIS_001": {
        "exercise_id": "CR_FLEX_PIRIFORMIS_001",
        "video_url": f"{VIDEO_BASE_URL}/cardiac/flexibility/piriformis.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/cardiac/flexibility/thumbs/piriformis.jpg",
        "duration_seconds": 60,
    },
    "CR_FLEX_TRICEPS_001": {
        "exercise_id": "CR_FLEX_TRICEPS_001",
        "video_url": f"{VIDEO_BASE_URL}/cardiac/flexibility/triceps.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/cardiac/flexibility/thumbs/triceps.jpg",
        "duration_seconds": 45,
    },
    "CR_FLEX_WRIST_FOREARM_001": {
        "exercise_id": "CR_FLEX_WRIST_FOREARM_001",
        "video_url": f"{VIDEO_BASE_URL}/cardiac/flexibility/wrist_forearm.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/cardiac/flexibility/thumbs/wrist_forearm.jpg",
        "duration_seconds": 45,
    },
    "CR_FLEX_UPPER_TRAP_001": {
        "exercise_id": "CR_FLEX_UPPER_TRAP_001",
        "video_url": f"{VIDEO_BASE_URL}/cardiac/flexibility/upper_trap.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/cardiac/flexibility/thumbs/upper_trap.jpg",
        "duration_seconds": 45,
    },
    "CR_FLEX_FULL_BODY_001": {
        "exercise_id": "CR_FLEX_FULL_BODY_001",
        "video_url": f"{VIDEO_BASE_URL}/cardiac/flexibility/full_body.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/cardiac/flexibility/thumbs/full_body.jpg",
        "duration_seconds": 300,
    },
    # === VIDEOS FOR NEW CARDIAC CONDITIONS (Added January 31, 2026) ===
    # POST-ICD VIDEOS
    "CR_ICD_GENTLE_WALK_001": {
        "exercise_id": "CR_ICD_GENTLE_WALK_001",
        "video_url": f"{VIDEO_BASE_URL}/cardiac/icd/gentle_walk.mp4",
        "duration_seconds": 180,
        "source": "UzCure Cardiac",
        "thumbnail_url": f"{VIDEO_BASE_URL}/cardiac/icd/gentle_walk_thumb.jpg",
    },
    "CR_ICD_SEATED_ARM_001": {
        "exercise_id": "CR_ICD_SEATED_ARM_001",
        "video_url": f"{VIDEO_BASE_URL}/cardiac/icd/seated_arm.mp4",
        "duration_seconds": 120,
        "source": "UzCure Cardiac",
        "thumbnail_url": f"{VIDEO_BASE_URL}/cardiac/icd/seated_arm_thumb.jpg",
    },
    "CR_ICD_BREATHING_001": {
        "exercise_id": "CR_ICD_BREATHING_001",
        "video_url": f"{VIDEO_BASE_URL}/cardiac/icd/breathing.mp4",
        "duration_seconds": 150,
        "source": "UzCure Cardiac",
        "thumbnail_url": f"{VIDEO_BASE_URL}/cardiac/icd/breathing_thumb.jpg",
    },
    "CR_ICD_LEG_PRESS_001": {
        "exercise_id": "CR_ICD_LEG_PRESS_001",
        "video_url": f"{VIDEO_BASE_URL}/cardiac/icd/leg_press.mp4",
        "duration_seconds": 120,
        "source": "UzCure Cardiac",
        "thumbnail_url": f"{VIDEO_BASE_URL}/cardiac/icd/leg_press_thumb.jpg",
    },
    "CR_ICD_STRETCH_001": {
        "exercise_id": "CR_ICD_STRETCH_001",
        "video_url": f"{VIDEO_BASE_URL}/cardiac/icd/stretch.mp4",
        "duration_seconds": 180,
        "source": "UzCure Cardiac",
        "thumbnail_url": f"{VIDEO_BASE_URL}/cardiac/icd/stretch_thumb.jpg",
    },
    # POST-PACEMAKER VIDEOS
    "CR_PACER_WALK_001": {
        "exercise_id": "CR_PACER_WALK_001",
        "video_url": f"{VIDEO_BASE_URL}/cardiac/pacemaker/walk.mp4",
        "duration_seconds": 180,
        "source": "UzCure Cardiac",
        "thumbnail_url": f"{VIDEO_BASE_URL}/cardiac/pacemaker/walk_thumb.jpg",
    },
    "CR_PACER_ARM_ROM_001": {
        "exercise_id": "CR_PACER_ARM_ROM_001",
        "video_url": f"{VIDEO_BASE_URL}/cardiac/pacemaker/arm_rom.mp4",
        "duration_seconds": 120,
        "source": "UzCure Cardiac",
        "thumbnail_url": f"{VIDEO_BASE_URL}/cardiac/pacemaker/arm_rom_thumb.jpg",
    },
    "CR_PACER_SEATED_CYCLE_001": {
        "exercise_id": "CR_PACER_SEATED_CYCLE_001",
        "video_url": f"{VIDEO_BASE_URL}/cardiac/pacemaker/seated_cycle.mp4",
        "duration_seconds": 180,
        "source": "UzCure Cardiac",
        "thumbnail_url": f"{VIDEO_BASE_URL}/cardiac/pacemaker/seated_cycle_thumb.jpg",
    },
    "CR_PACER_RESISTANCE_001": {
        "exercise_id": "CR_PACER_RESISTANCE_001",
        "video_url": f"{VIDEO_BASE_URL}/cardiac/pacemaker/resistance.mp4",
        "duration_seconds": 150,
        "source": "UzCure Cardiac",
        "thumbnail_url": f"{VIDEO_BASE_URL}/cardiac/pacemaker/resistance_thumb.jpg",
    },
    "CR_PACER_BREATHING_001": {
        "exercise_id": "CR_PACER_BREATHING_001",
        "video_url": f"{VIDEO_BASE_URL}/cardiac/pacemaker/breathing.mp4",
        "duration_seconds": 120,
        "source": "UzCure Cardiac",
        "thumbnail_url": f"{VIDEO_BASE_URL}/cardiac/pacemaker/breathing_thumb.jpg",
    },
    # PULMONARY HYPERTENSION VIDEOS
    "CR_PH_GENTLE_WALK_001": {
        "exercise_id": "CR_PH_GENTLE_WALK_001",
        "video_url": f"{VIDEO_BASE_URL}/cardiac/ph/gentle_walk.mp4",
        "duration_seconds": 180,
        "source": "UzCure Cardiac",
        "thumbnail_url": f"{VIDEO_BASE_URL}/cardiac/ph/gentle_walk_thumb.jpg",
    },
    "CR_PH_BREATHING_001": {
        "exercise_id": "CR_PH_BREATHING_001",
        "video_url": f"{VIDEO_BASE_URL}/cardiac/ph/breathing.mp4",
        "duration_seconds": 150,
        "source": "UzCure Cardiac",
        "thumbnail_url": f"{VIDEO_BASE_URL}/cardiac/ph/breathing_thumb.jpg",
    },
    "CR_PH_SEATED_EXERCISE_001": {
        "exercise_id": "CR_PH_SEATED_EXERCISE_001",
        "video_url": f"{VIDEO_BASE_URL}/cardiac/ph/seated_exercise.mp4",
        "duration_seconds": 120,
        "source": "UzCure Cardiac",
        "thumbnail_url": f"{VIDEO_BASE_URL}/cardiac/ph/seated_exercise_thumb.jpg",
    },
    "CR_PH_ARM_ERGOMETER_001": {
        "exercise_id": "CR_PH_ARM_ERGOMETER_001",
        "video_url": f"{VIDEO_BASE_URL}/cardiac/ph/arm_ergometer.mp4",
        "duration_seconds": 150,
        "source": "UzCure Cardiac",
        "thumbnail_url": f"{VIDEO_BASE_URL}/cardiac/ph/arm_ergometer_thumb.jpg",
    },
    "CR_PH_FLEXIBILITY_001": {
        "exercise_id": "CR_PH_FLEXIBILITY_001",
        "video_url": f"{VIDEO_BASE_URL}/cardiac/ph/flexibility.mp4",
        "duration_seconds": 180,
        "source": "UzCure Cardiac",
        "thumbnail_url": f"{VIDEO_BASE_URL}/cardiac/ph/flexibility_thumb.jpg",
    },
    # HYPERTROPHIC CARDIOMYOPATHY VIDEOS
    "CR_HCM_WALK_001": {
        "exercise_id": "CR_HCM_WALK_001",
        "video_url": f"{VIDEO_BASE_URL}/cardiac/hcm/walk.mp4",
        "duration_seconds": 180,
        "source": "UzCure Cardiac",
        "thumbnail_url": f"{VIDEO_BASE_URL}/cardiac/hcm/walk_thumb.jpg",
    },
    "CR_HCM_CYCLING_001": {
        "exercise_id": "CR_HCM_CYCLING_001",
        "video_url": f"{VIDEO_BASE_URL}/cardiac/hcm/cycling.mp4",
        "duration_seconds": 180,
        "source": "UzCure Cardiac",
        "thumbnail_url": f"{VIDEO_BASE_URL}/cardiac/hcm/cycling_thumb.jpg",
    },
    "CR_HCM_RESISTANCE_001": {
        "exercise_id": "CR_HCM_RESISTANCE_001",
        "video_url": f"{VIDEO_BASE_URL}/cardiac/hcm/resistance.mp4",
        "duration_seconds": 150,
        "source": "UzCure Cardiac",
        "thumbnail_url": f"{VIDEO_BASE_URL}/cardiac/hcm/resistance_thumb.jpg",
    },
    "CR_HCM_FLEXIBILITY_001": {
        "exercise_id": "CR_HCM_FLEXIBILITY_001",
        "video_url": f"{VIDEO_BASE_URL}/cardiac/hcm/flexibility.mp4",
        "duration_seconds": 180,
        "source": "UzCure Cardiac",
        "thumbnail_url": f"{VIDEO_BASE_URL}/cardiac/hcm/flexibility_thumb.jpg",
    },
    "CR_HCM_BREATHING_001": {
        "exercise_id": "CR_HCM_BREATHING_001",
        "video_url": f"{VIDEO_BASE_URL}/cardiac/hcm/breathing.mp4",
        "duration_seconds": 120,
        "source": "UzCure Cardiac",
        "thumbnail_url": f"{VIDEO_BASE_URL}/cardiac/hcm/breathing_thumb.jpg",
    },
    # CONGENITAL HEART DISEASE VIDEOS
    "CR_CHD_WALK_001": {
        "exercise_id": "CR_CHD_WALK_001",
        "video_url": f"{VIDEO_BASE_URL}/cardiac/chd/walk.mp4",
        "duration_seconds": 180,
        "source": "UzCure Cardiac",
        "thumbnail_url": f"{VIDEO_BASE_URL}/cardiac/chd/walk_thumb.jpg",
    },
    "CR_CHD_CYCLING_001": {
        "exercise_id": "CR_CHD_CYCLING_001",
        "video_url": f"{VIDEO_BASE_URL}/cardiac/chd/cycling.mp4",
        "duration_seconds": 180,
        "source": "UzCure Cardiac",
        "thumbnail_url": f"{VIDEO_BASE_URL}/cardiac/chd/cycling_thumb.jpg",
    },
    "CR_CHD_RESISTANCE_001": {
        "exercise_id": "CR_CHD_RESISTANCE_001",
        "video_url": f"{VIDEO_BASE_URL}/cardiac/chd/resistance.mp4",
        "duration_seconds": 150,
        "source": "UzCure Cardiac",
        "thumbnail_url": f"{VIDEO_BASE_URL}/cardiac/chd/resistance_thumb.jpg",
    },
    "CR_CHD_FLEXIBILITY_001": {
        "exercise_id": "CR_CHD_FLEXIBILITY_001",
        "video_url": f"{VIDEO_BASE_URL}/cardiac/chd/flexibility.mp4",
        "duration_seconds": 180,
        "source": "UzCure Cardiac",
        "thumbnail_url": f"{VIDEO_BASE_URL}/cardiac/chd/flexibility_thumb.jpg",
    },
    "CR_CHD_BREATHING_001": {
        "exercise_id": "CR_CHD_BREATHING_001",
        "video_url": f"{VIDEO_BASE_URL}/cardiac/chd/breathing.mp4",
        "duration_seconds": 120,
        "source": "UzCure Cardiac",
        "thumbnail_url": f"{VIDEO_BASE_URL}/cardiac/chd/breathing_thumb.jpg",
    },
}
# ============================================================================
# HELPER FUNCTIONS
# ============================================================================


def get_cardiac_video_by_exercise_id(exercise_id: str) -> Optional[Dict[str, Any]]:
    """Get video info for a specific exercise."""
    return CARDIAC_VIDEO_REGISTRY.get(exercise_id)


def get_cardiac_video_stats() -> Dict[str, int]:
    """Get statistics about the cardiac video registry."""
    return {
        "total_videos": len(CARDIAC_VIDEO_REGISTRY),
        # === Placeholder videos (auto-generated) ===
        "CR_EXT_AEROBIC_INTERVAL_001": {
            "exercise_id": "CR_EXT_AEROBIC_INTERVAL_001",
            "video_url": f"{VIDEO_BASE_URL}/cardiac/ext/aerobic_interval_001.mp4",
            "thumbnail_url": f"{VIDEO_BASE_URL}/cardiac/ext/thumbs/aerobic_interval_001.jpg",
            "duration_seconds": 90,
        },
        "CR_EXT_CORE_SEATED_001": {
            "exercise_id": "CR_EXT_CORE_SEATED_001",
            "video_url": f"{VIDEO_BASE_URL}/cardiac/ext/core_seated_001.mp4",
            "thumbnail_url": f"{VIDEO_BASE_URL}/cardiac/ext/thumbs/core_seated_001.jpg",
            "duration_seconds": 90,
        },
        "CR_EXT_DAILY_WALK_001": {
            "exercise_id": "CR_EXT_DAILY_WALK_001",
            "video_url": f"{VIDEO_BASE_URL}/cardiac/ext/daily_walk_001.mp4",
            "thumbnail_url": f"{VIDEO_BASE_URL}/cardiac/ext/thumbs/daily_walk_001.jpg",
            "duration_seconds": 90,
        },
        "CR_EXT_MOD_PUSHUP_001": {
            "exercise_id": "CR_EXT_MOD_PUSHUP_001",
            "video_url": f"{VIDEO_BASE_URL}/cardiac/ext/mod_pushup_001.mp4",
            "thumbnail_url": f"{VIDEO_BASE_URL}/cardiac/ext/thumbs/mod_pushup_001.jpg",
            "duration_seconds": 90,
        },
        "CR_EXT_PYRAMID_001": {
            "exercise_id": "CR_EXT_PYRAMID_001",
            "video_url": f"{VIDEO_BASE_URL}/cardiac/ext/pyramid_001.mp4",
            "thumbnail_url": f"{VIDEO_BASE_URL}/cardiac/ext/thumbs/pyramid_001.jpg",
            "duration_seconds": 90,
        },
        "CR_EXT_SHOULDER_PRESS_001": {
            "exercise_id": "CR_EXT_SHOULDER_PRESS_001",
            "video_url": f"{VIDEO_BASE_URL}/cardiac/ext/shoulder_press_001.mp4",
            "thumbnail_url": f"{VIDEO_BASE_URL}/cardiac/ext/thumbs/shoulder_press_001.jpg",
            "duration_seconds": 90,
        },
        "CR_EXT_STEP_AEROBICS_001": {
            "exercise_id": "CR_EXT_STEP_AEROBICS_001",
            "video_url": f"{VIDEO_BASE_URL}/cardiac/ext/step_aerobics_001.mp4",
            "thumbnail_url": f"{VIDEO_BASE_URL}/cardiac/ext/thumbs/step_aerobics_001.jpg",
            "duration_seconds": 90,
        },
        "CR_EXT_SWIM_001": {
            "exercise_id": "CR_EXT_SWIM_001",
            "video_url": f"{VIDEO_BASE_URL}/cardiac/ext/swim_001.mp4",
            "thumbnail_url": f"{VIDEO_BASE_URL}/cardiac/ext/thumbs/swim_001.jpg",
            "duration_seconds": 90,
        },
        "CR_EXT_TEMPO_001": {
            "exercise_id": "CR_EXT_TEMPO_001",
            "video_url": f"{VIDEO_BASE_URL}/cardiac/ext/tempo_001.mp4",
            "thumbnail_url": f"{VIDEO_BASE_URL}/cardiac/ext/thumbs/tempo_001.jpg",
            "duration_seconds": 90,
        },
        "CR_EXT_VAR_PACE_001": {
            "exercise_id": "CR_EXT_VAR_PACE_001",
            "video_url": f"{VIDEO_BASE_URL}/cardiac/ext/var_pace_001.mp4",
            "thumbnail_url": f"{VIDEO_BASE_URL}/cardiac/ext/thumbs/var_pace_001.jpg",
            "duration_seconds": 90,
        },
    }
