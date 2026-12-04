# Services module - v8.0 with Exercise Registry
#
# Plan generation moved to `app.features.plan_generation` (clean architecture).
# Legacy `claude_rehab_engine` wrappers removed; nothing external called them.

# Canonical Exercise Registry (see manifest)
# Updated to use unified registry (Feb 2026)
# REMOVED (B06): unified_registry_service is DEPRECATED. Use registry_compat.
# FIX-IMPORT (2026-04-27): import enums from types.py, not neuro_registry.py.
# neuro_registry.py is 500 KB / 7241 lines — loading it just for 4 enum names
# caused ~500 KB of dict literals to be parsed on every process startup.
from app.services.rehab.types import BodySystem, Phase, EvidenceLevel, SafetyLevel

# Backward compatibility functions
# _registry = get_registry_service()  # A7a: REMOVED - was undefined NameError


def get_all_exercise_ids():
    from app.services.registry_compat import get_unified_registry

    registry = get_unified_registry()
    return (
        list(registry.get_all_exercises().keys()) if hasattr(registry, "get_all_exercises") else []
    )


def validate_exercise_id(exercise_id: str) -> bool:
    """Delegates to canonical implementation in registry_compat (E01 fix)."""
    from app.services.registry_compat import validate_exercise_id as _canonical

    return _canonical(exercise_id)


def get_exercise_display_name(exercise_id, lang="en"):
    from app.services.registry_compat import get_unified_registry

    _reg = get_unified_registry()
    ex = _reg.get_exercise_by_id(exercise_id) if hasattr(_reg, "get_exercise_by_id") else None
    return ex.get("display_name", {}).get(lang, ex.get("canonical_name", "")) if ex else ""


def get_registry_stats():
    from app.services.registry_compat import get_unified_registry

    _reg = get_unified_registry()
    return _reg.get_registry_stats() if hasattr(_reg, "get_registry_stats") else {}


def get_exercises_by_phase(phase):
    from app.services.registry_compat import get_unified_registry

    all_ex = (
        get_unified_registry().get_all_exercises()
        if hasattr(get_unified_registry(), "get_all_exercises")
        else {}
    )
    return {k: v for k, v in all_ex.items() if phase in v.get("allowed_phases", [])}


def get_exercises_by_body_system(body_system):
    from app.services.registry_compat import get_unified_registry

    all_ex = (
        get_unified_registry().get_all_exercises()
        if hasattr(get_unified_registry(), "get_all_exercises")
        else {}
    )
    return {k: v for k, v in all_ex.items() if v.get("body_system") == body_system}


# Legacy compatibility
CANONICAL_EXERCISE_REGISTRY = {}  # A7a: lazy-loaded at runtime, not module-level (was NameError)
# Video Registry (linked by exercise_id)
try:
    from app.services.video_registry import (
        VIDEO_REGISTRY,
        get_video_by_exercise_id,
        get_all_videos_for_exercise,
        get_video_url,
        get_video_thumbnail,
        link_videos_to_plan,
        get_video_coverage_stats,
    )
except ImportError:
    pass

# AI Exercise Constraint
try:
    from app.services.ai_exercise_constraint import (
        validate_ai_exercise_output,
        enrich_exercises_with_registry_data,
    )
except ImportError:
    pass

# Exercise Linker (AI -> Registry -> Video)
try:
    from app.services.exercise_linker import (
        ExerciseLinker,
        link_plan_exercises,
        get_exercise_with_video,
        validate_plan_exercises,
    )
except ImportError:
    pass

# Legacy services (keep for backward compatibility)
try:
    from app.services.medication_constraints import (
        analyze_patient_constraints,
        get_exercise_contraindications,
    )
except ImportError:

    def analyze_patient_constraints(*a, **kw):
        return {}

    def get_exercise_contraindications(*a, **kw):
        return []


# Extended Exercise Registry v2.0 (Extended registry (see manifest))
try:
    from app.services.registry_compat import (
        EXTENDED_EXERCISES,
        NEURO_FULL_EXERCISE_REGISTRY,
        CONDITION_PRECAUTIONS,
        get_exercises_by_condition,
        get_condition_precautions,
        get_exercises_for_ai,
        get_full_registry_stats,
    )
except ImportError:
    pass

# Extended Video Registry v2.0 (Extended videos (see manifest))
try:
    from app.services.registries.neuro_video_registry import (
        NEURO_VIDEO_REGISTRY,
        get_extended_video,
        get_extended_video_stats,
    )
except ImportError:
    pass

# Full Video Registry (merged)
try:
    from app.services.registry_compat import (
        ORTHO_EXERCISE_REGISTRY,
        ORTHO_CONDITION_PRECAUTIONS,
        ACL_EXERCISES,
        TKA_EXERCISES,
        HIP_EXERCISES,
        SHOULDER_EXERCISES,
        ARTHRITIS_EXERCISES,
        ANKLE_EXERCISES,
        SPINE_EXERCISES,
        UPPER_EXTREMITY_EXERCISES,
        get_ortho_exercises_by_condition,
        get_ortho_exercises_by_phase,
        get_ortho_exercises_by_body_system,
        get_ortho_condition_precautions,
        get_ortho_registry_stats,
        validate_ortho_exercise_id,
        get_ortho_exercise_by_id,
    )
except ImportError:
    pass

# Orthopedic Video Registry (videos sourced from DB cache)
try:
    from app.services.registries.msk_video_registry import (
        MSK_VIDEO_REGISTRY,
        get_ortho_video_by_exercise_id,
        get_ortho_video_stats,
    )
except ImportError:
    MSK_VIDEO_REGISTRY = {}

    def get_ortho_video_by_exercise_id(*a, **kw):
        return None

    def get_ortho_video_stats(*a, **kw):
        return {}


# ============================================================================
# CARDIAC EXERCISE REGISTRY (184 exercises for cardiac rehabilitation)
# ============================================================================
try:
    from app.services.registry_compat import (
        CARDIAC_EXERCISE_REGISTRY,
        CARDIAC_CONDITION_PRECAUTIONS,
        STERNOTOMY_EXERCISES,
        PAD_EXERCISES,
        get_cardiac_exercises_by_condition,
        get_cardiac_exercises_by_phase,
        get_cardiac_exercises_by_category,
        get_cardiac_exercises_by_risk_level,
        get_cardiac_condition_precautions,
        get_cardiac_registry_stats,
        validate_cardiac_exercise_id,
        get_cardiac_exercise_by_id,
        get_safe_exercises_post_sternotomy,
        get_exercises_for_cardiac_ai,
    )
except ImportError:
    pass

# Cardiac Video Registry v1.0
try:
    from app.services.registries.cardiac_video_registry import (
        CARDIAC_VIDEO_REGISTRY,
        get_cardiac_video_by_exercise_id,
        get_cardiac_video_stats,
    )
except ImportError:
    CARDIAC_VIDEO_REGISTRY = {}

    def get_cardiac_video_by_exercise_id(*a, **kw):
        return None

    def get_cardiac_video_stats(*a, **kw):
        return {}
