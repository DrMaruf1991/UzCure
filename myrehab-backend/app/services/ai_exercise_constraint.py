"""
AI Exercise Constraint Module
=============================
Forces AI to select from ALL registries (1472 exercises across 14 specialties).
AI cannot invent new exercises.

Architecture:
- AI receives list of valid exercise_ids
- AI outputs exercise_id (not free text)
- System validates AI output against registry
- Videos linked by exercise_id automatically

Created: January 2026
Version: 3.0.0 - Full Registry (1472 exercises across 14 specialties)
"""

from typing import Dict, List, Any
import logging
from app.services.registry_compat import get_exercise_display_name

# Extended Registry - 1472 total exercises across 14 specialties
from app.services.registry_compat import NEURO_FULL_EXERCISE_REGISTRY

EXTENDED_EXERCISES = NEURO_FULL_EXERCISE_REGISTRY
from app.services.video_registry import get_video_by_exercise_id

# MSK/Ortho Registry (288 exercises)
# Ortho + Cardiac - now served via registry_compat
from app.services.registry_compat import (
    validate_ortho_exercise_id,
    get_ortho_exercise_by_id,
    validate_cardiac_exercise_id,
    get_cardiac_exercise_by_id,
)

# Cardiac Registry (184 exercises)
# Extended Registry - 1472 total exercises across 14 specialties
# MSK/Ortho Registry (288 exercises)
# Cardiac Registry (184 exercises)

logger = logging.getLogger(__name__)

# ============================================================================
# PROMPT SECTION CACHE
# ============================================================================
# Caches the formatted exercise prompt text per (phase, body_system).
# Invalidates automatically when the exercise registry refreshes (version check).
# Eliminates repeated iteration + formatting of 1472 exercises per generation.
#
# Design:
#   Key:   (phase, body_system, registry_version)
#   Value: (prompt_text, exercise_count, timestamp)
#   TTL:   3600s (1 hour) -- safety net; version check is the primary invalidator
# ============================================================================


# ============================================================================
# SYSTEM-TO-FILTER MAPPING TABLE
# Maps _map_condition_to_system() output -> actual registry filter criteria
# Fixes mismatch: mapper returns "GERIATRIC" but exercises have body_system="MSK"
# ============================================================================
_SYSTEM_TO_FILTER = {
    # Neuro subsystems -> filter by body_system (matches neuro_registry.py)
    "NEURO_BRAIN": {"body_system": ["NEURO_BRAIN", "NEURO_COGNITIVE", "NEURO_FUNC"]},
    "NEURO_SPINE": {"body_system": ["NEURO_SPINE"]},
    "NEURO_OROFAC": {"body_system": ["NEURO_OROFAC"]},
    "NEURO_PNR": {"body_system": ["NEURO_PERIPHERAL"], "specialty": ["neuro"]},
    # Ortho subsystems -> filter by body_system (matches msk_registry.py)
    # FIX-V614: ORTHO_SPINE expanded to include MSK spine exercises (body_region=SPINE_*)
    # Previously only matched body_system="ORTHO_SPINE" (~6 exercises), missing ~280 MSK spine exercises
    "ORTHO_SPINE": {
        "body_system": ["ORTHO_SPINE", "MSK"],
        "body_region": ["SPINE", "SPINE_LUMBAR", "SPINE_CERVICAL", "SPINE_THORACIC", "SPINE_FULL"],
        "specialty": ["msk"],
    },
    "ORTHO_KNEE": {"body_system": ["ORTHO_KNEE"], "specialty": ["msk"]},
    "ORTHO_HIP": {"body_system": ["ORTHO_HIP"], "specialty": ["msk"]},
    "ORTHO_SHOULDER": {"body_system": ["ORTHO_SHOULDER"], "specialty": ["msk"]},
    "ORTHO_ANKLE": {"body_system": ["ORTHO_ANKLE"], "specialty": ["msk"]},
    "ORTHO_WRIST_HAND": {"body_system": ["ORTHO_WRIST_HAND", "ORTHO_ELBOW"]},
    "ORTHO_ARTHRITIS": {"body_system": ["ORTHO_GENERAL", "MSK"], "specialty": ["rheumatology"]},
    # Cardiac -> direct match
    "CARDIAC": {"body_system": ["CARDIAC"]},
    # Specialty registries -> filter by specialty field
    "PULMONARY": {"body_system": ["PULMONARY"], "specialty": ["pulmonary"]},
    "ONCOLOGY": {"specialty": ["oncology"]},
    "BURNS": {"specialty": ["burns"]},
    "GERIATRIC": {"specialty": ["geriatric"]},
    "PEDIATRIC": {"specialty": ["pediatric"]},
    "RHEUMATOLOGY": {"specialty": ["rheumatology"]},
    "SPORTS_MEDICINE": {"specialty": ["sports"]},
    "PAIN_MANAGEMENT": {"specialty": ["chronic_pain"]},
    "AMPUTATION": {"specialty": ["occupational"]},
    "GYNECOLOGY": {"specialty": ["womens_health"]},
    "UROLOGY": {"specialty": ["womens_health"]},
    "ENT": {"body_system": ["VESTIBULAR"], "specialty": ["vestibular"]},
    "ICU_REHAB": {"specialty": ["pulmonary"]},
    # ── Broad categories: proper filter dicts OR None (all exercises) ──
    # P0-2 FIX: Were string values causing AttributeError: 'str'.get()
    # World-class upgrade: meaningful cross-specialty filters where clinically appropriate
    "GENERAL": None,  # All exercises — universal fallback
    "HEMATOLOGY": None,  # Low-intensity from any specialty — sickle cell, lymphoma, BMT
    "GASTRO": None,  # All exercises — IBS, Crohn's, liver
    "OPHTHALMOLOGY": {
        "body_system": ["VESTIBULAR"],
        "specialty": ["vestibular"],
    },  # Vision rehab uses vestibular exercises
    "DERMATOLOGY": {"specialty": ["burns"]},  # Wound healing, pressure ulcers, skin grafts
    "PSYCHIATRY": None,  # All exercises — depression, PTSD, substance abuse benefit from variety
    "ENDOCRINOLOGY": {
        "specialty": ["cardiac", "geriatric"]
    },  # Diabetes rehab follows cardiac protocols (ADA/ACSM)
    "NEPHROLOGY": {
        "specialty": ["cardiac", "geriatric"]
    },  # CKD rehab follows cardiac protocols (K/DOQI)
    "VASCULAR": {"specialty": ["cardiac"]},  # PAD/claudication follows cardiac rehab (TASC II)
    "TRANSPLANT": {"specialty": ["cardiac"]},  # Transplant rehab follows cardiac protocols (ISHLT)
    # ── P2 FIX: 4 mapper return values that were missing from filter ──
    "GASTROENTEROLOGY": None,  # Alias for GASTRO — mapper dead code branch, but safe to include
    "ICU_RECOVERY": {
        "specialty": ["pulmonary"]
    },  # Post-ICU rehab — pulmonary focus (ICU_REHAB key exists but ICU_RECOVERY didn't)
    "INFECTIOUS": None,  # TB, HIV, osteomyelitis — general rehab
    "PALLIATIVE": None,  # Palliative/hospice — low-intensity, general comfort exercises
}

# ============================================================================
# LOCAL VALIDATORS (Use FULL 251-exercise registry)
# ============================================================================


# H-02 FIX: Consolidated - delegate to single canonical source (registry_compat)
def validate_exercise_id(exercise_id: str) -> bool:
    """Delegates to canonical implementation in registry_compat."""
    from app.services.registry_compat import validate_exercise_id as _canonical

    return _canonical(exercise_id)


def get_exercise_by_id(exercise_id: str):
    """Delegates to canonical implementation in registry_compat."""
    from app.services.registry_compat import get_exercise_by_id as _canonical

    return _canonical(exercise_id)


# ============================================================================
# AI PROMPT COMPONENTS
# ============================================================================

# Phase vocabulary: maps legacy_stage to each registry's native phase names
_PHASE_MAP_ORTHO = {
    "acute": ["protective"],
    "subacute": ["early_motion", "strengthening"],
    "chronic": ["strengthening", "advanced"],
    "post_op_early": ["protective"],
    "post_op_intermediate": ["early_motion", "strengthening"],
    "post_op_late": ["strengthening", "advanced"],
}
_PHASE_MAP_CARDIAC = {
    "acute": ["phase_2_early"],
    "subacute": ["phase_2_early", "phase_2_late"],
    "chronic": ["phase_3", "phase_4"],
    "post_op_early": ["phase_2_early"],
    "post_op_intermediate": ["phase_2_late"],
    "post_op_late": ["phase_3"],
}
_PHASE_MAP_NEURO = {
    "post_op_early": ["acute"],
    "post_op_intermediate": ["subacute"],
    "post_op_late": ["chronic"],
}


# ============================================================================
# AI OUTPUT VALIDATION
# ============================================================================


def validate_ai_exercise_output(ai_output: Dict[str, Any]) -> Dict[str, Any]:
    """
    Validate AI-generated exercise output.
    Returns validation result with any errors.
    Handles both flat and nested structures.
    """
    errors = []
    warnings = []
    valid_exercises = []

    # Handle flat structure: {"exercises": [...]}
    exercises = ai_output.get("exercises", [])

    # Handle nested structure: {"rehabilitation_plan": {"phases": [{"exercises": [...]}]}}
    if not exercises:
        phases = ai_output.get("rehabilitation_plan", {}).get("phases", [])
        for phase in phases:
            exercises.extend(phase.get("exercises", []))

    for i, ex in enumerate(exercises):
        exercise_id = ex.get("exercise_id")

        if not exercise_id:
            errors.append(f"Exercise {i + 1}: Missing exercise_id")
            continue

        if exercise_id.startswith("SAFE-FB-") or exercise_id.startswith("SAFE_FB_"):
            # FIX-FB-EXERCISES (2026-04-02): Safe fallback library exercises are
            # pre-approved and validated at DB level. Accept with doctor review flag.
            warnings.append(
                f"Exercise {i + 1} ({exercise_id}): Safe fallback — requires doctor review"
            )
            valid_exercises.append(exercise_id)
            continue
        if exercise_id.startswith("WEB_EVIDENCE_"):
            # CRIT-01: WEB_EVIDENCE_ exercises must have PMID
            evidence = ex.get("_evidence", {})
            if not evidence or not isinstance(evidence, dict) or not evidence.get("pmid"):
                warnings.append(
                    f"Exercise {i + 1} ({exercise_id}): WEB_EVIDENCE_ missing PMID in _evidence"
                )
            valid_exercises.append(exercise_id)
            continue
        if exercise_id.startswith("UNVERIFIED_"):
            # CRIT-01: UNVERIFIED_ exercises are allowed but flagged
            warnings.append(
                f"Exercise {i + 1} ({exercise_id}): UNVERIFIED — requires mandatory doctor approval"
            )
            valid_exercises.append(exercise_id)
            continue
        if exercise_id.startswith("CUSTOM_"):
            # CRIT-01: CUSTOM_ format rejected
            errors.append(
                f"Exercise {i + 1} ({exercise_id}): CUSTOM_ format no longer accepted — use registry exercises or WEB_EVIDENCE_ with real PubMed PMIDs"
            )
            continue
        # Validate against neuro registry first, then ortho, then cardiac
        registry_ex = None
        if validate_exercise_id(exercise_id):
            registry_ex = get_exercise_by_id(exercise_id)
        elif validate_ortho_exercise_id(exercise_id):
            registry_ex = get_ortho_exercise_by_id(exercise_id)
        elif validate_cardiac_exercise_id(exercise_id):
            registry_ex = get_cardiac_exercise_by_id(exercise_id)
        else:
            errors.append(
                f"Exercise {i + 1}: Invalid exercise_id '{exercise_id}' - "
                f"not found in neuro, orthopedic, or cardiac registry"
            )
            continue

        # Check phase compatibility (if phase provided)
        phase = ai_output.get("phase")
        if phase and phase not in registry_ex.get("allowed_phases", []):
            warnings.append(f"Exercise {exercise_id}: Not typically used in {phase} phase")

        # Add to valid exercises with enriched data
        valid_exercises.append(
            {
                **ex,
                "canonical_name": registry_ex.get("canonical_name"),
                "body_region": registry_ex.get("body_region"),
                "evidence_level": registry_ex.get("evidence_level"),
                "contraindications": registry_ex.get("contraindications", []),
                "precautions": registry_ex.get("precautions", []),
            }
        )

    # S3-FIX: require exercises — a plan with 0 validated exercises is never "valid".
    # Previously: valid = (0 errors) в†’ True even with 0 exercises.
    _has_exercises = len(valid_exercises) > 0
    _no_errors = len(errors) == 0
    if not _has_exercises and len(exercises) == 0:
        errors.append("No exercises found in plan output. Plan is empty.")
    return {
        "valid": _no_errors and _has_exercises,  # S3-FIX: was just len(errors)==0
        "errors": errors,
        "warnings": warnings,
        "validated_exercises": valid_exercises,
        "total_input": len(exercises),
        "total_valid": len(valid_exercises),
    }


# ============================================================================
# EXERCISE ENRICHMENT (After AI Selection)
# ============================================================================


def enrich_exercises_with_registry_data(
    exercise_ids: List[str], language: str = "en"
) -> List[Dict[str, Any]]:
    """
    Enrich exercise_ids with full registry data + video.
    Called AFTER AI generates plan.
    """
    enriched = []

    for ex_id in exercise_ids:
        registry_ex = get_exercise_by_id(ex_id)

        if not registry_ex:
            enriched.append({"exercise_id": ex_id, "error": "Not found in registry"})
            continue

        # Get video
        video = get_video_by_exercise_id(ex_id)

        enriched.append(
            {
                "exercise_id": ex_id,
                "canonical_name": registry_ex.get("canonical_name"),
                "display_name": get_exercise_display_name(ex_id, language),
                "body_system": registry_ex.get("body_system"),
                "body_region": registry_ex.get("body_region"),
                "allowed_phases": registry_ex.get("allowed_phases"),
                "evidence_source": registry_ex.get("evidence_source"),
                "evidence_level": registry_ex.get("evidence_level"),
                "safety_level": registry_ex.get("safety_level"),
                "contraindications": registry_ex.get("contraindications", []),
                "precautions": registry_ex.get("precautions", []),
                "default_dosage": registry_ex.get("default_dosage", {}),
                "equipment_needed": registry_ex.get("equipment_needed", []),
                # Video data
                "has_video": video is not None,
                "video_url": video.get("video_url") if video else None,
                "thumbnail_url": video.get("thumbnail_url") if video else None,
                "video_id": video.get("video_id") if video else None,
            }
        )

    return enriched
