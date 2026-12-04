"""
Exercise Registry Inventory Validator
======================================
SYS-02 FIX: Validates that actual exercise counts match REGISTRY_METADATA.
Run as CI step or pre-deploy check to prevent count drift.

Usage:
    python -m app.scripts.inventory          # Run from backend_fastapi/
    python -m app.scripts.inventory --fix    # Auto-update REGISTRY_METADATA counts

Exit codes:
    0 = All counts match
    1 = Count mismatch detected (CI should fail)

Evidence: Both internal v3 audit and external audit flagged stale counts
as source of developer confusion and incorrect LLM prompt metadata.
"""

import sys
import os
import logging

# Add project root to path
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))

logger = logging.getLogger(__name__)


def run_inventory(fix_mode: bool = False) -> bool:
    """Validate exercise registry counts against REGISTRY_METADATA.

    Returns True if all counts match, False if mismatches found.
    In fix_mode, prints the corrected REGISTRY_METADATA values.
    """
    from app.services.registry_index import REGISTRY_METADATA, TOTAL_REGISTRIES, get_registry

    print("=== UzCure Exercise Registry Inventory ===")
    print(f"Registries declared: {TOTAL_REGISTRIES}")
    print(f"Expected total: {sum(m['count'] for m in REGISTRY_METADATA.values())}")
    print()

    mismatches = []
    total_actual = 0

    for specialty, meta in sorted(REGISTRY_METADATA.items()):
        declared = meta["count"]
        try:
            registry = get_registry(specialty)
            actual = len(registry)
        except Exception as e:
            print(f"  ERROR: {specialty} — failed to load: {e}")
            mismatches.append((specialty, declared, -1, str(e)))
            continue

        total_actual += actual
        symbol = "  " if actual == declared else "!!"

        line = f"  {symbol} {specialty:20s}  declared={declared:4d}  actual={actual:4d}"
        if actual != declared:
            line += f"  DELTA={actual - declared:+d}"
            mismatches.append((specialty, declared, actual, None))
        print(line)

    print()
    declared_total = sum(m["count"] for m in REGISTRY_METADATA.values())
    print(
        f"Total: declared={declared_total}, actual={total_actual}, delta={total_actual - declared_total:+d}"
    )
    print()

    if mismatches:
        print(f"FAIL: {len(mismatches)} mismatches detected!")
        print()
        if fix_mode:
            print("=== AUTO-FIX VALUES (update REGISTRY_METADATA in registry_index.py) ===")
            for specialty, declared, actual, error in mismatches:
                if error:
                    print(f"  {specialty}: ERROR — {error}")
                else:
                    print(f'    "{specialty}": {{"count": {actual}, ...}}  # was {declared}')
            print()
            print(f"  TOTAL_EXERCISES should be: {total_actual}")
        return False
    else:
        print("PASS: All registry counts match REGISTRY_METADATA.")
        return True


def run_video_inventory() -> dict:
    """Count exercises with video coverage per specialty."""
    from app.services.registry_index import REGISTRY_METADATA, get_registry

    print()
    print("=== Video Coverage Inventory ===")

    total_with_video = 0
    total_exercises = 0

    for specialty in sorted(REGISTRY_METADATA.keys()):
        try:
            registry = get_registry(specialty)
            count = len(registry)
            # Count exercises that have video data
            with_video = sum(
                1 for ex in registry.values() if ex.get("video_url") or ex.get("video")
            )
            total_with_video += with_video
            total_exercises += count
            pct = (with_video / count * 100) if count > 0 else 0
            print(f"  {specialty:20s}  {with_video:3d}/{count:3d} videos ({pct:.0f}%)")
        except Exception as e:
            print(f"  {specialty:20s}  ERROR: {e}")

    pct_total = (total_with_video / total_exercises * 100) if total_exercises > 0 else 0
    print(f"\n  TOTAL: {total_with_video}/{total_exercises} ({pct_total:.0f}% coverage)")
    return {"total": total_exercises, "with_video": total_with_video}


if __name__ == "__main__":
    logging.basicConfig(level=logging.WARNING)  # Suppress registry load logs

    fix_mode = "--fix" in sys.argv

    passed = run_inventory(fix_mode=fix_mode)
    run_video_inventory()

    if not passed:
        print("\n=== CI RECOMMENDATION: Fix REGISTRY_METADATA counts, then re-run ===")
        sys.exit(1)
    else:
        print("\n=== INVENTORY COMPLETE — all counts verified ===")
        sys.exit(0)
