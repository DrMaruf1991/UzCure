"""
Video Registry - Aggregator
============================
Pure aggregator: imports video data from registries/ and merges into FULL_VIDEO_REGISTRY.
All video data lives in registries/{specialty}_video_registry.py

Version: 4.1.0 - All 14 specialties with placeholder URLs
"""

from typing import Dict, List, Optional, Any

try:
    from app.services.registries.burns_video_registry import BURNS_VIDEO_REGISTRY
except ImportError:
    BURNS_VIDEO_REGISTRY = {}

try:
    from app.services.registries.cardiac_video_registry import CARDIAC_VIDEO_REGISTRY
except ImportError:
    CARDIAC_VIDEO_REGISTRY = {}

try:
    from app.services.registries.chronic_pain_video_registry import CHRONIC_PAIN_VIDEO_REGISTRY
except ImportError:
    CHRONIC_PAIN_VIDEO_REGISTRY = {}

try:
    from app.services.registries.geriatric_video_registry import GERIATRIC_VIDEO_REGISTRY
except ImportError:
    GERIATRIC_VIDEO_REGISTRY = {}

try:
    from app.services.registries.msk_video_registry import MSK_VIDEO_REGISTRY
except ImportError:
    MSK_VIDEO_REGISTRY = {}

try:
    from app.services.registries.neuro_video_registry import NEURO_VIDEO_REGISTRY
except ImportError:
    NEURO_VIDEO_REGISTRY = {}

try:
    from app.services.registries.occupational_video_registry import OCCUPATIONAL_VIDEO_REGISTRY
except ImportError:
    OCCUPATIONAL_VIDEO_REGISTRY = {}

try:
    from app.services.registries.oncology_video_registry import ONCOLOGY_VIDEO_REGISTRY
except ImportError:
    ONCOLOGY_VIDEO_REGISTRY = {}

try:
    from app.services.registries.pediatric_video_registry import PEDIATRIC_VIDEO_REGISTRY
except ImportError:
    PEDIATRIC_VIDEO_REGISTRY = {}

try:
    from app.services.registries.pulmonary_video_registry import PULMONARY_VIDEO_REGISTRY
except ImportError:
    PULMONARY_VIDEO_REGISTRY = {}

try:
    from app.services.registries.rheumatology_video_registry import RHEUMATOLOGY_VIDEO_REGISTRY
except ImportError:
    RHEUMATOLOGY_VIDEO_REGISTRY = {}

try:
    from app.services.registries.sports_video_registry import SPORTS_VIDEO_REGISTRY
except ImportError:
    SPORTS_VIDEO_REGISTRY = {}

try:
    from app.services.registries.vestibular_video_registry import VESTIBULAR_VIDEO_REGISTRY
except ImportError:
    VESTIBULAR_VIDEO_REGISTRY = {}

try:
    from app.services.registries.womens_health_video_registry import WOMENS_HEALTH_VIDEO_REGISTRY
except ImportError:
    WOMENS_HEALTH_VIDEO_REGISTRY = {}


# ============================================================================
# FULL VIDEO REGISTRY - Merged from all specialty video registries
# ============================================================================

FULL_VIDEO_REGISTRY: Dict[str, Dict[str, Any]] = {
    **BURNS_VIDEO_REGISTRY,
    **CARDIAC_VIDEO_REGISTRY,
    **CHRONIC_PAIN_VIDEO_REGISTRY,
    **GERIATRIC_VIDEO_REGISTRY,
    **MSK_VIDEO_REGISTRY,
    **NEURO_VIDEO_REGISTRY,
    **OCCUPATIONAL_VIDEO_REGISTRY,
    **ONCOLOGY_VIDEO_REGISTRY,
    **PEDIATRIC_VIDEO_REGISTRY,
    **PULMONARY_VIDEO_REGISTRY,
    **RHEUMATOLOGY_VIDEO_REGISTRY,
    **SPORTS_VIDEO_REGISTRY,
    **VESTIBULAR_VIDEO_REGISTRY,
    **WOMENS_HEALTH_VIDEO_REGISTRY,
}

# Legacy alias
VIDEO_REGISTRY = FULL_VIDEO_REGISTRY


# ============================================================================
# HELPER FUNCTIONS
# ============================================================================


def videos_available() -> bool:
    """True only when a real video host is configured.

    THE SINGLE GATE. Every entry in FULL_VIDEO_REGISTRY is a PLACEHOLDER: the URLs
    are built from ``settings.VIDEO_BASE_URL`` and the underlying files do not exist
    yet. While no host is configured, claiming these videos exist is worse than
    having none — a doctor building a plan is told "video available" and the patient
    gets a dead link. So every accessor below withholds URLs until a host is set.

    Read at CALL time, not import time, so tests can monkeypatch it.

    To turn videos on: host the files against the paths the registries already
    define, then set VIDEO_BASE_URL to that host. Nothing else changes.

    IMPORT-TIME TRAP, know this before debugging a "wrong URL" report: the registry
    modules bake their URLs with ``f"{VIDEO_BASE_URL}/..."`` AT IMPORT. VIDEO_BASE_URL
    must therefore be present in the ENVIRONMENT before the process starts — which is
    how App Service supplies it, so the real rollout is fine. But mutating
    ``settings.VIDEO_BASE_URL`` at runtime does NOT rebuild those f-strings: the
    entries keep whatever base was in effect at import, so an empty base leaves
    RELATIVE paths like ``/burns/aerobic/001.mp4``. This gate is what stops those
    half-formed values escaping — when no host is configured nothing is emitted at
    all, so the relative-path state is never observable to a caller.
    """
    from app.core.config import settings

    return bool((settings.VIDEO_BASE_URL or "").strip())


def get_video_by_exercise_id(exercise_id: str) -> Optional[Dict[str, Any]]:
    """Get video for an exercise by exercise_id. None while no host is configured."""
    if not videos_available():
        return None
    return FULL_VIDEO_REGISTRY.get(exercise_id)


def has_video(exercise_id: str) -> bool:
    """Whether a PLAYABLE video exists for this exercise.

    Deliberately not ``exercise_id in FULL_VIDEO_REGISTRY``: registry membership
    means "a video is planned for this exercise", which is not the same claim.
    """
    return get_video_by_exercise_id(exercise_id) is not None


def get_all_videos_for_exercise(exercise_id: str) -> List[Dict[str, Any]]:
    """Get ALL videos for an exercise."""
    video = get_video_by_exercise_id(exercise_id)
    return [video] if video else []


def get_video_url(exercise_id: str) -> Optional[str]:
    """Get just the video URL."""
    video = get_video_by_exercise_id(exercise_id)
    return video.get("video_url") if video else None


def get_video_thumbnail(exercise_id: str) -> Optional[str]:
    """Get just the thumbnail URL."""
    video = get_video_by_exercise_id(exercise_id)
    return video.get("thumbnail_url") if video else None


def get_video_coverage_stats() -> Dict[str, Any]:
    """Get stats about video coverage."""
    from app.services.registry_compat import get_all_full_exercise_ids

    all_exercise_ids = get_all_full_exercise_ids()
    total_exercises = len(all_exercise_ids)

    # With no host configured NOTHING is playable, so coverage is 0 and every
    # exercise is "missing" — reporting 947 videos that cannot be played is the
    # misreporting this gate exists to stop. `videos_planned` keeps the registry
    # count visible so the manifest is not lost from the stats.
    available = videos_available()
    total_videos = len(FULL_VIDEO_REGISTRY) if available else 0

    if available:
        missing = [ex_id for ex_id in all_exercise_ids if ex_id not in FULL_VIDEO_REGISTRY]
    else:
        missing = list(all_exercise_ids)

    # "exercises with a video" = the exercise universe minus those with none.
    # (The previous formula subtracted the miss-count from the *video* count,
    # two unrelated quantities, yielding a negative coverage.)
    exercises_with_video = total_exercises - len(missing)

    return {
        "total_exercises": total_exercises,
        "total_videos": total_videos,
        "exercises_with_video": exercises_with_video,
        "coverage_percent": round(exercises_with_video / total_exercises * 100, 1)
        if total_exercises > 0
        else 0,
        "missing_videos": missing,
        # Honest reporting of the two distinct quantities: what is PLAYABLE now
        # (above) vs what the registries have MAPPED for a future host (below).
        "videos_planned": len(FULL_VIDEO_REGISTRY),
        "video_host_configured": available,
    }


def link_videos_to_plan(exercise_ids: List[str]) -> List[Dict[str, Any]]:
    """Link videos to a list of exercise_ids from a plan."""
    results = []
    for ex_id in exercise_ids:
        video = get_video_by_exercise_id(ex_id)
        results.append(
            {
                "exercise_id": ex_id,
                "has_video": video is not None,
                "video_url": video.get("video_url") if video else None,
                "thumbnail_url": video.get("thumbnail_url") if video else None,
            }
        )
    return results
