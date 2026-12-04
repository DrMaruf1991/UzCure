"""
UzCure Unified Exercise Registry v2.1
========================================
Evidence-based rehabilitation exercises across the specialty registries,
organized by organ system / specialty.
The exact count is logged dynamically at startup from _ALL_REGISTRIES — do NOT
hardcode it here (this docstring previously claimed ~962 while the live sum was
1473, verified 2026-07-21; a hardcoded number rots and misleads catalogue sizing).

Usage:
    from app.services.registries import get_all_registries, get_exercise
"""

import logging
import threading
from typing import Dict, Any, Optional, List

logger = logging.getLogger(__name__)

_ALL_REGISTRIES: Dict[str, Dict[str, Any]] = {}
_loaded: bool = False
_reg_lock = threading.Lock()


def _load_all() -> None:
    """
    Thread-safe lazy loader for all 14 specialty registries.

    Uses double-checked locking: fast-path read of _loaded without the lock,
    then re-check under the lock to guarantee exactly-once initialization.

    BUG-B10 FIX (Mar 2026): Previous version had imports + loading loop + _loaded=True
    OUTSIDE the `with _reg_lock:` block due to indentation error at line 29.
    Two concurrent requests could both pass the inner check and race on _ALL_REGISTRIES.
    Fix: (1) all mutation inside lock, (2) build into local dict then atomic swap so
    concurrent readers never observe a partially-populated registry.
    """
    global _ALL_REGISTRIES, _loaded

    if _loaded:  # Fast path — no lock acquisition needed
        return

    with _reg_lock:
        if _loaded:  # Re-check under lock — another thread may have loaded while we waited
            return

        # --- All imports inside the lock to prevent duplicate loading ---
        from app.services.registries.msk_registry import MSK_REGISTRY
        from app.services.registries.pulmonary_registry import PULMONARY_REGISTRY
        from app.services.registries.geriatric_registry import GERIATRIC_REGISTRY
        from app.services.registries.womens_health_registry import WOMENS_HEALTH_REGISTRY
        from app.services.registries.chronic_pain_registry import CHRONIC_PAIN_REGISTRY
        from app.services.registries.pediatric_registry import PEDIATRIC_REGISTRY
        from app.services.registries.vestibular_registry import VESTIBULAR_REGISTRY
        from app.services.registries.occupational_registry import OCCUPATIONAL_REGISTRY
        from app.services.registries.burns_registry import BURNS_REGISTRY
        from app.services.registries.sports_registry import SPORTS_REGISTRY
        from app.services.registries.rheumatology_registry import RHEUMATOLOGY_REGISTRY
        from app.services.registries.oncology_registry import ONCOLOGY_REGISTRY
        from app.services.registries.neuro_registry import NEURO_REGISTRY
        from app.services.registries.cardiac_registry import CARDIAC_EXERCISE_REGISTRY

        # FIX-31-#30: Extended specialty modules (pelvic floor, amputee, driving readiness)
        # Previously: zero exercises for these populations.
        try:
            from app.services.registries.extended_specialty_registry import (
                get_all_extended_exercises,
            )

            _EXTENDED_REGISTRY = get_all_extended_exercises()
        except ImportError:
            _EXTENDED_REGISTRY = {}

        registry_sources = [
            ("msk", MSK_REGISTRY),
            ("pulmonary", PULMONARY_REGISTRY),
            ("geriatric", GERIATRIC_REGISTRY),
            ("womens_health", WOMENS_HEALTH_REGISTRY),
            ("chronic_pain", CHRONIC_PAIN_REGISTRY),
            ("pediatric", PEDIATRIC_REGISTRY),
            ("vestibular", VESTIBULAR_REGISTRY),
            ("occupational", OCCUPATIONAL_REGISTRY),
            ("burns", BURNS_REGISTRY),
            ("sports", SPORTS_REGISTRY),
            ("rheumatology", RHEUMATOLOGY_REGISTRY),
            ("oncology", ONCOLOGY_REGISTRY),
            ("neuro", NEURO_REGISTRY),
            ("cardiac", CARDIAC_EXERCISE_REGISTRY),
            ("extended_specialty", _EXTENDED_REGISTRY),  # FIX-31-#30
        ]

        # Build into local dict — atomic swap to global prevents
        # any concurrent reader from seeing a partially-populated registry
        _new: Dict[str, Dict[str, Any]] = {}
        for source_name, registry in registry_sources:
            for ex_id, ex_data in registry.items():
                ex_data.setdefault("source_registry", source_name)
                _new[ex_id] = ex_data

        # Atomic swap: readers see either empty dict (pre-load) or complete dict (post-load)
        _ALL_REGISTRIES.update(_new)
        _loaded = True

        logger.info(
            f"[Registries] Loaded {len(_ALL_REGISTRIES)} exercises "
            f"from {len(registry_sources)} registries"
        )


def get_all_registries() -> Dict[str, Dict[str, Any]]:
    _load_all()
    return _ALL_REGISTRIES


def get_exercise(exercise_id: str) -> Optional[Dict[str, Any]]:
    _load_all()
    return _ALL_REGISTRIES.get(exercise_id)


def get_exercises_by_condition(condition: str) -> List[Dict[str, Any]]:
    _load_all()
    cl = condition.lower()
    return [
        ex
        for ex in _ALL_REGISTRIES.values()
        if any(cl in c.lower() for c in ex.get("applicable_conditions", []))
    ]


def get_exercises_by_specialty(specialty: str) -> List[Dict[str, Any]]:
    _load_all()
    return [ex for ex in _ALL_REGISTRIES.values() if ex.get("specialty") == specialty]


def get_registry_stats() -> dict:
    _load_all()
    stats = {"total": len(_ALL_REGISTRIES), "by_specialty": {}, "by_source": {}}
    for ex in _ALL_REGISTRIES.values():
        sp = ex.get("specialty", "unknown")
        stats["by_specialty"][sp] = stats["by_specialty"].get(sp, 0) + 1
        sr = ex.get("source_registry", "unknown")
        stats["by_source"][sr] = stats["by_source"].get(sr, 0) + 1
    return stats
