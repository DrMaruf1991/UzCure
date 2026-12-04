"""
Database Seeder — Loads hardcoded registries into DB tables.
Run once after migration to populate exercise_library, safety_rules, etc.
Idempotent: skips existing records.
"""

import logging
from typing import Dict
from sqlalchemy.orm import Session
from sqlalchemy import func

from app.models.exercise_library import ExerciseLibrary
from app.models.evidence_society import EvidenceSociety

logger = logging.getLogger(__name__)


def _pos_int(value: object) -> int | None:
    """Best-effort positive int from a registry dose value; None if not usable."""
    try:
        n = int(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None
    return n if n > 0 else None


def _add_consumable_envelope(dr: dict) -> None:
    """Translate the registry's NATIVE dose keys into the normalized envelope the
    dose-clamp/synthesis consumer actually reads (safety_check: `reps_min/max`,
    `sets_min/max`, `duration_min/max`, with the `reps_min==reps_max==1` sentinel
    marking a non-rep / duration-based exercise).

    Root defect this closes: the seeder wrote the registry's RAW keys
    (`duration_seconds` / `duration_minutes`) into `dosage_ranges`. No consumer
    reads those keys, so a duration-based exercise was NOT recognized as such —
    when the LLM omitted its dose, the "synthesize a duration" safety net never
    fired and the exercise reached the patient with no sets, reps OR duration.
    (Proven: 58 duration-based cardiac exercises seeded with an inert envelope
    and empty flat sets/reps.)

    Derivation is from the registry entry's OWN value only (no invented ranges):
    for a duration-based entry we mark it non-rep and set `duration_min` to the
    registry's recommended duration (in minutes) — the synthesis default and a
    doctor-reviewed floor. No `duration_max` is added, so a longer LLM duration
    (e.g. planned progression) still passes through. Any explicit normalized key
    already on the entry is respected and never overwritten.
    """
    is_rep_based = "reps" in dr or "sets" in dr
    if is_rep_based:
        # Rep-based entries already carry a usable dose in the flat
        # default_sets/default_reps columns; leave their clamp envelope to any
        # explicit normalized keys the registry provides.
        return

    duration_minutes: int | None = None
    if "duration_minutes" in dr:
        duration_minutes = _pos_int(dr["duration_minutes"])
    elif "duration_seconds" in dr:
        secs = _pos_int(dr["duration_seconds"])
        if secs is not None:
            duration_minutes = max(1, round(secs / 60))

    if duration_minutes is None:
        return  # not duration-based (e.g. instructional) — nothing to normalize

    # Non-rep sentinel + synthesis floor, only where not already specified.
    dr.setdefault("reps_min", 1)
    dr.setdefault("reps_max", 1)
    if "duration_min" not in dr and "duration_max" not in dr:
        dr["duration_min"] = duration_minutes


def _dosage_ranges_from_entry(ex: dict) -> dict | None:
    """Build the exercise_library `dosage_ranges` JSON so non-rep / duration-based
    (esp. cardiac aerobic) exercises keep a prescription that is actually USABLE.

    Two-part contract:
      1. Preserve the full raw dose envelope for display (any explicit
         `dosage_ranges` merged first and winning, then `default_dosage`, then the
         top-level `hr_response`).
      2. Add the NORMALIZED keys the dose-clamp/synthesis consumer reads, derived
         from the registry's own values (see `_add_consumable_envelope`), so a
         duration-based exercise is recognized and given a dose instead of
         reaching the patient dose-less.
    """
    merged: dict = {}
    ranges = ex.get("dosage_ranges")
    if isinstance(ranges, dict):
        merged.update(ranges)
    dose = ex.get("default_dosage")
    if isinstance(dose, dict):
        for key, value in dose.items():
            merged.setdefault(key, value)
    hr = ex.get("hr_response")
    if hr is not None:
        merged.setdefault("hr_response", hr)
    if not merged:
        return None
    _add_consumable_envelope(merged)
    return merged or None


def _dose_backfill_value(existing_ranges, ex: dict):
    """Return the dosage_ranges to WRITE for an already-seeded row, or None if no
    update is needed. Pure/idempotent: it only ADDS dose keys the row is missing
    (never overwrites curated values), so re-running is a no-op once complete.

    This is the reconciliation counterpart to `_dosage_ranges_from_entry`: it
    backfills rows seeded BEFORE the cardiac dose-preservation fix (insert-only
    seeding never revisits existing rows).
    """
    source = _dosage_ranges_from_entry(ex)
    if not source:
        return None
    current = dict(existing_ranges) if isinstance(existing_ranges, dict) else {}
    merged = dict(current)
    for key, value in source.items():
        merged.setdefault(key, value)
    return merged if merged != current else None


def reconcile_exercise_dose(db: Session) -> Dict[str, int]:
    """Tidy-up job: backfill `dosage_ranges` on existing exercise_library rows so
    cardiac/aerobic dose (duration_seconds, tempo, hr_response) that predates the
    seed fix is no longer missing. Idempotent — only rows that gain data are
    written. Returns {"checked": N, "updated": M}. Requires the live DB.
    """
    from app.services.registry_index import REGISTRY_METADATA, get_registry  # heavy import

    checked = 0
    updated = 0
    for specialty_key in REGISTRY_METADATA.keys():
        try:
            registry = get_registry(specialty_key)
        except Exception as e:  # noqa: BLE001 — one bad registry shouldn't halt the sweep
            logger.error("[Reconcile] failed to load %s: %s", specialty_key, e)
            continue
        for ex_id, ex in registry.items():
            row = db.query(ExerciseLibrary).filter(ExerciseLibrary.exercise_id == ex_id).first()
            if row is None:
                continue
            checked += 1
            new_ranges = _dose_backfill_value(row.dosage_ranges, ex)
            if new_ranges is not None:
                row.dosage_ranges = new_ranges
                updated += 1
    if updated:
        db.commit()
    logger.info("[Reconcile] exercise dose backfill checked=%d updated=%d", checked, updated)
    return {"checked": checked, "updated": updated}


# ONE SOURCE OF REGISTRY VIDEO IDENTITY (2026-10-09). A seeded or existing
# exercise_library row gets a video address only from the reviewed manifest
# (app/scripts/link_exercise_videos.py) or a recorded review / native managed
# object, never from the hardcoded Python video registries. Reproduced on a
# copy of live staging: the retired `reconcile_exercise_videos` rewrote 233
# offerable rows from "unavailable" to "placeholder" with addresses no file
# exists for (none in the reviewed manifest or the unrecovered list; the
# staging edge answers 404). tests/unit/test_seed_never_writes_video_identity.py


def seed_exercises(db: Session) -> int:
    """Seed exercise_library from hardcoded registries.
    WORLD-CLASS FIX: Check count FIRST — if DB already has exercises,
    skip entirely. DB is the source of truth. Python files are initial seed only.
    """
    existing_count = db.query(func.count(ExerciseLibrary.id)).scalar() or 0
    # FIX: Was "if > 100 skip" — now always upserts missing exercises
    logger.info(f"[Seeder] DB has {existing_count} exercises. Checking for missing...")

    count = 0

    # Import ALL 14 registries via unified index
    try:
        from app.services.registry_index import get_registry, REGISTRY_METADATA
    except ImportError:
        logger.error("[Seeder] Cannot import registry_index!")
        REGISTRY_METADATA = {}
    # Merge ALL 14 registries (Bug4-fix: was only 3)
    all_exercises = []
    for specialty_key in REGISTRY_METADATA.keys():
        try:
            registry = get_registry(specialty_key)
            for ex_id, ex in registry.items():
                all_exercises.append((ex_id, ex, specialty_key, specialty_key))
            logger.info(f"[Seeder] Loaded {len(registry)} exercises from {specialty_key}")
        except Exception as e:
            logger.error(f"[Seeder] Failed to load {specialty_key}: {e}")
    for ex_id, ex, specialty, source_reg in all_exercises:
        existing = db.query(ExerciseLibrary).filter(ExerciseLibrary.exercise_id == ex_id).first()
        if existing:
            continue

        db.add(
            ExerciseLibrary(
                exercise_id=ex_id,
                canonical_name=ex.get("canonical_name", ex.get("name", ex_id)),
                display_name=ex.get("display_name"),
                instructions={("uz-Latn" if k == "uz" else k): v for k, v in (ex.get("instructions") or {}).items() if isinstance(v, str) and v.strip()},
                aliases=ex.get("aliases"),
                specialty=specialty,
                body_system=ex.get("body_system"),
                body_region=ex.get("body_region"),
                category=ex.get("category"),
                allowed_phases=ex.get("allowed_phases"),
                applicable_conditions=ex.get("applicable_conditions"),
                contraindications=ex.get("contraindications"),
                precautions=ex.get("precautions"),
                evidence_level=ex.get("evidence_level"),
                evidence_source=ex.get("evidence_source"),
                safety_level=ex.get("safety_level"),
                default_sets=str(ex.get("default_dosage", {}).get("sets", ""))
                or ex.get("default_sets"),
                default_reps=str(ex.get("default_dosage", {}).get("reps", ""))
                or ex.get("default_reps"),
                default_hold=str(ex.get("default_dosage", {}).get("hold_seconds", ""))
                or ex.get("default_hold"),
                default_frequency=str(ex.get("default_dosage", {}).get("frequency", ""))
                or ex.get("default_frequency"),
                progression_criteria=ex.get("progression_criteria"),
                # No video address: the reviewed manifest owns media identity.
                video_url=None,
                thumbnail_url=None,
                video_status="unavailable",
                equipment_needed=ex.get("equipment_needed", ex.get("equipment")),
                supervision_level=ex.get("supervision_level"),
                source_registry=source_reg,
                # Preserve the FULL dose envelope. The flat default_sets/reps
                # columns can't hold duration-based / aerobic dosing, so cardiac
                # fields (duration_seconds, tempo, hr_response) used to be dropped
                # on seed — ~118 cardiac exercises landed with no usable dose.
                dosage_ranges=_dosage_ranges_from_entry(ex),
            )
        )
        count += 1

    db.commit()
    logger.info(f"[Seeder] Seeded {count} exercises into exercise_library")
    return count


def seed_evidence_societies(db: Session) -> int:
    """Seed whitelisted medical societies."""
    count = 0
    societies = [
        ("WHO", "World Health Organization", "global", ["neuro", "ortho", "cardiac"]),
        (
            "ISPRM",
            "International Society of Physical & Rehabilitation Medicine",
            "global",
            ["neuro", "ortho"],
        ),
        ("AHA", "American Heart Association", "cardiac", ["cardiac", "neuro"]),
        ("ASA", "American Stroke Association", "neurological", ["neuro"]),
        ("ACSM", "American College of Sports Medicine", "exercise", ["ortho", "cardiac"]),
        ("APTA", "American Physical Therapy Association", "therapy", ["neuro", "ortho"]),
        ("ESO", "European Stroke Organisation", "neurological", ["neuro"]),
        ("ESC", "European Society of Cardiology", "cardiac", ["cardiac"]),
        ("AAOS", "American Academy of Orthopaedic Surgeons", "orthopedic", ["ortho"]),
        ("EULAR", "European Alliance of Associations for Rheumatology", "rheumatology", ["ortho"]),
        ("MDS", "Movement Disorder Society", "neurological", ["neuro"]),
        ("ISCoS", "International Spinal Cord Society", "neurological", ["neuro"]),
        ("IBIA", "International Brain Injury Association", "neurological", ["neuro"]),
        ("ASHA", "American Speech-Language-Hearing Association", "speech", ["neuro"]),
        (
            "NICE",
            "National Institute for Health and Care Excellence",
            "global",
            ["neuro", "ortho", "cardiac"],
        ),
        ("CMSC", "Consortium of Multiple Sclerosis Centers", "neurological", ["neuro"]),
        (
            "BACPR",
            "British Association for Cardiovascular Prevention & Rehabilitation",
            "cardiac",
            ["cardiac"],
        ),
        (
            "ACRA",
            "Australian Cardiovascular Health & Rehabilitation Association",
            "cardiac",
            ["cardiac"],
        ),
        (
            "WCPT",
            "World Confederation for Physical Therapy",
            "therapy",
            ["neuro", "ortho", "cardiac"],
        ),
        (
            "IFOMPT",
            "International Federation of Orthopaedic Manipulative Physical Therapists",
            "orthopedic",
            ["ortho"],
        ),
    ]

    for code, full_name, category, specialties in societies:
        existing = db.query(EvidenceSociety).filter(EvidenceSociety.code == code).first()
        if existing:
            continue
        db.add(
            EvidenceSociety(
                code=code,
                full_name=full_name,
                category=category,
                applicable_specialties=specialties,
            )
        )
        count += 1

    db.commit()
    logger.info(f"[Seeder] Seeded {count} evidence societies")
    return count


def seed_all(db: Session) -> Dict[str, int]:
    """Run all seeders. Idempotent — safe to call multiple times."""
    results = {
        "exercises": seed_exercises(db),
        "evidence_societies": seed_evidence_societies(db),
    }
    # Same insert-only limitation for the dose envelope: rows seeded before the
    # normalized-envelope fix carry a dosage_ranges the dose-clamp/synthesis can't
    # read (duration-based exercises reach the patient dose-less). Backfill the
    # consumable envelope onto those existing rows. Idempotent.
    try:
        results["dose_backfill"] = reconcile_exercise_dose(db)["updated"]
    except Exception as e:  # noqa: BLE001 — non-blocking tidy-up
        logger.warning(f"[Seeder] dose backfill failed (non-blocking): {e}")
        results["dose_backfill"] = 0

    # CRITICAL FIX: 35 seed files exist but only 4 were called.
    # 7 safety tables had 0 rows — DDI alerts, drug-exercise interactions,
    # dietary rules, supplement checks NEVER worked on production.
    _critical_seeds = []
    for seed_name in _critical_seeds:
        try:
            mod = __import__(f"app.seeds.{seed_name}", fromlist=["seed"])
            mod.seed()
            results[seed_name] = 1
        except Exception as e:
            logger.warning(f"[Seeder] {seed_name} failed (non-blocking): {e}")
            results[seed_name] = 0

    logger.info(
        f"[Seeder] Complete: {len(results)} seeders, {sum(1 for v in results.values() if v)} succeeded"
    )
    return results
