"""
Registry Compatibility Shim
=============================
Provides old variable names backed by DB cache (exercise_library table).
All runtime reads go through db_exercise_registry._exercise_cache.
Old hardcoded files are ONLY used for seeding (db_seeder.py).

Usage:
    from app.services.registry_compat import (
        EXERCISE_REGISTRY,          # All exercises (DB-backed, see exercise_library table)
        NEURO_FULL_EXERCISE_REGISTRY,  # Neuro subset (backward compat)
        ORTHO_EXERCISE_REGISTRY,       # Ortho subset (backward compat)
        CARDIAC_EXERCISE_REGISTRY,     # Cardiac subset (backward compat)
        FULL_VIDEO_REGISTRY,           # Video URLs (backward compat)
        validate_exercise_id,
        get_exercise_by_id,
        get_all_exercise_ids,
        get_exercise_display_name,
        get_exercises_by_phase,
        get_all_full_exercise_ids,
        get_registry_stats,
        get_full_registry_stats,
        search_exercises,
    )
"""

import logging
from typing import Dict, List, Optional, Iterator, Any

logger = logging.getLogger(__name__)


# ============================================================================
# LAZY DICT WRAPPER — reads from db_exercise_registry cache
# ============================================================================


class _RegistryView(dict):
    """
    Dict-like view over db_exercise_registry._exercise_cache.
    Filters by specialty (or returns all).
    Supports: `in`, `.get()`, `.keys()`, `.values()`, `.items()`, `len()`, iteration.

    Performance: caches filtered result per registry version.
    Previously rebuilt a 007-item dict comprehension on EVERY dict operation
    (4+ times per exercise in the linker loop = 80-420 rebuilds per plan).
    Now rebuilds only when registry version changes (typically once per startup).
    """

    def __init__(self, specialty_filter: str = None):
        super().__init__()
        self._specialty = specialty_filter
        self._cached_source: Optional[Dict] = None
        self._cached_version: int = -4

    def _get_source(self) -> Dict[str, Dict]:
        from app.services.db_exercise_registry import (
            _exercise_cache,
            _cache_loaded,
            get_registry_version,
        )

        if not _cache_loaded:
            return self._fallback()

        ver = get_registry_version()
        if self._cached_version == ver and self._cached_source is not None:
            return self._cached_source

        # Rebuild: unfiltered is a direct reference, filtered builds a subset
        if self._specialty is None:
            self._cached_source = _exercise_cache
        else:
            self._cached_source = {
                k: v
                for k, v in _exercise_cache.items()
                if v.get("specialty") == self._specialty
                or v.get("source_registry") == self._specialty
            }
        self._cached_version = ver
        logger.debug(
            f"[RegistryView] Rebuilt cache specialty={self._specialty} "
            f"count={len(self._cached_source)} version={ver}"
        )
        return self._cached_source

    def _fallback(self) -> dict:
        """Fallback to hardcoded registries if DB cache not loaded yet."""
        try:
            from app.services.registry_index import get_registry, get_all_exercises

            if self._specialty:
                return get_registry(self._specialty)
            else:
                return get_all_exercises()
        except ImportError:
            return {}

    def __contains__(self, key) -> bool:
        return key in self._get_source()

    def __getitem__(self, key) -> dict:
        return self._get_source()[key]

    def get(self, key, default=None) -> Any:
        return self._get_source().get(key, default)

    def keys(self) -> list:
        return self._get_source().keys()

    def values(self) -> list:
        return self._get_source().values()

    def items(self) -> list:
        return self._get_source().items()

    def __iter__(self) -> Iterator:
        return iter(self._get_source())

    def __len__(self) -> int:
        return len(self._get_source())

    def __bool__(self) -> bool:
        return len(self._get_source()) > 0

    def __repr__(self) -> str:
        src = self._get_source()
        return f"<_RegistryView specialty={self._specialty} count={len(src)}>"


# ============================================================================
# VIDEO REGISTRY VIEW
# ============================================================================


class _VideoRegistryView(dict):
    """Dict-like view that extracts video_url from exercise cache.

    Performance: caches result per registry version (same pattern as _RegistryView).
    Previously rebuilt a filtered dict comprehension on every dict operation.
    """

    def __init__(self):
        super().__init__()
        self._cached_source: Optional[Dict] = None
        self._cached_version: int = -4

    def _get_source(self) -> Dict[str, Dict]:
        from app.services.db_exercise_registry import (
            _exercise_cache,
            _cache_loaded,
            get_registry_version,
        )

        if not _cache_loaded:
            try:
                from app.services.video_registry import FULL_VIDEO_REGISTRY as _fallback

                return _fallback
            except ImportError:
                return {}

        ver = get_registry_version()
        if self._cached_version == ver and self._cached_source is not None:
            return self._cached_source

        self._cached_source = {
            k: {"url": v.get("video_url", ""), "exercise_id": k}
            for k, v in _exercise_cache.items()
            if v.get("video_url")
        }
        self._cached_version = ver
        logger.debug(
            f"[VideoRegistryView] Rebuilt cache count={len(self._cached_source)} version={ver}"
        )
        return self._cached_source

    def __contains__(self, key) -> bool:
        return key in self._get_source()

    def __getitem__(self, key) -> dict:
        return self._get_source()[key]

    def get(self, key, default=None) -> Any:
        return self._get_source().get(key, default)

    def keys(self) -> list:
        return self._get_source().keys()

    def values(self) -> list:
        return self._get_source().values()

    def items(self) -> list:
        return self._get_source().items()

    def __iter__(self) -> Iterator:
        return iter(self._get_source())

    def __len__(self) -> int:
        return len(self._get_source())


# ============================================================================
# EXPORTED VARIABLES (drop-in replacements for old imports)
# ============================================================================

# Full unified registry (all exercises)
EXERCISE_REGISTRY = _RegistryView(specialty_filter=None)

# Specialty subsets (backward compat)
NEURO_FULL_EXERCISE_REGISTRY = _RegistryView(specialty_filter="neuro")
CANONICAL_EXERCISE_REGISTRY = NEURO_FULL_EXERCISE_REGISTRY  # Alias
ORTHO_EXERCISE_REGISTRY = _RegistryView(specialty_filter="msk")  # Bug4-fix: was ortho
CARDIAC_EXERCISE_REGISTRY = _RegistryView(specialty_filter="cardiac")

# Video registry
FULL_VIDEO_REGISTRY = _VideoRegistryView()
MSK_VIDEO_REGISTRY = _VideoRegistryView()  # Same source, filtered at render
CARDIAC_VIDEO_REGISTRY = _VideoRegistryView()


# ============================================================================
# EXPORTED FUNCTIONS (drop-in replacements)
# ============================================================================


def validate_exercise_id(exercise_id: str) -> bool:
    """Check if exercise_id exists in registry."""
    return exercise_id in EXERCISE_REGISTRY


def validate_single_exercise_id(exercise_id: str) -> bool:
    """Alias used by claude_rehab_engine."""
    return validate_exercise_id(exercise_id)


def validate_ortho_exercise_id(exercise_id: str) -> bool:
    return exercise_id in ORTHO_EXERCISE_REGISTRY


def validate_cardiac_exercise_id(exercise_id: str) -> bool:
    return exercise_id in CARDIAC_EXERCISE_REGISTRY


def get_exercise_by_id(exercise_id: str) -> Optional[Dict]:
    """Get exercise from unified registry."""
    return EXERCISE_REGISTRY.get(exercise_id)


def get_ortho_exercise_by_id(exercise_id: str) -> Optional[Dict]:
    return ORTHO_EXERCISE_REGISTRY.get(exercise_id)


def get_cardiac_exercise_by_id(exercise_id: str) -> Optional[Dict]:
    return CARDIAC_EXERCISE_REGISTRY.get(exercise_id)


def get_exercise_display_name(exercise_id: str, lang: str = "en") -> str:
    """Get display name for an exercise."""
    ex = EXERCISE_REGISTRY.get(exercise_id)
    if not ex:
        return exercise_id
    dn = ex.get("display_name")
    if isinstance(dn, dict):
        return dn.get(lang, dn.get("en", exercise_id))
    return dn or ex.get("canonical_name", exercise_id)


def get_exercises_by_phase(phase: str, specialty: str = None) -> List[Dict]:
    """Get exercises allowed in a specific phase."""
    source = EXERCISE_REGISTRY if not specialty else _RegistryView(specialty)
    return [
        ex
        for ex in source.values()
        if phase in (ex.get("allowed_phases") or ["acute", "subacute", "chronic"])
    ]


def get_all_full_exercise_ids() -> set:
    """Get all exercise IDs across all specialties."""
    return set(EXERCISE_REGISTRY.keys())


def get_all_exercise_ids() -> List[str]:
    return list(EXERCISE_REGISTRY.keys())


def get_registry_stats() -> dict:
    """Basic registry stats."""
    return {
        "total": len(EXERCISE_REGISTRY),
        "neuro": len(NEURO_FULL_EXERCISE_REGISTRY),
        "ortho": len(ORTHO_EXERCISE_REGISTRY),
        "cardiac": len(CARDIAC_EXERCISE_REGISTRY),
    }


def get_full_registry_stats() -> dict:
    """Extended stats for engine init."""
    return {
        "total_exercises": len(EXERCISE_REGISTRY),
        "neuro_count": len(NEURO_FULL_EXERCISE_REGISTRY),
        "ortho_count": len(ORTHO_EXERCISE_REGISTRY),
        "cardiac_count": len(CARDIAC_EXERCISE_REGISTRY),
        "total_videos": len(FULL_VIDEO_REGISTRY),
        "source": "db_cache",
    }


def search_exercises(query: str, limit: int = 20) -> List[Dict]:
    """Search exercises by keyword."""
    q = query.lower()
    results = []
    for ex in EXERCISE_REGISTRY.values():
        name = (ex.get("canonical_name") or "").lower()
        aliases = str(ex.get("aliases", "")).lower()
        if q in name or q in aliases:
            results.append(ex)
            if len(results) >= limit:
                break
    return results


def get_video_by_exercise_id(exercise_id: str) -> Optional[Dict]:
    """Get video URL for an exercise."""
    ex = EXERCISE_REGISTRY.get(exercise_id)
    if ex and ex.get("video_url"):
        return {"url": ex["video_url"], "exercise_id": exercise_id}
    return None


def get_ortho_video_by_exercise_id(exercise_id: str) -> Optional[Dict]:
    return get_video_by_exercise_id(exercise_id)


def get_cardiac_video_by_exercise_id(exercise_id: str) -> Optional[Dict]:
    return get_video_by_exercise_id(exercise_id)


def get_all_videos_for_exercise(exercise_id: str) -> List[Dict]:
    """Get all video data for an exercise."""
    v = get_video_by_exercise_id(exercise_id)
    return [v] if v else []


def get_video_coverage_stats() -> dict:
    """Video coverage statistics."""
    total_ex = len(EXERCISE_REGISTRY)
    total_vid = len(FULL_VIDEO_REGISTRY)
    return {
        "total_exercises": total_ex,
        "total_videos": total_vid,
        "coverage_pct": round(total_vid / total_ex * 100, 1) if total_ex else 0,
    }


def get_exercises_by_body_system(body_system: str) -> list:
    bs = body_system.upper()
    return [ex for ex in EXERCISE_REGISTRY.values() if (ex.get("body_system") or "").upper() == bs]


def get_exercises_by_body_region(body_region: str) -> list:
    br = body_region.upper()
    return [ex for ex in EXERCISE_REGISTRY.values() if (ex.get("body_region") or "").upper() == br]


def get_exercises_by_safety_level(safety_level: str) -> list:
    return [ex for ex in EXERCISE_REGISTRY.values() if ex.get("safety_level") == safety_level]


# ============================================================================
# BACKWARD COMPATIBILITY ALIASES (added to support legacy imports)
# ============================================================================
EXTENDED_EXERCISES = NEURO_FULL_EXERCISE_REGISTRY
# Sprint4-fix: removed garbled line from Sprint 3 stub deletion
# Condition subset aliases (empty dicts - legacy, use search_exercises instead)


def get_exercises_by_condition(condition, phase=None):
    return [
        {"exercise_id": k, **v}
        for k, v in EXERCISE_REGISTRY.items()
        if condition.lower() in [c.lower() for c in v.get("applicable_conditions", [])]
    ]


def get_condition_precautions(condition):
    return CONDITION_PRECAUTIONS.get(condition, {})


def get_exercises_for_ai(specialty="neuro", phase=None):
    src = EXERCISE_REGISTRY
    return [{"exercise_id": k, "name": v.get("canonical_name", k)} for k, v in src.items()]


def get_ortho_exercises_by_condition(condition, phase=None):
    return [
        {"exercise_id": k, **v}
        for k, v in ORTHO_EXERCISE_REGISTRY.items()
        if condition.lower() in [c.lower() for c in v.get("applicable_conditions", [])]
    ]


def get_ortho_exercises_by_phase(phase):
    return [
        {"exercise_id": k, **v}
        for k, v in ORTHO_EXERCISE_REGISTRY.items()
        if phase.lower() in [p.lower() for p in v.get("phases", [])]
    ]


def get_ortho_exercises_by_body_system(body_system):
    return [
        {"exercise_id": k, **v}
        for k, v in ORTHO_EXERCISE_REGISTRY.items()
        if v.get("body_system", "").lower() == body_system.lower()
    ]


def get_ortho_condition_precautions(condition):
    return ORTHO_CONDITION_PRECAUTIONS.get(condition, {})


def get_ortho_registry_stats():
    return {"total": len(ORTHO_EXERCISE_REGISTRY)}


def get_cardiac_exercises_by_condition(condition, phase=None):
    return [
        {"exercise_id": k, **v}
        for k, v in CARDIAC_EXERCISE_REGISTRY.items()
        if condition.lower() in [c.lower() for c in v.get("applicable_conditions", [])]
    ]


def get_cardiac_exercises_by_phase(phase):
    return [
        {"exercise_id": k, **v}
        for k, v in CARDIAC_EXERCISE_REGISTRY.items()
        if phase.lower() in [p.lower() for p in v.get("phases", [])]
    ]


def get_cardiac_exercises_by_category(category):
    return [
        {"exercise_id": k, **v}
        for k, v in CARDIAC_EXERCISE_REGISTRY.items()
        if v.get("category", "").lower() == category.lower()
    ]


def get_cardiac_exercises_by_risk_level(risk):
    return [
        {"exercise_id": k, **v}
        for k, v in CARDIAC_EXERCISE_REGISTRY.items()
        if v.get("risk_level", "").lower() == risk.lower()
    ]


def get_cardiac_condition_precautions(condition):
    return CARDIAC_CONDITION_PRECAUTIONS.get(condition, {})


def get_cardiac_registry_stats():
    return {"total": len(CARDIAC_EXERCISE_REGISTRY)}


def get_neuro_stats():
    """Neuro registry stats (mirrors ortho/cardiac pattern)."""
    return {"total": len(NEURO_FULL_EXERCISE_REGISTRY)}


def get_safe_exercises_post_sternotomy(weeks_post_op=None):
    """Get cardiac exercises safe for post-sternotomy patients at given weeks.
    Filters based on contraindication patterns like post_sternotomy_weeks_0_6.
    """
    import re

    results = []
    for k, v in CARDIAC_EXERCISE_REGISTRY.items():
        contras = v.get("contraindications", [])
        is_safe = True
        if weeks_post_op is not None:
            for c in contras:
                match = re.match(r"post_sternotomy_weeks_0_(\d+)", str(c))
                if match:
                    if weeks_post_op < int(match.group(1)):
                        is_safe = False
                        break
                match2 = re.match(r"post_cabg_weeks_0_(\d+)", str(c))
                if match2:
                    if weeks_post_op < int(match2.group(1)):
                        is_safe = False
                        break
        if is_safe:
            results.append({"exercise_id": k, **v})
    return results


def get_exercises_for_cardiac_ai(phase=None):
    return [
        {"exercise_id": k, "name": v.get("canonical_name", k)}
        for k, v in CARDIAC_EXERCISE_REGISTRY.items()
    ]


def get_all_exercises_cached():
    """Return all exercises from DB cache or hardcoded fallback (BUG-9 fix)."""
    from app.services.db_exercise_registry import _exercise_cache, _cache_loaded

    if _cache_loaded and _exercise_cache:
        return _exercise_cache
    # DB cache not loaded yet - use hardcoded fallback
    try:
        from app.services.registry_index import get_all_exercises

        return get_all_exercises()
    except ImportError:
        return {}

        return {}


# Sprint5: Compatibility shim for deleted unified_registry.py
# 5 functions in app/services/__init__.py call this.
class _UnifiedRegistryShim:
    """Wraps EXERCISE_REGISTRY dict to match old unified_registry API."""

    def get_all_exercises(self):
        return EXERCISE_REGISTRY

    def get_exercise_by_id(self, exercise_id):
        return EXERCISE_REGISTRY.get(exercise_id)

    def get_registry_stats(self):
        return {"total_exercises": len(EXERCISE_REGISTRY), "source": "registry_compat_shim"}


def get_unified_registry():
    """Backward-compat wrapper. Use db_exercise_registry or EXERCISE_REGISTRY directly."""
    return _UnifiedRegistryShim()


# Compatibility stubs — required as import targets by app/services/__init__.py
# and as fallback returns by get_condition_precautions() etc.
# Real data lives in cardiac_registry.py and msk_registry.py.
# Sprint4-fix: removed garbled line from Sprint 3 stub deletion


# Compatibility stubs — required as import targets by app/services/__init__.py
# and as fallback returns by get_condition_precautions() etc.
# Real data lives in cardiac_registry.py and msk_registry.py.
CONDITION_PRECAUTIONS = {}
ORTHO_CONDITION_PRECAUTIONS = {}
CARDIAC_CONDITION_PRECAUTIONS = {}
ACL_EXERCISES = {}
TKA_EXERCISES = {}
HIP_EXERCISES = {}
SHOULDER_EXERCISES = {}
ARTHRITIS_EXERCISES = {}
ANKLE_EXERCISES = {}
SPINE_EXERCISES = {}
UPPER_EXTREMITY_EXERCISES = {}
STERNOTOMY_EXERCISES = {}
PAD_EXERCISES = {}
