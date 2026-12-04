"""
Neuro Video Registry v2.0
============================
Video mappings for 177 exercises (159 original + 18 stroke M-11 fix)
Total coverage: 269 exercises (92 original + 159 extended + 18 stroke fix)

URL Pattern: {VIDEO_BASE_URL}/{category}/{exercise_name}.mp4

Created: January 2026
Version: 2.0.0
"""

from typing import Dict, Any

# Base URL - change this to your video hosting
# Sprint4: Use centralized config instead of hardcoded URL
from app.core.config import settings

VIDEO_BASE_URL = settings.VIDEO_BASE_URL  # https://videos.myrehab.uz (or env override)

# ============================================================================
# EXTENDED VIDEO REGISTRY - 159 New Exercises
# ============================================================================

NEURO_VIDEO_REGISTRY: Dict[str, Dict[str, Any]] = {
    # ========================================================================
    # PARKINSON'S DISEASE (12 exercises)
    # ========================================================================
    "PD_LSVT_BIG_001": {
        "exercise_id": "PD_LSVT_BIG_001",
        "video_url": f"{VIDEO_BASE_URL}/parkinson/lsvt_big.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/parkinson/thumbs/lsvt_big.jpg",
        "duration_seconds": 180,
        "language_versions": ["en", "ru", "uz"],
    },
    "PD_PWR_MOVES_001": {
        "exercise_id": "PD_PWR_MOVES_001",
        "video_url": f"{VIDEO_BASE_URL}/parkinson/pwr_moves.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/parkinson/thumbs/pwr_moves.jpg",
        "duration_seconds": 150,
    },
    "PD_BOXING_001": {
        "exercise_id": "PD_BOXING_001",
        "video_url": f"{VIDEO_BASE_URL}/parkinson/rock_steady_boxing.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/parkinson/thumbs/boxing.jpg",
        "duration_seconds": 180,
    },
    "PD_TANGO_001": {
        "exercise_id": "PD_TANGO_001",
        "video_url": f"{VIDEO_BASE_URL}/parkinson/argentine_tango.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/parkinson/thumbs/tango.jpg",
        "duration_seconds": 240,
    },
    "PD_TAICHI_001": {
        "exercise_id": "PD_TAICHI_001",
        "video_url": f"{VIDEO_BASE_URL}/parkinson/tai_chi.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/parkinson/thumbs/tai_chi.jpg",
        "duration_seconds": 300,
    },
    "PD_FORCED_CYCLING_001": {
        "exercise_id": "PD_FORCED_CYCLING_001",
        "video_url": f"{VIDEO_BASE_URL}/parkinson/forced_cycling.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/parkinson/thumbs/forced_cycling.jpg",
        "duration_seconds": 120,
    },
    "PD_CUE_AUDITORY_001": {
        "exercise_id": "PD_CUE_AUDITORY_001",
        "video_url": f"{VIDEO_BASE_URL}/parkinson/auditory_cueing.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/parkinson/thumbs/auditory_cue.jpg",
        "duration_seconds": 90,
    },
    "PD_CUE_VISUAL_001": {
        "exercise_id": "PD_CUE_VISUAL_001",
        "video_url": f"{VIDEO_BASE_URL}/parkinson/visual_cueing.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/parkinson/thumbs/visual_cue.jpg",
        "duration_seconds": 90,
    },
    "PD_FREEZE_STRATEGY_001": {
        "exercise_id": "PD_FREEZE_STRATEGY_001",
        "video_url": f"{VIDEO_BASE_URL}/parkinson/freezing_strategies.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/parkinson/thumbs/freezing.jpg",
        "duration_seconds": 120,
    },
    "PD_AGILITY_001": {
        "exercise_id": "PD_AGILITY_001",
        "video_url": f"{VIDEO_BASE_URL}/parkinson/agility_training.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/parkinson/thumbs/agility.jpg",
        "duration_seconds": 150,
    },
    "PD_AMPLITUDE_TRAIN_001": {
        "exercise_id": "PD_AMPLITUDE_TRAIN_001",
        "video_url": f"{VIDEO_BASE_URL}/parkinson/amplitude_training.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/parkinson/thumbs/amplitude.jpg",
        "duration_seconds": 120,
    },
    "PD_DUAL_TASK_001": {
        "exercise_id": "PD_DUAL_TASK_001",
        "video_url": f"{VIDEO_BASE_URL}/parkinson/dual_task.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/parkinson/thumbs/dual_task.jpg",
        "duration_seconds": 150,
    },
    # ========================================================================
    # MULTIPLE SCLEROSIS (8 exercises)
    # ========================================================================
    "MS_AEROBIC_CYCLING_001": {
        "exercise_id": "MS_AEROBIC_CYCLING_001",
        "video_url": f"{VIDEO_BASE_URL}/ms/aerobic_cycling.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/ms/thumbs/cycling.jpg",
        "duration_seconds": 120,
    },
    "MS_AQUATIC_001": {
        "exercise_id": "MS_AQUATIC_001",
        "video_url": f"{VIDEO_BASE_URL}/ms/aquatic_therapy.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/ms/thumbs/aquatic.jpg",
        "duration_seconds": 180,
    },
    "MS_RESISTANCE_001": {
        "exercise_id": "MS_RESISTANCE_001",
        "video_url": f"{VIDEO_BASE_URL}/ms/resistance_training.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/ms/thumbs/resistance.jpg",
        "duration_seconds": 150,
    },
    "MS_YOGA_001": {
        "exercise_id": "MS_YOGA_001",
        "video_url": f"{VIDEO_BASE_URL}/ms/yoga_no_hot.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/ms/thumbs/yoga.jpg",
        "duration_seconds": 240,
    },
    "MS_STANDING_FRAME_001": {
        "exercise_id": "MS_STANDING_FRAME_001",
        "video_url": f"{VIDEO_BASE_URL}/ms/standing_frame.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/ms/thumbs/standing_frame.jpg",
        "duration_seconds": 90,
    },
    "MS_FES_WALK_001": {
        "exercise_id": "MS_FES_WALK_001",
        "video_url": f"{VIDEO_BASE_URL}/ms/fes_walking.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/ms/thumbs/fes_walk.jpg",
        "duration_seconds": 120,
    },
    "MS_CORE_STABILITY_001": {
        "exercise_id": "MS_CORE_STABILITY_001",
        "video_url": f"{VIDEO_BASE_URL}/ms/core_stability.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/ms/thumbs/core.jpg",
        "duration_seconds": 150,
    },
    "MS_BALANCE_PROG_001": {
        "exercise_id": "MS_BALANCE_PROG_001",
        "video_url": f"{VIDEO_BASE_URL}/ms/balance_progressive.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/ms/thumbs/balance.jpg",
        "duration_seconds": 120,
    },
    # ========================================================================
    # VESTIBULAR (13 exercises)
    # ========================================================================
    "VEST_VOR_X1_HOR_001": {
        "exercise_id": "VEST_VOR_X1_HOR_001",
        "video_url": f"{VIDEO_BASE_URL}/vestibular/vor_x1_horizontal.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/vestibular/thumbs/vor_x1_hor.jpg",
        "duration_seconds": 60,
    },
    "VEST_VOR_X1_VER_001": {
        "exercise_id": "VEST_VOR_X1_VER_001",
        "video_url": f"{VIDEO_BASE_URL}/vestibular/vor_x1_vertical.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/vestibular/thumbs/vor_x1_ver.jpg",
        "duration_seconds": 60,
    },
    "VEST_EPLEY_001": {
        "exercise_id": "VEST_EPLEY_001",
        "video_url": f"{VIDEO_BASE_URL}/vestibular/epley_maneuver.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/vestibular/thumbs/epley.jpg",
        "duration_seconds": 180,
    },
    "VEST_BRANDT_DAROFF_001": {
        "exercise_id": "VEST_BRANDT_DAROFF_001",
        "video_url": f"{VIDEO_BASE_URL}/vestibular/brandt_daroff.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/vestibular/thumbs/brandt_daroff.jpg",
        "duration_seconds": 120,
    },
    "VEST_BAL_FOAM_001": {
        "exercise_id": "VEST_BAL_FOAM_001",
        "video_url": f"{VIDEO_BASE_URL}/vestibular/balance_foam.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/vestibular/thumbs/foam_balance.jpg",
        "duration_seconds": 90,
    },
    "VEST_SEMONT_001": {
        "exercise_id": "VEST_SEMONT_001",
        "video_url": f"{VIDEO_BASE_URL}/vestibular/semont_maneuver.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/vestibular/thumbs/semont.jpg",
        "duration_seconds": 150,
    },
    "VEST_BBQ_ROLL_001": {
        "exercise_id": "VEST_BBQ_ROLL_001",
        "video_url": f"{VIDEO_BASE_URL}/vestibular/bbq_roll.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/vestibular/thumbs/bbq_roll.jpg",
        "duration_seconds": 180,
    },
    "VEST_GUFONI_001": {
        "exercise_id": "VEST_GUFONI_001",
        "video_url": f"{VIDEO_BASE_URL}/vestibular/gufoni_maneuver.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/vestibular/thumbs/gufoni.jpg",
        "duration_seconds": 120,
    },
    "VEST_VOR_CANCEL_001": {
        "exercise_id": "VEST_VOR_CANCEL_001",
        "video_url": f"{VIDEO_BASE_URL}/vestibular/vor_cancellation.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/vestibular/thumbs/vor_cancel.jpg",
        "duration_seconds": 90,
    },
    "VEST_HABITUATION_001": {
        "exercise_id": "VEST_HABITUATION_001",
        "video_url": f"{VIDEO_BASE_URL}/vestibular/habituation.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/vestibular/thumbs/habituation.jpg",
        "duration_seconds": 120,
    },
    "VEST_SUBSTITUTION_001": {
        "exercise_id": "VEST_SUBSTITUTION_001",
        "video_url": f"{VIDEO_BASE_URL}/vestibular/sensory_substitution.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/vestibular/thumbs/substitution.jpg",
        "duration_seconds": 150,
    },
    "VEST_DYNAMIC_VISUAL_001": {
        "exercise_id": "VEST_DYNAMIC_VISUAL_001",
        "video_url": f"{VIDEO_BASE_URL}/vestibular/dynamic_visual_acuity.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/vestibular/thumbs/dva.jpg",
        "duration_seconds": 90,
    },
    "VEST_ROMBERG_PROG_001": {
        "exercise_id": "VEST_ROMBERG_PROG_001",
        "video_url": f"{VIDEO_BASE_URL}/vestibular/romberg_progression.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/vestibular/thumbs/romberg.jpg",
        "duration_seconds": 120,
    },
    # ========================================================================
    # TBI / CONCUSSION (12 exercises)
    # ========================================================================
    "TBI_BCTT_001": {
        "exercise_id": "TBI_BCTT_001",
        "video_url": f"{VIDEO_BASE_URL}/tbi/buffalo_treadmill_test.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/tbi/thumbs/bctt.jpg",
        "duration_seconds": 180,
    },
    "TBI_AEROBIC_SUBSYM_001": {
        "exercise_id": "TBI_AEROBIC_SUBSYM_001",
        "video_url": f"{VIDEO_BASE_URL}/tbi/subsymptom_aerobic.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/tbi/thumbs/subsym_aerobic.jpg",
        "duration_seconds": 120,
    },
    "TBI_CERVICAL_DNF_001": {
        "exercise_id": "TBI_CERVICAL_DNF_001",
        "video_url": f"{VIDEO_BASE_URL}/tbi/deep_neck_flexor.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/tbi/thumbs/dnf.jpg",
        "duration_seconds": 90,
    },
    "TBI_CERVICAL_PROPRIO_001": {
        "exercise_id": "TBI_CERVICAL_PROPRIO_001",
        "video_url": f"{VIDEO_BASE_URL}/tbi/cervical_proprioception.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/tbi/thumbs/cervical_proprio.jpg",
        "duration_seconds": 90,
    },
    "TBI_OCULOMOTOR_SMOOTH_001": {
        "exercise_id": "TBI_OCULOMOTOR_SMOOTH_001",
        "video_url": f"{VIDEO_BASE_URL}/tbi/smooth_pursuit.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/tbi/thumbs/smooth_pursuit.jpg",
        "duration_seconds": 60,
    },
    "TBI_OCULOMOTOR_SACCADE_001": {
        "exercise_id": "TBI_OCULOMOTOR_SACCADE_001",
        "video_url": f"{VIDEO_BASE_URL}/tbi/saccadic_training.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/tbi/thumbs/saccades.jpg",
        "duration_seconds": 60,
    },
    "TBI_CONVERGENCE_001": {
        "exercise_id": "TBI_CONVERGENCE_001",
        "video_url": f"{VIDEO_BASE_URL}/tbi/convergence_exercises.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/tbi/thumbs/convergence.jpg",
        "duration_seconds": 90,
    },
    "TBI_DUAL_TASK_WALK_001": {
        "exercise_id": "TBI_DUAL_TASK_WALK_001",
        "video_url": f"{VIDEO_BASE_URL}/tbi/dual_task_walking.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/tbi/thumbs/dual_task_walk.jpg",
        "duration_seconds": 120,
    },
    "TBI_BALANCE_REACTIVE_001": {
        "exercise_id": "TBI_BALANCE_REACTIVE_001",
        "video_url": f"{VIDEO_BASE_URL}/tbi/reactive_balance.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/tbi/thumbs/reactive_bal.jpg",
        "duration_seconds": 150,
    },
    "TBI_EXERTION_TOLERANCE_001": {
        "exercise_id": "TBI_EXERTION_TOLERANCE_001",
        "video_url": f"{VIDEO_BASE_URL}/tbi/exertion_tolerance.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/tbi/thumbs/exertion.jpg",
        "duration_seconds": 180,
    },
    "TBI_ATTENTION_001": {
        "exercise_id": "TBI_ATTENTION_001",
        "video_url": f"{VIDEO_BASE_URL}/tbi/attention_process_training.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/tbi/thumbs/attention.jpg",
        "duration_seconds": 180,
    },
    "TBI_MEMORY_001": {
        "exercise_id": "TBI_MEMORY_001",
        "video_url": f"{VIDEO_BASE_URL}/tbi/memory_compensation.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/tbi/thumbs/memory.jpg",
        "duration_seconds": 180,
    },
    # ========================================================================
    # SPINAL CORD INJURY (8 exercises)
    # ========================================================================
    "SCI_UE_PRT_001": {
        "exercise_id": "SCI_UE_PRT_001",
        "video_url": f"{VIDEO_BASE_URL}/sci/upper_extremity_prt.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/sci/thumbs/ue_prt.jpg",
        "duration_seconds": 150,
    },
    "SCI_ARM_ERGO_001": {
        "exercise_id": "SCI_ARM_ERGO_001",
        "video_url": f"{VIDEO_BASE_URL}/sci/arm_ergometry.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/sci/thumbs/arm_ergo.jpg",
        "duration_seconds": 120,
    },
    "SCI_FES_CYCLING_001": {
        "exercise_id": "SCI_FES_CYCLING_001",
        "video_url": f"{VIDEO_BASE_URL}/sci/fes_cycling.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/sci/thumbs/fes_cycling.jpg",
        "duration_seconds": 180,
    },
    "SCI_RESP_IMT_001": {
        "exercise_id": "SCI_RESP_IMT_001",
        "video_url": f"{VIDEO_BASE_URL}/sci/inspiratory_muscle_training.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/sci/thumbs/imt.jpg",
        "duration_seconds": 90,
    },
    "SCI_WHEELCHAIR_SKILLS_001": {
        "exercise_id": "SCI_WHEELCHAIR_SKILLS_001",
        "video_url": f"{VIDEO_BASE_URL}/sci/wheelchair_skills.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/sci/thumbs/wheelchair.jpg",
        "duration_seconds": 240,
    },
    "SCI_CORE_SEATED_001": {
        "exercise_id": "SCI_CORE_SEATED_001",
        "video_url": f"{VIDEO_BASE_URL}/sci/seated_core_stability.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/sci/thumbs/seated_core.jpg",
        "duration_seconds": 120,
    },
    "SCI_LOCOMOTOR_001": {
        "exercise_id": "SCI_LOCOMOTOR_001",
        "video_url": f"{VIDEO_BASE_URL}/sci/locomotor_training.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/sci/thumbs/locomotor.jpg",
        "duration_seconds": 180,
    },
    "SCI_HAND_CYCLING_001": {
        "exercise_id": "SCI_HAND_CYCLING_001",
        "video_url": f"{VIDEO_BASE_URL}/sci/hand_cycling.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/sci/thumbs/hand_cycle.jpg",
        "duration_seconds": 120,
    },
    # ========================================================================
    # STROKE ADVANCED (21 exercises)
    # ========================================================================
    "STROKE_CIMT_001": {
        "exercise_id": "STROKE_CIMT_001",
        "video_url": f"{VIDEO_BASE_URL}/stroke/cimt.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/stroke/thumbs/cimt.jpg",
        "duration_seconds": 300,
    },
    "STROKE_MCIMT_001": {
        "exercise_id": "STROKE_MCIMT_001",
        "video_url": f"{VIDEO_BASE_URL}/stroke/modified_cimt.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/stroke/thumbs/mcimt.jpg",
        "duration_seconds": 180,
    },
    "STROKE_MIRROR_UL_001": {
        "exercise_id": "STROKE_MIRROR_UL_001",
        "video_url": f"{VIDEO_BASE_URL}/stroke/mirror_therapy_arm.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/stroke/thumbs/mirror.jpg",
        "duration_seconds": 150,
    },
    "STROKE_ROBOT_UL_001": {
        "exercise_id": "STROKE_ROBOT_UL_001",
        "video_url": f"{VIDEO_BASE_URL}/stroke/robot_assisted_arm.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/stroke/thumbs/robot_arm.jpg",
        "duration_seconds": 180,
    },
    "STROKE_NMES_UL_001": {
        "exercise_id": "STROKE_NMES_UL_001",
        "video_url": f"{VIDEO_BASE_URL}/stroke/nmes_wrist.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/stroke/thumbs/nmes.jpg",
        "duration_seconds": 120,
    },
    "STROKE_TASK_REP_001": {
        "exercise_id": "STROKE_TASK_REP_001",
        "video_url": f"{VIDEO_BASE_URL}/stroke/task_specific_arm.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/stroke/thumbs/task_arm.jpg",
        "duration_seconds": 150,
    },
    "STROKE_BWSTT_001": {
        "exercise_id": "STROKE_BWSTT_001",
        "video_url": f"{VIDEO_BASE_URL}/stroke/bwstt.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/stroke/thumbs/bwstt.jpg",
        "duration_seconds": 180,
    },
    "STROKE_HIGH_INTENSITY_GAIT_001": {
        "exercise_id": "STROKE_HIGH_INTENSITY_GAIT_001",
        "video_url": f"{VIDEO_BASE_URL}/stroke/high_intensity_gait.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/stroke/thumbs/hi_gait.jpg",
        "duration_seconds": 150,
    },
    "STROKE_AEROBIC_001": {
        "exercise_id": "STROKE_AEROBIC_001",
        "video_url": f"{VIDEO_BASE_URL}/stroke/aerobic_post_stroke.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/stroke/thumbs/aerobic.jpg",
        "duration_seconds": 180,
    },
    "STROKE_STS_001": {
        "exercise_id": "STROKE_STS_001",
        "video_url": f"{VIDEO_BASE_URL}/stroke/sit_to_stand.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/stroke/thumbs/sts.jpg",
        "duration_seconds": 90,
    },
    "STROKE_ANKLE_STRAT_001": {
        "exercise_id": "STROKE_ANKLE_STRAT_001",
        "video_url": f"{VIDEO_BASE_URL}/stroke/ankle_strategy.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/stroke/thumbs/ankle_strat.jpg",
        "duration_seconds": 90,
    },
    "STROKE_HIP_STRAT_001": {
        "exercise_id": "STROKE_HIP_STRAT_001",
        "video_url": f"{VIDEO_BASE_URL}/stroke/hip_strategy.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/stroke/thumbs/hip_strat.jpg",
        "duration_seconds": 90,
    },
    "STROKE_TRUNK_CONTROL_001": {
        "exercise_id": "STROKE_TRUNK_CONTROL_001",
        "video_url": f"{VIDEO_BASE_URL}/stroke/trunk_control.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/stroke/thumbs/trunk.jpg",
        "duration_seconds": 120,
    },
    "STROKE_PROPRIOCEPTION_001": {
        "exercise_id": "STROKE_PROPRIOCEPTION_001",
        "video_url": f"{VIDEO_BASE_URL}/stroke/proprioceptive_training.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/stroke/thumbs/proprio.jpg",
        "duration_seconds": 120,
    },
    "STROKE_STEPPING_001": {
        "exercise_id": "STROKE_STEPPING_001",
        "video_url": f"{VIDEO_BASE_URL}/stroke/stepping_training.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/stroke/thumbs/stepping.jpg",
        "duration_seconds": 120,
    },
    "STROKE_OBSTACLE_GAIT_001": {
        "exercise_id": "STROKE_OBSTACLE_GAIT_001",
        "video_url": f"{VIDEO_BASE_URL}/stroke/obstacle_negotiation.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/stroke/thumbs/obstacle.jpg",
        "duration_seconds": 150,
    },
    "STROKE_SPEED_GAIT_001": {
        "exercise_id": "STROKE_SPEED_GAIT_001",
        "video_url": f"{VIDEO_BASE_URL}/stroke/gait_speed_training.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/stroke/thumbs/speed_gait.jpg",
        "duration_seconds": 120,
    },
    "STROKE_HAND_DEXTERITY_001": {
        "exercise_id": "STROKE_HAND_DEXTERITY_001",
        "video_url": f"{VIDEO_BASE_URL}/stroke/fine_motor_dexterity.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/stroke/thumbs/hand_dex.jpg",
        "duration_seconds": 150,
    },
    "STROKE_EMG_BIO_001": {
        "exercise_id": "STROKE_EMG_BIO_001",
        "video_url": f"{VIDEO_BASE_URL}/stroke/emg_biofeedback.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/stroke/thumbs/emg.jpg",
        "duration_seconds": 120,
    },
    "STROKE_NEGLECT_001": {
        "exercise_id": "STROKE_NEGLECT_001",
        "video_url": f"{VIDEO_BASE_URL}/stroke/visual_scanning_neglect.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/stroke/thumbs/neglect.jpg",
        "duration_seconds": 150,
    },
    "STROKE_PRISM_001": {
        "exercise_id": "STROKE_PRISM_001",
        "video_url": f"{VIDEO_BASE_URL}/stroke/prism_adaptation.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/stroke/thumbs/prism.jpg",
        "duration_seconds": 120,
    },
    # ========================================================================
    # PERIPHERAL NERVE (GBS, DPN, CMT, Brachial)
    # ========================================================================
    "GBS_PROM_001": {
        "exercise_id": "GBS_PROM_001",
        "video_url": f"{VIDEO_BASE_URL}/peripheral/gbs_prom.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/peripheral/thumbs/gbs_prom.jpg",
        "duration_seconds": 120,
    },
    "GBS_PRE_001": {
        "exercise_id": "GBS_PRE_001",
        "video_url": f"{VIDEO_BASE_URL}/peripheral/gbs_progressive_resistance.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/peripheral/thumbs/gbs_pre.jpg",
        "duration_seconds": 150,
    },
    "DPN_BALANCE_SLS_001": {
        "exercise_id": "DPN_BALANCE_SLS_001",
        "video_url": f"{VIDEO_BASE_URL}/peripheral/dpn_single_leg_stance.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/peripheral/thumbs/dpn_sls.jpg",
        "duration_seconds": 90,
    },
    "DPN_AEROBIC_WALK_001": {
        "exercise_id": "DPN_AEROBIC_WALK_001",
        "video_url": f"{VIDEO_BASE_URL}/peripheral/dpn_aerobic_walking.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/peripheral/thumbs/dpn_walk.jpg",
        "duration_seconds": 120,
    },
    "DPN_PROPRIOCEPTION_001": {
        "exercise_id": "DPN_PROPRIOCEPTION_001",
        "video_url": f"{VIDEO_BASE_URL}/peripheral/dpn_proprioception.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/peripheral/thumbs/dpn_proprio.jpg",
        "duration_seconds": 120,
    },
    "CMT_BALANCE_001": {
        "exercise_id": "CMT_BALANCE_001",
        "video_url": f"{VIDEO_BASE_URL}/peripheral/cmt_balance.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/peripheral/thumbs/cmt_balance.jpg",
        "duration_seconds": 120,
    },
    "BRACHIAL_PROM_001": {
        "exercise_id": "BRACHIAL_PROM_001",
        "video_url": f"{VIDEO_BASE_URL}/peripheral/brachial_prom.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/peripheral/thumbs/brachial_prom.jpg",
        "duration_seconds": 120,
    },
    "BRACHIAL_AROM_001": {
        "exercise_id": "BRACHIAL_AROM_001",
        "video_url": f"{VIDEO_BASE_URL}/peripheral/brachial_arom.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/peripheral/thumbs/brachial_arom.jpg",
        "duration_seconds": 120,
    },
    "BRACHIAL_STRENGTH_001": {
        "exercise_id": "BRACHIAL_STRENGTH_001",
        "video_url": f"{VIDEO_BASE_URL}/peripheral/brachial_strengthening.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/peripheral/thumbs/brachial_strength.jpg",
        "duration_seconds": 150,
    },
    "BRACHIAL_SENSORY_001": {
        "exercise_id": "BRACHIAL_SENSORY_001",
        "video_url": f"{VIDEO_BASE_URL}/peripheral/brachial_sensory_reeducation.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/peripheral/thumbs/brachial_sensory.jpg",
        "duration_seconds": 120,
    },
    "BRACHIAL_MIRROR_001": {
        "exercise_id": "BRACHIAL_MIRROR_001",
        "video_url": f"{VIDEO_BASE_URL}/peripheral/brachial_mirror_therapy.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/peripheral/thumbs/brachial_mirror.jpg",
        "duration_seconds": 150,
    },
    "BRACHIAL_NMES_001": {
        "exercise_id": "BRACHIAL_NMES_001",
        "video_url": f"{VIDEO_BASE_URL}/peripheral/brachial_nmes.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/peripheral/thumbs/brachial_nmes.jpg",
        "duration_seconds": 120,
    },
    # ========================================================================
    # ALS / MND (3 exercises)
    # ========================================================================
    "ALS_AEROBIC_SUBMAX_001": {
        "exercise_id": "ALS_AEROBIC_SUBMAX_001",
        "video_url": f"{VIDEO_BASE_URL}/als/submaximal_aerobic.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/als/thumbs/submax_aerobic.jpg",
        "duration_seconds": 120,
    },
    "ALS_ROM_001": {
        "exercise_id": "ALS_ROM_001",
        "video_url": f"{VIDEO_BASE_URL}/als/range_of_motion.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/als/thumbs/rom.jpg",
        "duration_seconds": 150,
    },
    "ALS_IMT_001": {
        "exercise_id": "ALS_IMT_001",
        "video_url": f"{VIDEO_BASE_URL}/als/inspiratory_muscle_training.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/als/thumbs/imt.jpg",
        "duration_seconds": 90,
    },
    # ========================================================================
    # CEREBELLAR ATAXIA (4 exercises)
    # ========================================================================
    "ATAXIA_ICT_001": {
        "exercise_id": "ATAXIA_ICT_001",
        "video_url": f"{VIDEO_BASE_URL}/ataxia/intensive_coordination.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/ataxia/thumbs/ict.jpg",
        "duration_seconds": 180,
    },
    "ATAXIA_FRENKEL_001": {
        "exercise_id": "ATAXIA_FRENKEL_001",
        "video_url": f"{VIDEO_BASE_URL}/ataxia/frenkel_exercises.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/ataxia/thumbs/frenkel.jpg",
        "duration_seconds": 150,
    },
    "ATAXIA_WEIGHT_SHIFT_001": {
        "exercise_id": "ATAXIA_WEIGHT_SHIFT_001",
        "video_url": f"{VIDEO_BASE_URL}/ataxia/weight_shifting.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/ataxia/thumbs/weight_shift.jpg",
        "duration_seconds": 120,
    },
    "ATAXIA_TANDEM_001": {
        "exercise_id": "ATAXIA_TANDEM_001",
        "video_url": f"{VIDEO_BASE_URL}/ataxia/tandem_walking.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/ataxia/thumbs/tandem.jpg",
        "duration_seconds": 90,
    },
    # ========================================================================
    # DEMENTIA & COGNITIVE (9 exercises)
    # ========================================================================
    "DEM_MULTICOMP_001": {
        "exercise_id": "DEM_MULTICOMP_001",
        "video_url": f"{VIDEO_BASE_URL}/dementia/multicomponent_exercise.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/dementia/thumbs/multicomp.jpg",
        "duration_seconds": 180,
    },
    "DEM_DANCE_001": {
        "exercise_id": "DEM_DANCE_001",
        "video_url": f"{VIDEO_BASE_URL}/dementia/dance_movement.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/dementia/thumbs/dance.jpg",
        "duration_seconds": 180,
    },
    "DEM_CHAIR_001": {
        "exercise_id": "DEM_CHAIR_001",
        "video_url": f"{VIDEO_BASE_URL}/dementia/chair_based.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/dementia/thumbs/chair.jpg",
        "duration_seconds": 120,
    },
    "DEM_WALK_SUPERVISED_001": {
        "exercise_id": "DEM_WALK_SUPERVISED_001",
        "video_url": f"{VIDEO_BASE_URL}/dementia/supervised_walking.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/dementia/thumbs/walk.jpg",
        "duration_seconds": 120,
    },
    "COG_DUAL_WALK_SERIAL_001": {
        "exercise_id": "COG_DUAL_WALK_SERIAL_001",
        "video_url": f"{VIDEO_BASE_URL}/cognitive/dual_task_serial.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/cognitive/thumbs/serial.jpg",
        "duration_seconds": 120,
    },
    "COG_DUAL_WALK_FLUENCY_001": {
        "exercise_id": "COG_DUAL_WALK_FLUENCY_001",
        "video_url": f"{VIDEO_BASE_URL}/cognitive/dual_task_fluency.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/cognitive/thumbs/fluency.jpg",
        "duration_seconds": 120,
    },
    "COG_DUAL_BALANCE_001": {
        "exercise_id": "COG_DUAL_BALANCE_001",
        "video_url": f"{VIDEO_BASE_URL}/cognitive/dual_task_balance.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/cognitive/thumbs/dual_balance.jpg",
        "duration_seconds": 120,
    },
    "COG_VARIABLE_PRIORITY_001": {
        "exercise_id": "COG_VARIABLE_PRIORITY_001",
        "video_url": f"{VIDEO_BASE_URL}/cognitive/variable_priority.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/cognitive/thumbs/variable.jpg",
        "duration_seconds": 150,
    },
    "COG_VR_DUAL_001": {
        "exercise_id": "COG_VR_DUAL_001",
        "video_url": f"{VIDEO_BASE_URL}/cognitive/vr_dual_task.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/cognitive/thumbs/vr_dual.jpg",
        "duration_seconds": 180,
    },
    # ========================================================================
    # NPH (2 exercises)
    # ========================================================================
    "NPH_GAIT_001": {
        "exercise_id": "NPH_GAIT_001",
        "video_url": f"{VIDEO_BASE_URL}/nph/gait_training.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/nph/thumbs/gait.jpg",
        "duration_seconds": 150,
    },
    "NPH_HIGHSTEP_001": {
        "exercise_id": "NPH_HIGHSTEP_001",
        "video_url": f"{VIDEO_BASE_URL}/nph/high_step_marching.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/nph/thumbs/highstep.jpg",
        "duration_seconds": 90,
    },
    # ========================================================================
    # SWALLOWING / OROFACIAL (8 exercises)
    # ========================================================================
    "SWAL_MENDELSOHN_001": {
        "exercise_id": "SWAL_MENDELSOHN_001",
        "video_url": f"{VIDEO_BASE_URL}/swallowing/mendelsohn.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/swallowing/thumbs/mendelsohn.jpg",
        "duration_seconds": 90,
    },
    "SWAL_EFFORTFUL_001": {
        "exercise_id": "SWAL_EFFORTFUL_001",
        "video_url": f"{VIDEO_BASE_URL}/swallowing/effortful_swallow.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/swallowing/thumbs/effortful.jpg",
        "duration_seconds": 60,
    },
    "SWAL_MASAKO_001": {
        "exercise_id": "SWAL_MASAKO_001",
        "video_url": f"{VIDEO_BASE_URL}/swallowing/masako_maneuver.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/swallowing/thumbs/masako.jpg",
        "duration_seconds": 60,
    },
    "SWAL_SHAKER_001": {
        "exercise_id": "SWAL_SHAKER_001",
        "video_url": f"{VIDEO_BASE_URL}/swallowing/shaker_exercise.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/swallowing/thumbs/shaker.jpg",
        "duration_seconds": 120,
    },
    "SWAL_SUPRAGLOTTIC_001": {
        "exercise_id": "SWAL_SUPRAGLOTTIC_001",
        "video_url": f"{VIDEO_BASE_URL}/swallowing/supraglottic_swallow.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/swallowing/thumbs/supraglottic.jpg",
        "duration_seconds": 90,
    },
    "SWAL_TONGUE_STRENGTH_001": {
        "exercise_id": "SWAL_TONGUE_STRENGTH_001",
        "video_url": f"{VIDEO_BASE_URL}/swallowing/tongue_strengthening.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/swallowing/thumbs/tongue.jpg",
        "duration_seconds": 90,
    },
    "SWAL_LIP_STRENGTH_001": {
        "exercise_id": "SWAL_LIP_STRENGTH_001",
        "video_url": f"{VIDEO_BASE_URL}/swallowing/lip_strengthening.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/swallowing/thumbs/lip.jpg",
        "duration_seconds": 90,
    },
    "SWAL_LSVT_LOUD_001": {
        "exercise_id": "SWAL_LSVT_LOUD_001",
        "video_url": f"{VIDEO_BASE_URL}/swallowing/lsvt_loud.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/swallowing/thumbs/lsvt_loud.jpg",
        "duration_seconds": 180,
    },
    # ========================================================================
    # RESPIRATORY (4 exercises)
    # ========================================================================
    "RESP_DIAPHRAGM_001": {
        "exercise_id": "RESP_DIAPHRAGM_001",
        "video_url": f"{VIDEO_BASE_URL}/respiratory/diaphragmatic_breathing.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/respiratory/thumbs/diaphragm.jpg",
        "duration_seconds": 90,
    },
    "RESP_GLOSSO_BREATH_001": {
        "exercise_id": "RESP_GLOSSO_BREATH_001",
        "video_url": f"{VIDEO_BASE_URL}/respiratory/glossopharyngeal_breathing.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/respiratory/thumbs/glosso.jpg",
        "duration_seconds": 120,
    },
    "RESP_COUGH_ASSIST_001": {
        "exercise_id": "RESP_COUGH_ASSIST_001",
        "video_url": f"{VIDEO_BASE_URL}/respiratory/assisted_cough.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/respiratory/thumbs/cough.jpg",
        "duration_seconds": 90,
    },
    "RESP_BREATH_STACK_001": {
        "exercise_id": "RESP_BREATH_STACK_001",
        "video_url": f"{VIDEO_BASE_URL}/respiratory/breath_stacking.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/respiratory/thumbs/stacking.jpg",
        "duration_seconds": 120,
    },
    # ========================================================================
    # FACIAL PALSY (1 exercise)
    # ========================================================================
    "FACIAL_PALSY_001": {
        "exercise_id": "FACIAL_PALSY_001",
        "video_url": f"{VIDEO_BASE_URL}/facial/facial_nerve_exercises.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/facial/thumbs/facial.jpg",
        "duration_seconds": 150,
    },
    # ========================================================================
    # SPASTICITY (4 exercises)
    # ========================================================================
    "SPAST_STRETCH_SUSTAINED_001": {
        "exercise_id": "SPAST_STRETCH_SUSTAINED_001",
        "video_url": f"{VIDEO_BASE_URL}/spasticity/sustained_stretching.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/spasticity/thumbs/stretch.jpg",
        "duration_seconds": 120,
    },
    "SPAST_POSITIONING_001": {
        "exercise_id": "SPAST_POSITIONING_001",
        "video_url": f"{VIDEO_BASE_URL}/spasticity/antispasticity_positioning.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/spasticity/thumbs/positioning.jpg",
        "duration_seconds": 150,
    },
    "SPAST_SPLINTING_001": {
        "exercise_id": "SPAST_SPLINTING_001",
        "video_url": f"{VIDEO_BASE_URL}/spasticity/splinting_program.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/spasticity/thumbs/splint.jpg",
        "duration_seconds": 120,
    },
    "SPAST_WEIGHT_BEARING_001": {
        "exercise_id": "SPAST_WEIGHT_BEARING_001",
        "video_url": f"{VIDEO_BASE_URL}/spasticity/weight_bearing.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/spasticity/thumbs/weight_bear.jpg",
        "duration_seconds": 120,
    },
    # ========================================================================
    # CEREBRAL PALSY (4 exercises)
    # ========================================================================
    "CP_AEROBIC_001": {
        "exercise_id": "CP_AEROBIC_001",
        "video_url": f"{VIDEO_BASE_URL}/cerebral_palsy/aerobic_conditioning.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/cerebral_palsy/thumbs/aerobic.jpg",
        "duration_seconds": 180,
    },
    "CP_PRT_001": {
        "exercise_id": "CP_PRT_001",
        "video_url": f"{VIDEO_BASE_URL}/cerebral_palsy/progressive_resistance.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/cerebral_palsy/thumbs/prt.jpg",
        "duration_seconds": 150,
    },
    "CP_FUNCTIONAL_001": {
        "exercise_id": "CP_FUNCTIONAL_001",
        "video_url": f"{VIDEO_BASE_URL}/cerebral_palsy/functional_training.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/cerebral_palsy/thumbs/functional.jpg",
        "duration_seconds": 150,
    },
    "CP_HIPPO_001": {
        "exercise_id": "CP_HIPPO_001",
        "video_url": f"{VIDEO_BASE_URL}/cerebral_palsy/hippotherapy.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/cerebral_palsy/thumbs/hippo.jpg",
        "duration_seconds": 180,
    },
    # ========================================================================
    # HUNTINGTON'S DISEASE (4 exercises)
    # ========================================================================
    "HD_AEROBIC_001": {
        "exercise_id": "HD_AEROBIC_001",
        "video_url": f"{VIDEO_BASE_URL}/huntington/aerobic_exercise.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/huntington/thumbs/aerobic.jpg",
        "duration_seconds": 150,
    },
    "HD_RESISTANCE_001": {
        "exercise_id": "HD_RESISTANCE_001",
        "video_url": f"{VIDEO_BASE_URL}/huntington/resistance_training.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/huntington/thumbs/resistance.jpg",
        "duration_seconds": 150,
    },
    "HD_BALANCE_001": {
        "exercise_id": "HD_BALANCE_001",
        "video_url": f"{VIDEO_BASE_URL}/huntington/balance_training.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/huntington/thumbs/balance.jpg",
        "duration_seconds": 120,
    },
    "HD_GAIT_001": {
        "exercise_id": "HD_GAIT_001",
        "video_url": f"{VIDEO_BASE_URL}/huntington/gait_training.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/huntington/thumbs/gait.jpg",
        "duration_seconds": 150,
    },
    # ========================================================================
    # AUTONOMIC & FATIGUE (7 exercises)
    # ========================================================================
    "AUTO_ORTHO_COUNTER_001": {
        "exercise_id": "AUTO_ORTHO_COUNTER_001",
        "video_url": f"{VIDEO_BASE_URL}/autonomic/orthostatic_countermaneuvers.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/autonomic/thumbs/ortho.jpg",
        "duration_seconds": 90,
    },
    "AUTO_TILT_TRAINING_001": {
        "exercise_id": "AUTO_TILT_TRAINING_001",
        "video_url": f"{VIDEO_BASE_URL}/autonomic/tilt_table_training.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/autonomic/thumbs/tilt.jpg",
        "duration_seconds": 180,
    },
    "AUTO_COMPRESSION_001": {
        "exercise_id": "AUTO_COMPRESSION_001",
        "video_url": f"{VIDEO_BASE_URL}/autonomic/compression_garments.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/autonomic/thumbs/compression.jpg",
        "duration_seconds": 90,
    },
    "FATIGUE_ENERGY_CONSERVE_001": {
        "exercise_id": "FATIGUE_ENERGY_CONSERVE_001",
        "video_url": f"{VIDEO_BASE_URL}/fatigue/energy_conservation.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/fatigue/thumbs/energy.jpg",
        "duration_seconds": 180,
    },
    "FATIGUE_PACING_001": {
        "exercise_id": "FATIGUE_PACING_001",
        "video_url": f"{VIDEO_BASE_URL}/fatigue/activity_pacing.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/fatigue/thumbs/pacing.jpg",
        "duration_seconds": 150,
    },
    "FATIGUE_SLEEP_HYGIENE_001": {
        "exercise_id": "FATIGUE_SLEEP_HYGIENE_001",
        "video_url": f"{VIDEO_BASE_URL}/fatigue/sleep_hygiene.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/fatigue/thumbs/sleep.jpg",
        "duration_seconds": 180,
    },
    "FATIGUE_COOLING_001": {
        "exercise_id": "FATIGUE_COOLING_001",
        "video_url": f"{VIDEO_BASE_URL}/fatigue/cooling_strategies.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/fatigue/thumbs/cooling.jpg",
        "duration_seconds": 120,
    },
    # ========================================================================
    # PROPRIOCEPTION (2 exercises)
    # ========================================================================
    "PROPRIOCEPTION_JOINT_POS_001": {
        "exercise_id": "PROPRIOCEPTION_JOINT_POS_001",
        "video_url": f"{VIDEO_BASE_URL}/proprioception/joint_position_sense.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/proprioception/thumbs/jps.jpg",
        "duration_seconds": 120,
    },
    "PROPRIOCEPTION_WEIGHT_SHIFT_001": {
        "exercise_id": "PROPRIOCEPTION_WEIGHT_SHIFT_001",
        "video_url": f"{VIDEO_BASE_URL}/proprioception/weight_shift_awareness.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/proprioception/thumbs/weight_shift.jpg",
        "duration_seconds": 120,
    },
    # ========================================================================
    # ADL / FUNCTIONAL (4 exercises)
    # ========================================================================
    "ADL_TRANSFER_TRAINING_001": {
        "exercise_id": "ADL_TRANSFER_TRAINING_001",
        "video_url": f"{VIDEO_BASE_URL}/adl/transfer_training.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/adl/thumbs/transfer.jpg",
        "duration_seconds": 180,
    },
    "ADL_DRESSING_001": {
        "exercise_id": "ADL_DRESSING_001",
        "video_url": f"{VIDEO_BASE_URL}/adl/dressing_training.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/adl/thumbs/dressing.jpg",
        "duration_seconds": 180,
    },
    "ADL_BATHING_001": {
        "exercise_id": "ADL_BATHING_001",
        "video_url": f"{VIDEO_BASE_URL}/adl/bathing_hygiene.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/adl/thumbs/bathing.jpg",
        "duration_seconds": 180,
    },
    "ADL_FEEDING_001": {
        "exercise_id": "ADL_FEEDING_001",
        "video_url": f"{VIDEO_BASE_URL}/adl/self_feeding.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/adl/thumbs/feeding.jpg",
        "duration_seconds": 150,
    },
    # ========================================================================
    # SPECIALIZED / MISCELLANEOUS
    # ========================================================================
    "DCM_BALANCE_001": {
        "exercise_id": "DCM_BALANCE_001",
        "video_url": f"{VIDEO_BASE_URL}/spine/dcm_balance.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/spine/thumbs/dcm_balance.jpg",
        "duration_seconds": 120,
    },
    "DCM_GRIP_001": {
        "exercise_id": "DCM_GRIP_001",
        "video_url": f"{VIDEO_BASE_URL}/spine/dcm_grip_strength.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/spine/thumbs/dcm_grip.jpg",
        "duration_seconds": 90,
    },
    "STENOSIS_FLEXION_001": {
        "exercise_id": "STENOSIS_FLEXION_001",
        "video_url": f"{VIDEO_BASE_URL}/spine/stenosis_flexion.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/spine/thumbs/stenosis_flex.jpg",
        "duration_seconds": 120,
    },
    "STENOSIS_CYCLING_001": {
        "exercise_id": "STENOSIS_CYCLING_001",
        "video_url": f"{VIDEO_BASE_URL}/spine/stenosis_recumbent_cycling.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/spine/thumbs/stenosis_bike.jpg",
        "duration_seconds": 120,
    },
    "TM_GAIT_001": {
        "exercise_id": "TM_GAIT_001",
        "video_url": f"{VIDEO_BASE_URL}/spine/tm_gait_training.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/spine/thumbs/tm_gait.jpg",
        "duration_seconds": 150,
    },
    "SMA_ROM_001": {
        "exercise_id": "SMA_ROM_001",
        "video_url": f"{VIDEO_BASE_URL}/sma/range_of_motion.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/sma/thumbs/rom.jpg",
        "duration_seconds": 150,
    },
    "SMA_RESPIRATORY_001": {
        "exercise_id": "SMA_RESPIRATORY_001",
        "video_url": f"{VIDEO_BASE_URL}/sma/respiratory_exercises.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/sma/thumbs/respiratory.jpg",
        "duration_seconds": 120,
    },
    "AQUA_GENERAL_001": {
        "exercise_id": "AQUA_GENERAL_001",
        "video_url": f"{VIDEO_BASE_URL}/aquatic/general_neuro.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/aquatic/thumbs/general.jpg",
        "duration_seconds": 180,
    },
    "AQUA_GAIT_001": {
        "exercise_id": "AQUA_GAIT_001",
        "video_url": f"{VIDEO_BASE_URL}/aquatic/gait_training.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/aquatic/thumbs/gait.jpg",
        "duration_seconds": 150,
    },
    "VR_BALANCE_001": {
        "exercise_id": "VR_BALANCE_001",
        "video_url": f"{VIDEO_BASE_URL}/vr/balance_training.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/vr/thumbs/balance.jpg",
        "duration_seconds": 150,
    },
    "VR_UL_TRAINING_001": {
        "exercise_id": "VR_UL_TRAINING_001",
        "video_url": f"{VIDEO_BASE_URL}/vr/upper_limb_training.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/vr/thumbs/ul.jpg",
        "duration_seconds": 180,
    },
    "CIRCUIT_NEURO_001": {
        "exercise_id": "CIRCUIT_NEURO_001",
        "video_url": f"{VIDEO_BASE_URL}/circuit/neuro_circuit_class.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/circuit/thumbs/circuit.jpg",
        "duration_seconds": 180,
    },
    "FES_GRASP_001": {
        "exercise_id": "FES_GRASP_001",
        "video_url": f"{VIDEO_BASE_URL}/fes/grasp_release.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/fes/thumbs/grasp.jpg",
        "duration_seconds": 150,
    },
    "MENTAL_PRACTICE_001": {
        "exercise_id": "MENTAL_PRACTICE_001",
        "video_url": f"{VIDEO_BASE_URL}/cognitive/mental_practice.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/cognitive/thumbs/mental.jpg",
        "duration_seconds": 120,
    },
    "ACTION_OBS_001": {
        "exercise_id": "ACTION_OBS_001",
        "video_url": f"{VIDEO_BASE_URL}/cognitive/action_observation.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/cognitive/thumbs/action_obs.jpg",
        "duration_seconds": 150,
    },
    "BIMANUAL_001": {
        "exercise_id": "BIMANUAL_001",
        "video_url": f"{VIDEO_BASE_URL}/stroke/bimanual_training.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/stroke/thumbs/bimanual.jpg",
        "duration_seconds": 150,
    },
    "TASK_SPECIFIC_LL_001": {
        "exercise_id": "TASK_SPECIFIC_LL_001",
        "video_url": f"{VIDEO_BASE_URL}/stroke/task_specific_leg.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/stroke/thumbs/task_leg.jpg",
        "duration_seconds": 150,
    },
    # ========================================================================
    # STROKE - ADDITIONAL EXERCISES (M-11 FIX: 18 missing video entries)
    # Speech, psychology, ADL, community, education exercises
    # ========================================================================
    # === Additional neuro videos (merged from video_registry.py) ===
    # ========================================================================
    # NEURO_BRAIN - UPPER LIMB (10 exercises)
    # ========================================================================
    "NEURO_BRAIN_UL_REACH_SUP_001": {
        "exercise_id": "NEURO_BRAIN_UL_REACH_SUP_001",
        "video_url": f"{VIDEO_BASE_URL}/brain/ul/reach_supine.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/brain/ul/thumbs/reach_supine.jpg",
        "duration_seconds": 90,
    },
    "NEURO_BRAIN_UL_REACH_SIT_001": {
        "exercise_id": "NEURO_BRAIN_UL_REACH_SIT_001",
        "video_url": f"{VIDEO_BASE_URL}/brain/ul/reach_sitting.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/brain/ul/thumbs/reach_sitting.jpg",
        "duration_seconds": 90,
    },
    "NEURO_BRAIN_UL_GRASP_SIT_001": {
        "exercise_id": "NEURO_BRAIN_UL_GRASP_SIT_001",
        "video_url": f"{VIDEO_BASE_URL}/brain/ul/grasp_release.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/brain/ul/thumbs/grasp_release.jpg",
        "duration_seconds": 120,
    },
    "NEURO_BRAIN_UL_WEXT_SIT_001": {
        "exercise_id": "NEURO_BRAIN_UL_WEXT_SIT_001",
        "video_url": f"{VIDEO_BASE_URL}/brain/ul/wrist_extension.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/brain/ul/thumbs/wrist_extension.jpg",
        "duration_seconds": 60,
    },
    "NEURO_BRAIN_UL_ELBOW_FLEX_SIT_001": {
        "exercise_id": "NEURO_BRAIN_UL_ELBOW_FLEX_SIT_001",
        "video_url": f"{VIDEO_BASE_URL}/brain/ul/elbow_flexion.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/brain/ul/thumbs/elbow_flexion.jpg",
        "duration_seconds": 60,
    },
    "NEURO_BRAIN_UL_ELBOW_EXT_SIT_001": {
        "exercise_id": "NEURO_BRAIN_UL_ELBOW_EXT_SIT_001",
        "video_url": f"{VIDEO_BASE_URL}/brain/ul/elbow_extension.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/brain/ul/thumbs/elbow_extension.jpg",
        "duration_seconds": 60,
    },
    "NEURO_BRAIN_UL_SHLD_FLEX_SIT_001": {
        "exercise_id": "NEURO_BRAIN_UL_SHLD_FLEX_SIT_001",
        "video_url": f"{VIDEO_BASE_URL}/brain/ul/shoulder_flexion.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/brain/ul/thumbs/shoulder_flexion.jpg",
        "duration_seconds": 60,
    },
    "NEURO_BRAIN_UL_SHLD_ABD_SIT_001": {
        "exercise_id": "NEURO_BRAIN_UL_SHLD_ABD_SIT_001",
        "video_url": f"{VIDEO_BASE_URL}/brain/ul/shoulder_abduction.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/brain/ul/thumbs/shoulder_abduction.jpg",
        "duration_seconds": 60,
    },
    "NEURO_BRAIN_UL_CIMT_001": {
        "exercise_id": "NEURO_BRAIN_UL_CIMT_001",
        "video_url": f"{VIDEO_BASE_URL}/brain/ul/cimt_therapy.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/brain/ul/thumbs/cimt_therapy.jpg",
        "duration_seconds": 300,
    },
    "NEURO_BRAIN_UL_MIRROR_001": {
        "exercise_id": "NEURO_BRAIN_UL_MIRROR_001",
        "video_url": f"{VIDEO_BASE_URL}/brain/ul/mirror_therapy.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/brain/ul/thumbs/mirror_therapy.jpg",
        "duration_seconds": 180,
    },
    # ========================================================================
    # NEURO_BRAIN - LOWER LIMB (10 exercises)
    # ========================================================================
    "NEURO_BRAIN_LL_HIP_FLEX_SUP_001": {
        "exercise_id": "NEURO_BRAIN_LL_HIP_FLEX_SUP_001",
        "video_url": f"{VIDEO_BASE_URL}/brain/ll/hip_flexion_supine.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/brain/ll/thumbs/hip_flexion_supine.jpg",
        "duration_seconds": 90,
    },
    "NEURO_BRAIN_LL_HIP_ABD_SUP_001": {
        "exercise_id": "NEURO_BRAIN_LL_HIP_ABD_SUP_001",
        "video_url": f"{VIDEO_BASE_URL}/brain/ll/hip_abduction_supine.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/brain/ll/thumbs/hip_abduction_supine.jpg",
        "duration_seconds": 90,
    },
    "NEURO_BRAIN_LL_KNEE_EXT_SIT_001": {
        "exercise_id": "NEURO_BRAIN_LL_KNEE_EXT_SIT_001",
        "video_url": f"{VIDEO_BASE_URL}/brain/ll/knee_extension.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/brain/ll/thumbs/knee_extension.jpg",
        "duration_seconds": 90,
    },
    "NEURO_BRAIN_LL_KNEE_FLEX_SIT_001": {
        "exercise_id": "NEURO_BRAIN_LL_KNEE_FLEX_SIT_001",
        "video_url": f"{VIDEO_BASE_URL}/brain/ll/knee_flexion.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/brain/ll/thumbs/knee_flexion.jpg",
        "duration_seconds": 90,
    },
    "NEURO_BRAIN_LL_ANKLE_DF_SIT_001": {
        "exercise_id": "NEURO_BRAIN_LL_ANKLE_DF_SIT_001",
        "video_url": f"{VIDEO_BASE_URL}/brain/ll/ankle_dorsiflexion.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/brain/ll/thumbs/ankle_dorsiflexion.jpg",
        "duration_seconds": 60,
    },
    "NEURO_BRAIN_LL_ANKLE_PF_SIT_001": {
        "exercise_id": "NEURO_BRAIN_LL_ANKLE_PF_SIT_001",
        "video_url": f"{VIDEO_BASE_URL}/brain/ll/ankle_plantarflexion.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/brain/ll/thumbs/ankle_plantarflexion.jpg",
        "duration_seconds": 60,
    },
    "NEURO_BRAIN_LL_BRIDGE_SUP_001": {
        "exercise_id": "NEURO_BRAIN_LL_BRIDGE_SUP_001",
        "video_url": f"{VIDEO_BASE_URL}/brain/ll/bridging.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/brain/ll/thumbs/bridging.jpg",
        "duration_seconds": 90,
    },
    "NEURO_BRAIN_LL_STS_001": {
        "exercise_id": "NEURO_BRAIN_LL_STS_001",
        "video_url": f"{VIDEO_BASE_URL}/brain/ll/sit_to_stand.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/brain/ll/thumbs/sit_to_stand.jpg",
        "duration_seconds": 120,
    },
    "NEURO_BRAIN_LL_STEP_FWD_001": {
        "exercise_id": "NEURO_BRAIN_LL_STEP_FWD_001",
        "video_url": f"{VIDEO_BASE_URL}/brain/ll/forward_stepping.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/brain/ll/thumbs/forward_stepping.jpg",
        "duration_seconds": 90,
    },
    "NEURO_BRAIN_LL_STEP_LAT_001": {
        "exercise_id": "NEURO_BRAIN_LL_STEP_LAT_001",
        "video_url": f"{VIDEO_BASE_URL}/brain/ll/lateral_stepping.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/brain/ll/thumbs/lateral_stepping.jpg",
        "duration_seconds": 90,
    },
    # ========================================================================
    # NEURO_BRAIN - TRUNK (5 exercises)
    # ========================================================================
    "NEURO_BRAIN_TRUNK_ROT_SIT_001": {
        "exercise_id": "NEURO_BRAIN_TRUNK_ROT_SIT_001",
        "video_url": f"{VIDEO_BASE_URL}/brain/trunk/trunk_rotation.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/brain/trunk/thumbs/trunk_rotation.jpg",
        "duration_seconds": 90,
    },
    "NEURO_BRAIN_TRUNK_FLEX_SIT_001": {
        "exercise_id": "NEURO_BRAIN_TRUNK_FLEX_SIT_001",
        "video_url": f"{VIDEO_BASE_URL}/brain/trunk/trunk_flexion.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/brain/trunk/thumbs/trunk_flexion.jpg",
        "duration_seconds": 90,
    },
    "NEURO_BRAIN_TRUNK_LAT_SIT_001": {
        "exercise_id": "NEURO_BRAIN_TRUNK_LAT_SIT_001",
        "video_url": f"{VIDEO_BASE_URL}/brain/trunk/trunk_lateral.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/brain/trunk/thumbs/trunk_lateral.jpg",
        "duration_seconds": 90,
    },
    "NEURO_BRAIN_TRUNK_CTRL_SIT_001": {
        "exercise_id": "NEURO_BRAIN_TRUNK_CTRL_SIT_001",
        "video_url": f"{VIDEO_BASE_URL}/brain/trunk/trunk_control.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/brain/trunk/thumbs/trunk_control.jpg",
        "duration_seconds": 120,
    },
    "NEURO_BRAIN_TRUNK_REACH_SIT_001": {
        "exercise_id": "NEURO_BRAIN_TRUNK_REACH_SIT_001",
        "video_url": f"{VIDEO_BASE_URL}/brain/trunk/trunk_reaching.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/brain/trunk/thumbs/trunk_reaching.jpg",
        "duration_seconds": 90,
    },
    # ========================================================================
    # NEURO_BRAIN - BALANCE (7 exercises)
    # ========================================================================
    "NEURO_BRAIN_BAL_SIT_STATIC_001": {
        "exercise_id": "NEURO_BRAIN_BAL_SIT_STATIC_001",
        "video_url": f"{VIDEO_BASE_URL}/brain/balance/static_sitting.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/brain/balance/thumbs/static_sitting.jpg",
        "duration_seconds": 90,
    },
    "NEURO_BRAIN_BAL_SIT_DYNAMIC_001": {
        "exercise_id": "NEURO_BRAIN_BAL_SIT_DYNAMIC_001",
        "video_url": f"{VIDEO_BASE_URL}/brain/balance/dynamic_sitting.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/brain/balance/thumbs/dynamic_sitting.jpg",
        "duration_seconds": 120,
    },
    "NEURO_BRAIN_BAL_STAND_STATIC_001": {
        "exercise_id": "NEURO_BRAIN_BAL_STAND_STATIC_001",
        "video_url": f"{VIDEO_BASE_URL}/brain/balance/static_standing.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/brain/balance/thumbs/static_standing.jpg",
        "duration_seconds": 90,
    },
    "NEURO_BRAIN_BAL_STAND_DYNAMIC_001": {
        "exercise_id": "NEURO_BRAIN_BAL_STAND_DYNAMIC_001",
        "video_url": f"{VIDEO_BASE_URL}/brain/balance/dynamic_standing.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/brain/balance/thumbs/dynamic_standing.jpg",
        "duration_seconds": 120,
    },
    "NEURO_BRAIN_BAL_SINGLE_LEG_001": {
        "exercise_id": "NEURO_BRAIN_BAL_SINGLE_LEG_001",
        "video_url": f"{VIDEO_BASE_URL}/brain/balance/single_leg_stance.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/brain/balance/thumbs/single_leg_stance.jpg",
        "duration_seconds": 120,
    },
    "NEURO_BRAIN_BAL_TANDEM_001": {
        "exercise_id": "NEURO_BRAIN_BAL_TANDEM_001",
        "video_url": f"{VIDEO_BASE_URL}/brain/balance/tandem_stance.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/brain/balance/thumbs/tandem_stance.jpg",
        "duration_seconds": 90,
    },
    "NEURO_BRAIN_BAL_PERTURB_001": {
        "exercise_id": "NEURO_BRAIN_BAL_PERTURB_001",
        "video_url": f"{VIDEO_BASE_URL}/brain/balance/perturbation.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/brain/balance/thumbs/perturbation.jpg",
        "duration_seconds": 180,
    },
    # ========================================================================
    # NEURO_BRAIN - GAIT (8 exercises)
    # ========================================================================
    "NEURO_BRAIN_GAIT_TREAD_001": {
        "exercise_id": "NEURO_BRAIN_GAIT_TREAD_001",
        "video_url": f"{VIDEO_BASE_URL}/brain/gait/treadmill.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/brain/gait/thumbs/treadmill.jpg",
        "duration_seconds": 180,
    },
    "NEURO_BRAIN_GAIT_TREAD_BWS_001": {
        "exercise_id": "NEURO_BRAIN_GAIT_TREAD_BWS_001",
        "video_url": f"{VIDEO_BASE_URL}/brain/gait/treadmill_bws.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/brain/gait/thumbs/treadmill_bws.jpg",
        "duration_seconds": 180,
    },
    "NEURO_BRAIN_GAIT_OVER_001": {
        "exercise_id": "NEURO_BRAIN_GAIT_OVER_001",
        "video_url": f"{VIDEO_BASE_URL}/brain/gait/overground.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/brain/gait/thumbs/overground.jpg",
        "duration_seconds": 180,
    },
    "NEURO_BRAIN_GAIT_TASK_001": {
        "exercise_id": "NEURO_BRAIN_GAIT_TASK_001",
        "video_url": f"{VIDEO_BASE_URL}/brain/gait/task_specific.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/brain/gait/thumbs/task_specific.jpg",
        "duration_seconds": 180,
    },
    "NEURO_BRAIN_GAIT_STAIR_001": {
        "exercise_id": "NEURO_BRAIN_GAIT_STAIR_001",
        "video_url": f"{VIDEO_BASE_URL}/brain/gait/stair_climbing.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/brain/gait/thumbs/stair_climbing.jpg",
        "duration_seconds": 180,
    },
    "NEURO_BRAIN_GAIT_OUTDOOR_001": {
        "exercise_id": "NEURO_BRAIN_GAIT_OUTDOOR_001",
        "video_url": f"{VIDEO_BASE_URL}/brain/gait/outdoor_walking.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/brain/gait/thumbs/outdoor_walking.jpg",
        "duration_seconds": 180,
    },
    "NEURO_BRAIN_GAIT_SPEED_001": {
        "exercise_id": "NEURO_BRAIN_GAIT_SPEED_001",
        "video_url": f"{VIDEO_BASE_URL}/brain/gait/speed_training.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/brain/gait/thumbs/speed_training.jpg",
        "duration_seconds": 120,
    },
    "NEURO_BRAIN_GAIT_ENDUR_001": {
        "exercise_id": "NEURO_BRAIN_GAIT_ENDUR_001",
        "video_url": f"{VIDEO_BASE_URL}/brain/gait/endurance.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/brain/gait/thumbs/endurance.jpg",
        "duration_seconds": 180,
    },
    # ========================================================================
    # NEURO_BRAIN - TRANSFERS (5 exercises)
    # ========================================================================
    "NEURO_BRAIN_TRANS_SUPINE_SIT_001": {
        "exercise_id": "NEURO_BRAIN_TRANS_SUPINE_SIT_001",
        "video_url": f"{VIDEO_BASE_URL}/brain/transfers/supine_to_sit.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/brain/transfers/thumbs/supine_to_sit.jpg",
        "duration_seconds": 120,
    },
    "NEURO_BRAIN_TRANS_SIT_STAND_001": {
        "exercise_id": "NEURO_BRAIN_TRANS_SIT_STAND_001",
        "video_url": f"{VIDEO_BASE_URL}/brain/transfers/sit_to_stand.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/brain/transfers/thumbs/sit_to_stand.jpg",
        "duration_seconds": 120,
    },
    "NEURO_BRAIN_TRANS_BED_CHAIR_001": {
        "exercise_id": "NEURO_BRAIN_TRANS_BED_CHAIR_001",
        "video_url": f"{VIDEO_BASE_URL}/brain/transfers/bed_to_chair.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/brain/transfers/thumbs/bed_to_chair.jpg",
        "duration_seconds": 150,
    },
    "NEURO_BRAIN_TRANS_PIVOT_001": {
        "exercise_id": "NEURO_BRAIN_TRANS_PIVOT_001",
        "video_url": f"{VIDEO_BASE_URL}/brain/transfers/pivot.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/brain/transfers/thumbs/pivot.jpg",
        "duration_seconds": 120,
    },
    "NEURO_BRAIN_TRANS_SLIDE_001": {
        "exercise_id": "NEURO_BRAIN_TRANS_SLIDE_001",
        "video_url": f"{VIDEO_BASE_URL}/brain/transfers/sliding_board.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/brain/transfers/thumbs/sliding_board.jpg",
        "duration_seconds": 150,
    },
    # ========================================================================
    # NEURO_SPINE - UPPER LIMB (8 exercises)
    # ========================================================================
    # ========================================================================
    # NEURO_SPINE - LOWER LIMB (7 exercises)
    # ========================================================================
    # ========================================================================
    # NEURO_SPINE - TRUNK (4 exercises)
    # ========================================================================
    # ========================================================================
    # NEURO_SPINE - TRANSFERS (5 exercises)
    # ========================================================================
    # ========================================================================
    # NEURO_SPINE - RESPIRATORY (4 exercises)
    # ========================================================================
    # ========================================================================
    # NEURO_FUNC - MOTOR LEARNING (5 exercises)
    # ========================================================================
    "NEURO_FUNC_MOTOR_REPET_001": {
        "exercise_id": "NEURO_FUNC_MOTOR_REPET_001",
        "video_url": f"{VIDEO_BASE_URL}/func/motor/repetitive_practice.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/func/motor/thumbs/repetitive_practice.jpg",
        "duration_seconds": 180,
    },
    "NEURO_FUNC_MOTOR_TASK_001": {
        "exercise_id": "NEURO_FUNC_MOTOR_TASK_001",
        "video_url": f"{VIDEO_BASE_URL}/func/motor/task_specific.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/func/motor/thumbs/task_specific.jpg",
        "duration_seconds": 180,
    },
    "NEURO_FUNC_MOTOR_DUAL_001": {
        "exercise_id": "NEURO_FUNC_MOTOR_DUAL_001",
        "video_url": f"{VIDEO_BASE_URL}/func/motor/dual_task.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/func/motor/thumbs/dual_task.jpg",
        "duration_seconds": 180,
    },
    "NEURO_FUNC_MOTOR_MENTAL_001": {
        "exercise_id": "NEURO_FUNC_MOTOR_MENTAL_001",
        "video_url": f"{VIDEO_BASE_URL}/func/motor/mental_practice.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/func/motor/thumbs/mental_practice.jpg",
        "duration_seconds": 120,
    },
    "NEURO_FUNC_MOTOR_BILATERAL_001": {
        "exercise_id": "NEURO_FUNC_MOTOR_BILATERAL_001",
        "video_url": f"{VIDEO_BASE_URL}/func/motor/bilateral_arm.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/func/motor/thumbs/bilateral_arm.jpg",
        "duration_seconds": 120,
    },
    # ========================================================================
    # NEURO_FUNC - ADL (6 exercises)
    # ========================================================================
    "NEURO_FUNC_ADL_DRESS_UL_001": {
        "exercise_id": "NEURO_FUNC_ADL_DRESS_UL_001",
        "video_url": f"{VIDEO_BASE_URL}/func/adl/upper_dressing.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/func/adl/thumbs/upper_dressing.jpg",
        "duration_seconds": 180,
    },
    "NEURO_FUNC_ADL_DRESS_LL_001": {
        "exercise_id": "NEURO_FUNC_ADL_DRESS_LL_001",
        "video_url": f"{VIDEO_BASE_URL}/func/adl/lower_dressing.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/func/adl/thumbs/lower_dressing.jpg",
        "duration_seconds": 180,
    },
    "NEURO_FUNC_ADL_GROOM_001": {
        "exercise_id": "NEURO_FUNC_ADL_GROOM_001",
        "video_url": f"{VIDEO_BASE_URL}/func/adl/grooming.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/func/adl/thumbs/grooming.jpg",
        "duration_seconds": 120,
    },
    "NEURO_FUNC_ADL_FEED_001": {
        "exercise_id": "NEURO_FUNC_ADL_FEED_001",
        "video_url": f"{VIDEO_BASE_URL}/func/adl/feeding.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/func/adl/thumbs/feeding.jpg",
        "duration_seconds": 180,
    },
    "NEURO_FUNC_ADL_TOILET_001": {
        "exercise_id": "NEURO_FUNC_ADL_TOILET_001",
        "video_url": f"{VIDEO_BASE_URL}/func/adl/toileting.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/func/adl/thumbs/toileting.jpg",
        "duration_seconds": 180,
    },
    "NEURO_FUNC_ADL_BATH_001": {
        "exercise_id": "NEURO_FUNC_ADL_BATH_001",
        "video_url": f"{VIDEO_BASE_URL}/func/adl/bathing.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/func/adl/thumbs/bathing.jpg",
        "duration_seconds": 180,
    },
    # ========================================================================
    # NEURO_OROFAC - OROFACIAL/SWALLOW (8 exercises)
    # ========================================================================
    "NEURO_OROFAC_TONGUE_LAT_001": {
        "exercise_id": "NEURO_OROFAC_TONGUE_LAT_001",
        "video_url": f"{VIDEO_BASE_URL}/orofac/tongue_lateralization.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/orofac/thumbs/tongue_lateralization.jpg",
        "duration_seconds": 60,
    },
    "NEURO_OROFAC_TONGUE_ELEV_001": {
        "exercise_id": "NEURO_OROFAC_TONGUE_ELEV_001",
        "video_url": f"{VIDEO_BASE_URL}/orofac/tongue_elevation.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/orofac/thumbs/tongue_elevation.jpg",
        "duration_seconds": 60,
    },
    "NEURO_OROFAC_LIP_SEAL_001": {
        "exercise_id": "NEURO_OROFAC_LIP_SEAL_001",
        "video_url": f"{VIDEO_BASE_URL}/orofac/lip_seal.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/orofac/thumbs/lip_seal.jpg",
        "duration_seconds": 60,
    },
    "NEURO_OROFAC_JAW_ROM_001": {
        "exercise_id": "NEURO_OROFAC_JAW_ROM_001",
        "video_url": f"{VIDEO_BASE_URL}/orofac/jaw_rom.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/orofac/thumbs/jaw_rom.jpg",
        "duration_seconds": 60,
    },
    "NEURO_OROFAC_SHAKER_001": {
        "exercise_id": "NEURO_OROFAC_SHAKER_001",
        "video_url": f"{VIDEO_BASE_URL}/orofac/shaker_exercise.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/orofac/thumbs/shaker_exercise.jpg",
        "duration_seconds": 120,
    },
    "NEURO_OROFAC_MEND_001": {
        "exercise_id": "NEURO_OROFAC_MEND_001",
        "video_url": f"{VIDEO_BASE_URL}/orofac/mendelsohn.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/orofac/thumbs/mendelsohn.jpg",
        "duration_seconds": 90,
    },
    "NEURO_OROFAC_SUPRAGLOT_001": {
        "exercise_id": "NEURO_OROFAC_SUPRAGLOT_001",
        "video_url": f"{VIDEO_BASE_URL}/orofac/supraglottic_swallow.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/orofac/thumbs/supraglottic_swallow.jpg",
        "duration_seconds": 90,
    },
    "NEURO_OROFAC_EFFORTFUL_001": {
        "exercise_id": "NEURO_OROFAC_EFFORTFUL_001",
        "video_url": f"{VIDEO_BASE_URL}/orofac/effortful_swallow.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/orofac/thumbs/effortful_swallow.jpg",
        "duration_seconds": 60,
    },
    # === Placeholder videos (auto-generated) ===
    "NEURO_SCI_LL_ANKLE_ROM_001": {
        "exercise_id": "NEURO_SCI_LL_ANKLE_ROM_001",
        "video_url": f"{VIDEO_BASE_URL}/neuro/sci/ll_ankle_rom_001.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/neuro/sci/thumbs/ll_ankle_rom_001.jpg",
        "duration_seconds": 90,
    },
    "NEURO_SCI_LL_FES_CYCLE_001": {
        "exercise_id": "NEURO_SCI_LL_FES_CYCLE_001",
        "video_url": f"{VIDEO_BASE_URL}/neuro/sci/ll_fes_cycle_001.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/neuro/sci/thumbs/ll_fes_cycle_001.jpg",
        "duration_seconds": 90,
    },
    "NEURO_SCI_LL_HIP_ABD_SUP_001": {
        "exercise_id": "NEURO_SCI_LL_HIP_ABD_SUP_001",
        "video_url": f"{VIDEO_BASE_URL}/neuro/sci/ll_hip_abd_sup_001.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/neuro/sci/thumbs/ll_hip_abd_sup_001.jpg",
        "duration_seconds": 90,
    },
    "NEURO_SCI_LL_HIP_FLEX_SUP_001": {
        "exercise_id": "NEURO_SCI_LL_HIP_FLEX_SUP_001",
        "video_url": f"{VIDEO_BASE_URL}/neuro/sci/ll_hip_flex_sup_001.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/neuro/sci/thumbs/ll_hip_flex_sup_001.jpg",
        "duration_seconds": 90,
    },
    "NEURO_SCI_LL_KNEE_ROM_001": {
        "exercise_id": "NEURO_SCI_LL_KNEE_ROM_001",
        "video_url": f"{VIDEO_BASE_URL}/neuro/sci/ll_knee_rom_001.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/neuro/sci/thumbs/ll_knee_rom_001.jpg",
        "duration_seconds": 90,
    },
    "NEURO_SCI_LL_LOKOMAT_001": {
        "exercise_id": "NEURO_SCI_LL_LOKOMAT_001",
        "video_url": f"{VIDEO_BASE_URL}/neuro/sci/ll_lokomat_001.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/neuro/sci/thumbs/ll_lokomat_001.jpg",
        "duration_seconds": 90,
    },
    "NEURO_SCI_LL_STAND_FRAME_001": {
        "exercise_id": "NEURO_SCI_LL_STAND_FRAME_001",
        "video_url": f"{VIDEO_BASE_URL}/neuro/sci/ll_stand_frame_001.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/neuro/sci/thumbs/ll_stand_frame_001.jpg",
        "duration_seconds": 90,
    },
    "NEURO_SCI_RESP_ASSIST_COUGH_001": {
        "exercise_id": "NEURO_SCI_RESP_ASSIST_COUGH_001",
        "video_url": f"{VIDEO_BASE_URL}/neuro/sci/resp_assist_cough_001.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/neuro/sci/thumbs/resp_assist_cough_001.jpg",
        "duration_seconds": 90,
    },
    "NEURO_SCI_RESP_DIAPHRAGM_001": {
        "exercise_id": "NEURO_SCI_RESP_DIAPHRAGM_001",
        "video_url": f"{VIDEO_BASE_URL}/neuro/sci/resp_diaphragm_001.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/neuro/sci/thumbs/resp_diaphragm_001.jpg",
        "duration_seconds": 90,
    },
    "NEURO_SCI_RESP_GLOSSO_001": {
        "exercise_id": "NEURO_SCI_RESP_GLOSSO_001",
        "video_url": f"{VIDEO_BASE_URL}/neuro/sci/resp_glosso_001.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/neuro/sci/thumbs/resp_glosso_001.jpg",
        "duration_seconds": 90,
    },
    "NEURO_SCI_RESP_INCENT_001": {
        "exercise_id": "NEURO_SCI_RESP_INCENT_001",
        "video_url": f"{VIDEO_BASE_URL}/neuro/sci/resp_incent_001.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/neuro/sci/thumbs/resp_incent_001.jpg",
        "duration_seconds": 90,
    },
    "NEURO_SCI_TRANS_CAR_001": {
        "exercise_id": "NEURO_SCI_TRANS_CAR_001",
        "video_url": f"{VIDEO_BASE_URL}/neuro/sci/trans_car_001.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/neuro/sci/thumbs/trans_car_001.jpg",
        "duration_seconds": 90,
    },
    "NEURO_SCI_TRANS_DEP_001": {
        "exercise_id": "NEURO_SCI_TRANS_DEP_001",
        "video_url": f"{VIDEO_BASE_URL}/neuro/sci/trans_dep_001.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/neuro/sci/thumbs/trans_dep_001.jpg",
        "duration_seconds": 90,
    },
    "NEURO_SCI_TRANS_FLOOR_001": {
        "exercise_id": "NEURO_SCI_TRANS_FLOOR_001",
        "video_url": f"{VIDEO_BASE_URL}/neuro/sci/trans_floor_001.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/neuro/sci/thumbs/trans_floor_001.jpg",
        "duration_seconds": 90,
    },
    "NEURO_SCI_TRANS_PIVOT_001": {
        "exercise_id": "NEURO_SCI_TRANS_PIVOT_001",
        "video_url": f"{VIDEO_BASE_URL}/neuro/sci/trans_pivot_001.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/neuro/sci/thumbs/trans_pivot_001.jpg",
        "duration_seconds": 90,
    },
    "NEURO_SCI_TRANS_SLIDE_001": {
        "exercise_id": "NEURO_SCI_TRANS_SLIDE_001",
        "video_url": f"{VIDEO_BASE_URL}/neuro/sci/trans_slide_001.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/neuro/sci/thumbs/trans_slide_001.jpg",
        "duration_seconds": 90,
    },
    "NEURO_SCI_TRUNK_CTRL_SIT_001": {
        "exercise_id": "NEURO_SCI_TRUNK_CTRL_SIT_001",
        "video_url": f"{VIDEO_BASE_URL}/neuro/sci/trunk_ctrl_sit_001.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/neuro/sci/thumbs/trunk_ctrl_sit_001.jpg",
        "duration_seconds": 90,
    },
    "NEURO_SCI_TRUNK_LONG_SIT_001": {
        "exercise_id": "NEURO_SCI_TRUNK_LONG_SIT_001",
        "video_url": f"{VIDEO_BASE_URL}/neuro/sci/trunk_long_sit_001.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/neuro/sci/thumbs/trunk_long_sit_001.jpg",
        "duration_seconds": 90,
    },
    "NEURO_SCI_TRUNK_REACH_001": {
        "exercise_id": "NEURO_SCI_TRUNK_REACH_001",
        "video_url": f"{VIDEO_BASE_URL}/neuro/sci/trunk_reach_001.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/neuro/sci/thumbs/trunk_reach_001.jpg",
        "duration_seconds": 90,
    },
    "NEURO_SCI_TRUNK_ROT_001": {
        "exercise_id": "NEURO_SCI_TRUNK_ROT_001",
        "video_url": f"{VIDEO_BASE_URL}/neuro/sci/trunk_rot_001.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/neuro/sci/thumbs/trunk_rot_001.jpg",
        "duration_seconds": 90,
    },
    "NEURO_SCI_UL_ELBOW_EXT_001": {
        "exercise_id": "NEURO_SCI_UL_ELBOW_EXT_001",
        "video_url": f"{VIDEO_BASE_URL}/neuro/sci/ul_elbow_ext_001.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/neuro/sci/thumbs/ul_elbow_ext_001.jpg",
        "duration_seconds": 90,
    },
    "NEURO_SCI_UL_ELBOW_FLEX_001": {
        "exercise_id": "NEURO_SCI_UL_ELBOW_FLEX_001",
        "video_url": f"{VIDEO_BASE_URL}/neuro/sci/ul_elbow_flex_001.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/neuro/sci/thumbs/ul_elbow_flex_001.jpg",
        "duration_seconds": 90,
    },
    "NEURO_SCI_UL_PUSHUP_001": {
        "exercise_id": "NEURO_SCI_UL_PUSHUP_001",
        "video_url": f"{VIDEO_BASE_URL}/neuro/sci/ul_pushup_001.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/neuro/sci/thumbs/ul_pushup_001.jpg",
        "duration_seconds": 90,
    },
    "NEURO_SCI_UL_SHLD_EXT_001": {
        "exercise_id": "NEURO_SCI_UL_SHLD_EXT_001",
        "video_url": f"{VIDEO_BASE_URL}/neuro/sci/ul_shld_ext_001.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/neuro/sci/thumbs/ul_shld_ext_001.jpg",
        "duration_seconds": 90,
    },
    "NEURO_SCI_UL_SHLD_FLEX_001": {
        "exercise_id": "NEURO_SCI_UL_SHLD_FLEX_001",
        "video_url": f"{VIDEO_BASE_URL}/neuro/sci/ul_shld_flex_001.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/neuro/sci/thumbs/ul_shld_flex_001.jpg",
        "duration_seconds": 90,
    },
    "NEURO_SCI_UL_TENODESIS_001": {
        "exercise_id": "NEURO_SCI_UL_TENODESIS_001",
        "video_url": f"{VIDEO_BASE_URL}/neuro/sci/ul_tenodesis_001.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/neuro/sci/thumbs/ul_tenodesis_001.jpg",
        "duration_seconds": 90,
    },
    "NEURO_SCI_UL_WC_PROP_001": {
        "exercise_id": "NEURO_SCI_UL_WC_PROP_001",
        "video_url": f"{VIDEO_BASE_URL}/neuro/sci/ul_wc_prop_001.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/neuro/sci/thumbs/ul_wc_prop_001.jpg",
        "duration_seconds": 90,
    },
    "NEURO_SCI_UL_WRIST_EXT_001": {
        "exercise_id": "NEURO_SCI_UL_WRIST_EXT_001",
        "video_url": f"{VIDEO_BASE_URL}/neuro/sci/ul_wrist_ext_001.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/neuro/sci/thumbs/ul_wrist_ext_001.jpg",
        "duration_seconds": 90,
    },
}


# ============================================================================
# HELPER FUNCTIONS
# ============================================================================


def get_extended_video(exercise_id: str) -> dict:
    """Get video info for an extended exercise."""
    return NEURO_VIDEO_REGISTRY.get(exercise_id, {})


def get_all_extended_video_ids() -> list:
    """Get all exercise IDs with video mappings."""
    return list(NEURO_VIDEO_REGISTRY.keys())


def get_extended_video_stats() -> dict:
    """Get statistics about extended video registry."""
    return {
        "total_videos": len(NEURO_VIDEO_REGISTRY),
        "categories": len(set(vid.split("_")[0] for vid in NEURO_VIDEO_REGISTRY.keys())),
    }
