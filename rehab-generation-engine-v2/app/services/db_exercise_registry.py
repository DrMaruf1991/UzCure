"""
DB-Backed Exercise Registry — Drop-in replacement for UnifiedExerciseRegistry.
=============================================================================
Primary source: exercise_library table (DB)
Fallback: hardcoded registries (for backward compatibility during migration)

Same interface as UnifiedExerciseRegistry:
  get_exercise(id), get_all_ids(), validate_id(), get_by_specialty(), etc.
"""

import logging
import time
from typing import Dict, List, Optional, Any
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.models.exercise_library import ExerciseLibrary

logger = logging.getLogger(__name__)

# In-memory cache (refreshed on startup, on-demand, and on TTL expiry).
_exercise_cache: Dict[str, Dict[str, Any]] = {}
_cache_loaded: bool = False
_cache_loaded_at: Optional[float] = None  # monotonic timestamp of the last check
_registry_version: int = 0  # Monotonic counter — increments when the content changes

# TTL bounds cross-worker staleness. The cache is per-process, and an admin
# `refresh_cache()` only refreshes the ONE worker that served the request — the
# other workers would otherwise serve stale exercise data until restart. With a
# TTL every worker independently CHECKS at least this often, so a registry edit
# propagates to all workers within (at most) _CACHE_TTL_SECONDS.
_CACHE_TTL_SECONDS: float = 300.0

# The check is one aggregate query. The 2,461-row reload runs only when it
# finds a change (about 700 needless reloads in 14 production days), and at
# least this often, so an edit the marker cannot see is still bounded.
# ponytail: the marker misses a raw-SQL edit that leaves updated_at alone for up
# to an hour; bump updated_at in such scripts, or shorten this.
_FORCED_RELOAD_SECONDS: float = 3600.0
_cache_marker: Optional[tuple] = None
_cache_reloaded_at: Optional[float] = None  # monotonic timestamp of the last full load


def _cache_is_stale() -> bool:
    """True if the cache was never loaded or is older than the TTL."""
    if not _cache_loaded or _cache_loaded_at is None:
        return True
    return (time.monotonic() - _cache_loaded_at) > _CACHE_TTL_SECONDS


def _registry_marker(db: Session) -> tuple:
    """(offerable rows, newest updated_at): moves on every ORM insert, edit,
    approval change and deactivation (updated_at has onupdate, models/exercise_library.py:170)."""
    return tuple(
        db.query(func.count(ExerciseLibrary.id), func.max(ExerciseLibrary.updated_at))
        .filter(*ExerciseLibrary.offerable())
        .one()
    )


def _load_cache(db: Session, *, force: bool = False):
    """Load all active exercises from DB into memory, unless nothing changed."""
    global _exercise_cache, _cache_loaded, _cache_loaded_at, _registry_version
    global _cache_marker, _cache_reloaded_at
    now = time.monotonic()
    marker = _registry_marker(db)
    if (
        not force
        and _cache_loaded
        and marker == _cache_marker
        and _cache_reloaded_at is not None
        and now - _cache_reloaded_at < _FORCED_RELOAD_SECONDS
    ):
        _cache_loaded_at = now  # unchanged: keep the cache, restart the TTL
        return
    # Active AND approved (UA-7): an unreviewed row is not a registry exercise.
    exercises = db.query(ExerciseLibrary).filter(*ExerciseLibrary.offerable()).all()
    cache = {ex.exercise_id: ex.to_dict() for ex in exercises}
    changed = force or cache != _exercise_cache
    _exercise_cache = cache
    _cache_loaded = True
    _cache_loaded_at = _cache_reloaded_at = now
    _cache_marker = marker
    if changed:
        _registry_version += 1
        logger.info(
            f"[DBRegistry] Loaded {len(_exercise_cache)} exercises from DB (version={_registry_version})"
        )


def _ensure_cache_loaded():
    """Load the cache if it was never loaded OR the TTL has expired.

    The TTL check is what makes this multi-worker safe: each worker reloads on
    expiry, so no worker serves stale data indefinitely after a registry edit.
    """
    if _cache_is_stale():
        try:
            from app.db.database import SessionLocal

            with SessionLocal() as db:
                _load_cache(db)
        except Exception as e:
            logger.warning(f"[DBRegistry] Could not lazy-load cache: {e}. Returning empty results.")


def get_registry_version() -> int:
    """Return current registry version for downstream cache invalidation."""
    return _registry_version


def refresh_cache(db: Session):
    """Force cache refresh. Increments version, invalidating downstream caches."""
    _load_cache(db, force=True)


def get_exercise(exercise_id: str, db: Session = None) -> Optional[Dict[str, Any]]:
    """Get exercise by ID from cache."""
    if _cache_is_stale():
        if db is not None:
            _load_cache(db)
        else:
            _ensure_cache_loaded()
    return _exercise_cache.get(exercise_id)


def get_exercise_by_id(exercise_id: str, db: Session = None) -> Optional[Dict[str, Any]]:
    """Alias for get_exercise."""
    return get_exercise(exercise_id, db)


def get_all_ids() -> List[str]:
    """Get all valid exercise IDs."""
    _ensure_cache_loaded()
    return list(_exercise_cache.keys())


def validate_id(exercise_id: str) -> bool:
    """Check if exercise ID exists."""
    _ensure_cache_loaded()
    return exercise_id in _exercise_cache


def get_by_specialty(specialty: str) -> List[Dict[str, Any]]:
    """Get all exercises for a specialty."""
    _ensure_cache_loaded()
    return [ex for ex in _exercise_cache.values() if ex.get("specialty") == specialty]


def get_by_condition(condition: str) -> List[Dict[str, Any]]:
    """Get exercises applicable to a condition."""
    _ensure_cache_loaded()
    condition_lower = condition.lower()
    results = []
    for ex in _exercise_cache.values():
        conditions = ex.get("applicable_conditions") or []
        if any(condition_lower in str(c).lower() for c in conditions):
            results.append(ex)
    return results


def get_by_body_region(region: str) -> List[Dict[str, Any]]:
    """Get exercises for a body region."""
    region_lower = region.lower()
    return [
        ex
        for ex in _exercise_cache.values()
        if region_lower in (ex.get("body_region") or "").lower()
    ]


def filter_by_phase(exercises: List[Dict], phase: str) -> List[Dict]:
    """Filter exercises valid for a rehab phase."""
    return [
        ex
        for ex in exercises
        if phase in (ex.get("allowed_phases") or ["acute", "subacute", "chronic"])
    ]


def get_stats() -> Dict[str, int]:
    """Get registry statistics.

    ``videos_verified`` counts entries the platform will actually hand a patient.
    It reads ``has_video`` off the cached to_dict(), so it is the SAME value every
    consumer sees rather than a second definition that can drift from the
    PIPE-06 gate. Exposed through /health so a half-linked video pipeline is an
    assertable number instead of something found by reading container logs.
    """
    stats = {"total": len(_exercise_cache)}
    stats["videos_verified"] = sum(1 for ex in _exercise_cache.values() if ex.get("has_video"))
    # The specialties the database registry holds (S9c: never a list read from the
    # deleted Python registry).
    all_specialties = sorted({str(ex.get("specialty")) for ex in _exercise_cache.values() if ex.get("specialty")})
    for specialty in all_specialties:
        stats[specialty] = len(get_by_specialty(specialty))
    return stats


def increment_usage(exercise_id: str, db: Session):
    """Track exercise usage for quality scoring."""
    ex = db.query(ExerciseLibrary).filter(ExerciseLibrary.exercise_id == exercise_id).first()
    if ex:
        ex.times_used = (ex.times_used or 0) + 1
        db.commit()
