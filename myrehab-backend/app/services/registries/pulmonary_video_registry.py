"""
Pulmonary Video Registry
=========================
Placeholder video URLs for pulmonary exercises.
Upload actual videos to the URL paths and they will work automatically.
"""

from typing import Dict, Any

# Sprint4: Use centralized config instead of hardcoded URL
from app.core.config import settings

VIDEO_BASE_URL = settings.VIDEO_BASE_URL  # https://videos.myrehab.uz (or env override)


PULMONARY_VIDEO_REGISTRY: Dict[str, Dict[str, Any]] = {
    "PULM_ACT_ACBT_001": {
        "exercise_id": "PULM_ACT_ACBT_001",
        "video_url": f"{VIDEO_BASE_URL}/pulmonary/act/acbt_001.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/pulmonary/act/thumbs/acbt_001.jpg",
        "duration_seconds": 90,
    },
    "PULM_ACT_AUTOGENIC_001": {
        "exercise_id": "PULM_ACT_AUTOGENIC_001",
        "video_url": f"{VIDEO_BASE_URL}/pulmonary/act/autogenic_001.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/pulmonary/act/thumbs/autogenic_001.jpg",
        "duration_seconds": 90,
    },
    "PULM_ACT_PEP_001": {
        "exercise_id": "PULM_ACT_PEP_001",
        "video_url": f"{VIDEO_BASE_URL}/pulmonary/act/pep_001.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/pulmonary/act/thumbs/pep_001.jpg",
        "duration_seconds": 90,
    },
    "PULM_ACT_POSTURAL_DRAINAGE_001": {
        "exercise_id": "PULM_ACT_POSTURAL_DRAINAGE_001",
        "video_url": f"{VIDEO_BASE_URL}/pulmonary/act/postural_drainage_001.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/pulmonary/act/thumbs/postural_drainage_001.jpg",
        "duration_seconds": 90,
    },
    "PULM_ASTHMA_ENDURANCE_001": {
        "exercise_id": "PULM_ASTHMA_ENDURANCE_001",
        "video_url": f"{VIDEO_BASE_URL}/pulmonary/asthma/endurance_001.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/pulmonary/asthma/thumbs/endurance_001.jpg",
        "duration_seconds": 90,
    },
    "PULM_ASTHMA_NASAL_BREATH_001": {
        "exercise_id": "PULM_ASTHMA_NASAL_BREATH_001",
        "video_url": f"{VIDEO_BASE_URL}/pulmonary/asthma/nasal_breath_001.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/pulmonary/asthma/thumbs/nasal_breath_001.jpg",
        "duration_seconds": 90,
    },
    "PULM_ASTHMA_SWIM_001": {
        "exercise_id": "PULM_ASTHMA_SWIM_001",
        "video_url": f"{VIDEO_BASE_URL}/pulmonary/asthma/swim_001.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/pulmonary/asthma/thumbs/swim_001.jpg",
        "duration_seconds": 90,
    },
    "PULM_ASTHMA_WARMUP_001": {
        "exercise_id": "PULM_ASTHMA_WARMUP_001",
        "video_url": f"{VIDEO_BASE_URL}/pulmonary/asthma/warmup_001.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/pulmonary/asthma/thumbs/warmup_001.jpg",
        "duration_seconds": 90,
    },
    "PULM_COPD_ADL_UE_TRAIN_001": {
        "exercise_id": "PULM_COPD_ADL_UE_TRAIN_001",
        "video_url": f"{VIDEO_BASE_URL}/pulmonary/copd/adl_ue_train_001.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/pulmonary/copd/thumbs/adl_ue_train_001.jpg",
        "duration_seconds": 90,
    },
    "PULM_COPD_BALANCE_001": {
        "exercise_id": "PULM_COPD_BALANCE_001",
        "video_url": f"{VIDEO_BASE_URL}/pulmonary/copd/balance_001.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/pulmonary/copd/thumbs/balance_001.jpg",
        "duration_seconds": 90,
    },
    "PULM_COPD_CYCLE_ENDURANCE_001": {
        "exercise_id": "PULM_COPD_CYCLE_ENDURANCE_001",
        "video_url": f"{VIDEO_BASE_URL}/pulmonary/copd/cycle_endurance_001.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/pulmonary/copd/thumbs/cycle_endurance_001.jpg",
        "duration_seconds": 90,
    },
    "PULM_COPD_ENERGY_CONSERV_001": {
        "exercise_id": "PULM_COPD_ENERGY_CONSERV_001",
        "video_url": f"{VIDEO_BASE_URL}/pulmonary/copd/energy_conserv_001.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/pulmonary/copd/thumbs/energy_conserv_001.jpg",
        "duration_seconds": 90,
    },
    "PULM_COPD_FLEX_STRETCH_001": {
        "exercise_id": "PULM_COPD_FLEX_STRETCH_001",
        "video_url": f"{VIDEO_BASE_URL}/pulmonary/copd/flex_stretch_001.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/pulmonary/copd/thumbs/flex_stretch_001.jpg",
        "duration_seconds": 90,
    },
    "PULM_COPD_INTERVAL_001": {
        "exercise_id": "PULM_COPD_INTERVAL_001",
        "video_url": f"{VIDEO_BASE_URL}/pulmonary/copd/interval_001.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/pulmonary/copd/thumbs/interval_001.jpg",
        "duration_seconds": 90,
    },
    "PULM_COPD_LE_RESISTANCE_001": {
        "exercise_id": "PULM_COPD_LE_RESISTANCE_001",
        "video_url": f"{VIDEO_BASE_URL}/pulmonary/copd/le_resistance_001.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/pulmonary/copd/thumbs/le_resistance_001.jpg",
        "duration_seconds": 90,
    },
    "PULM_COPD_SIT_STAND_001": {
        "exercise_id": "PULM_COPD_SIT_STAND_001",
        "video_url": f"{VIDEO_BASE_URL}/pulmonary/copd/sit_stand_001.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/pulmonary/copd/thumbs/sit_stand_001.jpg",
        "duration_seconds": 90,
    },
    "PULM_COPD_STEP_UP_001": {
        "exercise_id": "PULM_COPD_STEP_UP_001",
        "video_url": f"{VIDEO_BASE_URL}/pulmonary/copd/step_up_001.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/pulmonary/copd/thumbs/step_up_001.jpg",
        "duration_seconds": 90,
    },
    "PULM_COPD_UE_ERGOMETER_001": {
        "exercise_id": "PULM_COPD_UE_ERGOMETER_001",
        "video_url": f"{VIDEO_BASE_URL}/pulmonary/copd/ue_ergometer_001.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/pulmonary/copd/thumbs/ue_ergometer_001.jpg",
        "duration_seconds": 90,
    },
    "PULM_COPD_UE_RESISTANCE_001": {
        "exercise_id": "PULM_COPD_UE_RESISTANCE_001",
        "video_url": f"{VIDEO_BASE_URL}/pulmonary/copd/ue_resistance_001.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/pulmonary/copd/thumbs/ue_resistance_001.jpg",
        "duration_seconds": 90,
    },
    "PULM_COPD_WALK_ENDURANCE_001": {
        "exercise_id": "PULM_COPD_WALK_ENDURANCE_001",
        "video_url": f"{VIDEO_BASE_URL}/pulmonary/copd/walk_endurance_001.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/pulmonary/copd/thumbs/walk_endurance_001.jpg",
        "duration_seconds": 90,
    },
    "PULM_COVID_FUNCTIONAL_001": {
        "exercise_id": "PULM_COVID_FUNCTIONAL_001",
        "video_url": f"{VIDEO_BASE_URL}/pulmonary/covid/functional_001.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/pulmonary/covid/thumbs/functional_001.jpg",
        "duration_seconds": 90,
    },
    "PULM_COVID_GENTLE_YOGA_001": {
        "exercise_id": "PULM_COVID_GENTLE_YOGA_001",
        "video_url": f"{VIDEO_BASE_URL}/pulmonary/covid/gentle_yoga_001.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/pulmonary/covid/thumbs/gentle_yoga_001.jpg",
        "duration_seconds": 90,
    },
    "PULM_COVID_GRADED_WALK_001": {
        "exercise_id": "PULM_COVID_GRADED_WALK_001",
        "video_url": f"{VIDEO_BASE_URL}/pulmonary/covid/graded_walk_001.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/pulmonary/covid/thumbs/graded_walk_001.jpg",
        "duration_seconds": 90,
    },
    "PULM_COVID_OLFACTORY_001": {
        "exercise_id": "PULM_COVID_OLFACTORY_001",
        "video_url": f"{VIDEO_BASE_URL}/pulmonary/covid/olfactory_001.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/pulmonary/covid/thumbs/olfactory_001.jpg",
        "duration_seconds": 90,
    },
    "PULM_COVID_PRONE_POSITION_001": {
        "exercise_id": "PULM_COVID_PRONE_POSITION_001",
        "video_url": f"{VIDEO_BASE_URL}/pulmonary/covid/prone_position_001.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/pulmonary/covid/thumbs/prone_position_001.jpg",
        "duration_seconds": 90,
    },
    "PULM_COVID_RESISTANCE_001": {
        "exercise_id": "PULM_COVID_RESISTANCE_001",
        "video_url": f"{VIDEO_BASE_URL}/pulmonary/covid/resistance_001.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/pulmonary/covid/thumbs/resistance_001.jpg",
        "duration_seconds": 90,
    },
    "PULM_EMT_001": {
        "exercise_id": "PULM_EMT_001",
        "video_url": f"{VIDEO_BASE_URL}/pulmonary/emt/001.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/pulmonary/emt/thumbs/001.jpg",
        "duration_seconds": 90,
    },
    "PULM_ICU_BED_MOBILITY_001": {
        "exercise_id": "PULM_ICU_BED_MOBILITY_001",
        "video_url": f"{VIDEO_BASE_URL}/pulmonary/icu/bed_mobility_001.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/pulmonary/icu/thumbs/bed_mobility_001.jpg",
        "duration_seconds": 90,
    },
    "PULM_ICU_EDGE_SIT_001": {
        "exercise_id": "PULM_ICU_EDGE_SIT_001",
        "video_url": f"{VIDEO_BASE_URL}/pulmonary/icu/edge_sit_001.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/pulmonary/icu/thumbs/edge_sit_001.jpg",
        "duration_seconds": 90,
    },
    "PULM_ILD_INTERVAL_001": {
        "exercise_id": "PULM_ILD_INTERVAL_001",
        "video_url": f"{VIDEO_BASE_URL}/pulmonary/ild/interval_001.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/pulmonary/ild/thumbs/interval_001.jpg",
        "duration_seconds": 90,
    },
    "PULM_ILD_RESISTANCE_001": {
        "exercise_id": "PULM_ILD_RESISTANCE_001",
        "video_url": f"{VIDEO_BASE_URL}/pulmonary/ild/resistance_001.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/pulmonary/ild/thumbs/resistance_001.jpg",
        "duration_seconds": 90,
    },
    "PULM_ILD_WALK_001": {
        "exercise_id": "PULM_ILD_WALK_001",
        "video_url": f"{VIDEO_BASE_URL}/pulmonary/ild/walk_001.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/pulmonary/ild/thumbs/walk_001.jpg",
        "duration_seconds": 90,
    },
    "PULM_IMT_TAPERED_FLOW_001": {
        "exercise_id": "PULM_IMT_TAPERED_FLOW_001",
        "video_url": f"{VIDEO_BASE_URL}/pulmonary/imt/tapered_flow_001.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/pulmonary/imt/thumbs/tapered_flow_001.jpg",
        "duration_seconds": 90,
    },
    "PULM_IMT_THRESHOLD_001": {
        "exercise_id": "PULM_IMT_THRESHOLD_001",
        "video_url": f"{VIDEO_BASE_URL}/pulmonary/imt/threshold_001.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/pulmonary/imt/thumbs/threshold_001.jpg",
        "duration_seconds": 90,
    },
    "PULM_LUNG_SURG_POSTOP_001": {
        "exercise_id": "PULM_LUNG_SURG_POSTOP_001",
        "video_url": f"{VIDEO_BASE_URL}/pulmonary/lung/surg_postop_001.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/pulmonary/lung/thumbs/surg_postop_001.jpg",
        "duration_seconds": 90,
    },
    "PULM_LUNG_SURG_PREHAB_001": {
        "exercise_id": "PULM_LUNG_SURG_PREHAB_001",
        "video_url": f"{VIDEO_BASE_URL}/pulmonary/lung/surg_prehab_001.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/pulmonary/lung/thumbs/surg_prehab_001.jpg",
        "duration_seconds": 90,
    },
    "PULM_SINGING_EXERCISE_001": {
        "exercise_id": "PULM_SINGING_EXERCISE_001",
        "video_url": f"{VIDEO_BASE_URL}/pulmonary/singing/exercise_001.mp4",
        "thumbnail_url": f"{VIDEO_BASE_URL}/pulmonary/singing/thumbs/exercise_001.jpg",
        "duration_seconds": 90,
    },
}


def get_pulmonary_video(exercise_id: str) -> dict:
    """Get video info for a pulmonary exercise."""
    return PULMONARY_VIDEO_REGISTRY.get(exercise_id, {})


def get_all_pulmonary_video_ids() -> list:
    """Get all exercise IDs with video mappings."""
    return list(PULMONARY_VIDEO_REGISTRY.keys())
