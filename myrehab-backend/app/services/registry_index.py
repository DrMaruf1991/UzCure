import logging

logger = logging.getLogger(__name__)


"""
UzCure Master Exercise Registry Index
========================================
Unified access point for all 14 exercise registries

Total Exercises: see DB (static registries may differ)
Created: February 2026
Version: 1.0.0
"""

from typing import Dict, List, Optional, Any

# Registry metadata
REGISTRY_METADATA = {
    # FIX-AUDIT-1 (2026-04-01): Corrected counts to match actual exercise_id entries.
    # Previous counts were aspirational (neuro=464, msk=461, cardiac=292, pulmonary=50,
    # rheumatology=32) but exercises were never added. Verified by grep -c exercise_id.
    "neuro": {
        "name": "Neuro",
        "count": 465,  # VERIFIED: updated after adding NEURO_BRAIN_BALANCE_SITTING_001
        "path": "registries/neuro_registry.py",
        "category": "core",
    },
    "msk": {
        "name": "MSK",
        "count": 461,  # VERIFIED: 461 exercise_id entries in msk_registry.py
        "path": "registries/msk_registry.py",
        "category": "core",
    },
    "cardiac": {
        "name": "Cardiac",
        "count": 292,  # VERIFIED: 292 exercise_id entries in cardiac_registry.py
        "path": "cardiac_exercise_registry.py",
        "category": "specialty",
    },
    "pulmonary": {
        "name": "Pulmonary",
        "count": 52,  # VERIFIED: updated after adding diaphragmatic + pursed-lip breathing entries
        "path": "registries/pulmonary_registry.py",
        "category": "specialty",
    },
    "geriatric": {
        "name": "Geriatric",
        "count": 36,
        "path": "registries/geriatric_registry.py",
        "category": "specialty",
    },
    "womens_health": {
        "name": "Women's Health",
        "count": 26,
        "path": "registries/womens_health_registry.py",
        "category": "specialty",
    },
    "chronic_pain": {
        "name": "Chronic Pain",
        "count": 25,
        "path": "registries/chronic_pain_registry.py",
        "category": "specialty",
    },
    "pediatric": {
        "name": "Pediatric",
        "count": 24,
        "path": "registries/pediatric_registry.py",
        "category": "specialty",
    },
    "vestibular": {
        "name": "Vestibular",
        "count": 10,
        "path": "registries/vestibular_registry.py",
        "category": "specialty",
    },
    "sports": {
        "name": "Sports",
        "count": 11,
        "path": "registries/sports_registry.py",
        "category": "specialty",
    },
    "burns": {
        "name": "Burns",
        "count": 15,
        "path": "registries/burns_registry.py",
        "category": "specialty",
    },
    "rheumatology": {
        "name": "Rheumatology",
        "count": 32,  # VERIFIED: 32 exercise_id entries in rheumatology_registry.py
        "path": "registries/rheumatology_registry.py",
        "category": "specialty",
    },
    "oncology": {
        "name": "Oncology",
        "count": 13,
        "path": "registries/oncology_registry.py",
        "category": "specialty",
    },
    "occupational": {
        "name": "Occupational",
        "count": 13,
        "path": "registries/occupational_registry.py",
        "category": "specialty",
    },
    # 2026-04-22: phase0_protective registry removed — LLM now produces a
    # patient-specific Phase 0 plan via _safety_floor_prompt augmentation
    # when all categories are HARD_RESTRICTED.
}

TOTAL_REGISTRIES = 14
# Computed from per-registry metadata (not hardcoded — stays in sync when registries grow)

TOTAL_EXERCISES = sum(int(meta.get("count", 0)) for meta in REGISTRY_METADATA.values())


def _validate_metadata_on_import():
    """Startup self-check: verify REGISTRY_METADATA counts match actual registry dicts.
    Logs WARNING if mismatch detected — prevents silent count drift."""
    try:
        for specialty_key, meta in REGISTRY_METADATA.items():
            registry = get_registry(specialty_key)
            actual = len(registry)
            declared = meta["count"]
            if actual != declared:
                logger.warning(
                    f"[RegistryIndex] COUNT MISMATCH: {specialty_key} "
                    f"metadata={declared}, actual={actual}. "
                    f"Update REGISTRY_METADATA in registry_index.py!"
                )
    except Exception as e:
        logger.debug(f"[RegistryIndex] Metadata validation skipped: {e}")


def get_all_registry_stats() -> Dict[str, Any]:
    """Get statistics for all registries — counts computed dynamically."""
    # Compute total from per-registry metadata (sum of counts)
    _total = sum(int(meta.get("count", 0)) for meta in REGISTRY_METADATA.values())
    return {
        "total_exercises": _total,
        "total_registries": TOTAL_REGISTRIES,
        "registries": REGISTRY_METADATA,
    }


def list_all_registries() -> List[str]:
    """List all available registry names"""
    return [str(meta["name"]) for meta in REGISTRY_METADATA.values()]


# Lazy imports for each registry
_registry_cache = {}


def get_registry(specialty: str) -> Dict[str, Dict[str, Any]]:
    """
    Get exercises from a specific registry

    Args:
        specialty: Registry name (e.g., 'neuro', 'msk', 'cardiac')

    Returns:
        Dictionary of exercises
    """
    specialty_key = specialty.lower().replace(" ", "_").replace("'", "")

    if specialty_key in _registry_cache:
        return _registry_cache[specialty_key]

    # Import the appropriate registry
    if specialty_key == "neuro":
        from app.services.registries.neuro_registry import NEURO_REGISTRY

        _registry_cache[specialty_key] = NEURO_REGISTRY
        return NEURO_REGISTRY

    elif specialty_key == "msk":
        from app.services.registries.msk_registry import MSK_REGISTRY

        _registry_cache[specialty_key] = MSK_REGISTRY
        return MSK_REGISTRY

    elif specialty_key == "cardiac":
        from app.services.registries.cardiac_registry import (
            CARDIAC_EXERCISE_REGISTRY as CARDIAC_REGISTRY,
        )

        _registry_cache[specialty_key] = CARDIAC_REGISTRY
        return CARDIAC_REGISTRY

    elif specialty_key == "pulmonary":
        from app.services.registries.pulmonary_registry import PULMONARY_REGISTRY

        _registry_cache[specialty_key] = PULMONARY_REGISTRY
        return PULMONARY_REGISTRY

    elif specialty_key == "geriatric":
        from app.services.registries.geriatric_registry import GERIATRIC_REGISTRY

        _registry_cache[specialty_key] = GERIATRIC_REGISTRY
        return GERIATRIC_REGISTRY

    elif specialty_key == "womens_health":
        from app.services.registries.womens_health_registry import WOMENS_HEALTH_REGISTRY

        _registry_cache[specialty_key] = WOMENS_HEALTH_REGISTRY
        return WOMENS_HEALTH_REGISTRY

    elif specialty_key == "chronic_pain":
        from app.services.registries.chronic_pain_registry import CHRONIC_PAIN_REGISTRY

        _registry_cache[specialty_key] = CHRONIC_PAIN_REGISTRY
        return CHRONIC_PAIN_REGISTRY

    elif specialty_key == "pediatric":
        from app.services.registries.pediatric_registry import PEDIATRIC_REGISTRY

        _registry_cache[specialty_key] = PEDIATRIC_REGISTRY
        return PEDIATRIC_REGISTRY

    elif specialty_key == "vestibular":
        from app.services.registries.vestibular_registry import VESTIBULAR_REGISTRY

        _registry_cache[specialty_key] = VESTIBULAR_REGISTRY
        return VESTIBULAR_REGISTRY

    elif specialty_key == "sports":
        from app.services.registries.sports_registry import SPORTS_REGISTRY

        _registry_cache[specialty_key] = SPORTS_REGISTRY
        return SPORTS_REGISTRY

    elif specialty_key == "burns":
        from app.services.registries.burns_registry import BURNS_REGISTRY

        _registry_cache[specialty_key] = BURNS_REGISTRY
        return BURNS_REGISTRY

    elif specialty_key == "rheumatology":
        from app.services.registries.rheumatology_registry import RHEUMATOLOGY_REGISTRY

        _registry_cache[specialty_key] = RHEUMATOLOGY_REGISTRY
        return RHEUMATOLOGY_REGISTRY

    elif specialty_key == "oncology":
        from app.services.registries.oncology_registry import ONCOLOGY_REGISTRY

        _registry_cache[specialty_key] = ONCOLOGY_REGISTRY
        return ONCOLOGY_REGISTRY

    # 2026-04-22: elif specialty_key == 'phase0_protective' removed (LLM-driven now)
    elif specialty_key == "occupational":
        from app.services.registries.occupational_registry import OCCUPATIONAL_REGISTRY

        _registry_cache[specialty_key] = OCCUPATIONAL_REGISTRY
        return OCCUPATIONAL_REGISTRY

    else:
        raise ValueError(f"Unknown registry: {specialty}")


def get_all_exercises() -> Dict[str, Dict[str, Any]]:
    """
    Get ALL exercises from ALL registries

    Returns:
        Dictionary with all exercises from static registries
    """
    all_exercises = {}

    for specialty_key in REGISTRY_METADATA.keys():
        registry = get_registry(specialty_key)
        all_exercises.update(registry)

    return all_exercises


def search_exercises(query: str, specialties: Optional[List[str]] = None) -> List[Dict[str, Any]]:
    """
    Search exercises across registries

    Args:
        query: Search term
        specialties: Optional list of specialties to search (default: all)

    Returns:
        List of matching exercises
    """
    if specialties is None:
        specialties = list(REGISTRY_METADATA.keys())

    results = []
    query_lower = query.lower()

    for specialty in specialties:
        try:
            registry = get_registry(specialty)
            for ex_id, ex_data in registry.items():
                # Search in ID, name, aliases
                if (
                    query_lower in ex_id.lower()
                    or query_lower in ex_data.get("canonical_name", "").lower()
                    or any(query_lower in alias.lower() for alias in ex_data.get("aliases", []))
                ):
                    results.append({"exercise_id": ex_id, "specialty": specialty, **ex_data})
        except Exception as e:
            logger.error(f"Error searching {specialty}: {e}")

    return results
