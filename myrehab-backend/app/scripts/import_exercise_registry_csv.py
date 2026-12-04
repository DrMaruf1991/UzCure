"""
Safe CSV -> ExerciseLibrary importer for the current MyRehab backend.

Usage from backend directory:
  python -m app.scripts.import_exercise_registry_csv --csv PATH
  python -m app.scripts.import_exercise_registry_csv --csv PATH --apply
  python -m app.scripts.import_exercise_registry_csv --csv PATH --apply --deactivate-missing

Safety:
- dry-run by default
- validates duplicate/missing IDs before opening a write transaction
- rejects identities explicitly marked source_review_required before approval
- upserts by immutable exercise_id
- creates a database snapshot CSV before apply
- never hard-deletes exercises
- optional --deactivate-missing marks absent rows inactive
- preserves video fields because the exercise CSV does not own media
"""

from __future__ import annotations

import argparse
import csv
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from app.db.database import SessionLocal
from app.models.exercise_library import ExerciseLibrary
from app.services.db_exercise_registry import refresh_cache

JSON_FIELDS = {
    "display_name",
    "aliases",
    "allowed_phases",
    "applicable_conditions",
    "contraindications",
    "precautions",
    "equipment_needed",
    "dosage_ranges",
    "equipment_materials",
    "exercise_tags",
    "evidence_pmids",
    "icf_codes",
}

ARRAY_FIELDS = {"equipment_materials", "exercise_tags"}

CSV_TO_MODEL = {
    "ExerciseID": "exercise_id",
    "CanonicalName": "canonical_name",
    "NameEN": "_name_en",
    "NameRU": "_name_ru",
    "NameUZ": "_name_uz",
    "Specialty": "specialty",
    "BodySystem": "body_system",
    "BodyRegion": "body_region",
    "Category": "category",
    "Subcategory": "subcategory",
    "EvidenceLevel": "evidence_level",
    "EvidenceSource": "evidence_source",
    "SafetyLevel": "safety_level",
    "SourceFile": "_source_file",
}


def clean(value: Any) -> str:
    return "" if value is None else str(value).strip()


def parse_json_cell(value: str, *, default=None):
    value = clean(value)
    if not value:
        return default
    try:
        return json.loads(value)
    except json.JSONDecodeError as exc:
        raise ValueError(f"Invalid JSON cell: {value[:120]}") from exc


def read_rows(path: Path) -> list[dict[str, str]]:
    with path.open(encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def validate_rows(rows: list[dict[str, str]], *, quarantine_unresolved: bool = False) -> None:
    if not rows:
        raise ValueError("CSV has no exercise rows.")

    required = {"ExerciseID", "CanonicalName", "Specialty"}
    missing_columns = required - set(rows[0].keys())
    if missing_columns:
        raise ValueError(f"Missing required columns: {sorted(missing_columns)}")

    ids: list[str] = []
    problems: list[str] = []
    for line_no, row in enumerate(rows, start=2):
        ex_id = clean(row.get("ExerciseID"))
        name = clean(row.get("CanonicalName"))
        specialty = clean(row.get("Specialty"))
        if not ex_id:
            problems.append(f"line {line_no}: missing ExerciseID")
        if not name:
            problems.append(f"line {line_no}: {ex_id or '<missing>'} missing CanonicalName")
        if not specialty:
            problems.append(f"line {line_no}: {ex_id or '<missing>'} missing Specialty")
        if clean(row.get("IdentityStatus")).casefold() == "source_review_required" and not quarantine_unresolved:
            problems.append(
                f"line {line_no}: {ex_id or '<missing>'} is source_review_required; "
                "resolve or exclude this identity before importing"
            )
        ids.append(ex_id)

    duplicates = sorted({x for x in ids if x and ids.count(x) > 1})
    if duplicates:
        problems.append(f"duplicate ExerciseID values: {duplicates[:20]}")

    if problems:
        raise ValueError("CSV validation failed:\n- " + "\n- ".join(problems[:100]))


def row_to_values(row: dict[str, str], *, quarantine_unresolved: bool = False) -> dict[str, Any]:
    # Identity labels do not establish clinical approval. New rows without an
    # explicit source approval remain pending; existing stored approval is
    # preserved by the update loop when the incoming source is silent.
    if clean(row.get("IdentityStatus")).casefold() == "source_review_required" and not quarantine_unresolved:
        raise ValueError(
            f"{clean(row.get('ExerciseID')) or '<missing>'} is source_review_required; "
            "resolve or exclude this identity before importing"
        )
    display_name = {
        "en": clean(row.get("NameEN")) or clean(row.get("CanonicalName")),
        "ru": clean(row.get("NameRU")),
        "uz": clean(row.get("NameUZ")),
        "uz-Latn": clean(row.get("NameUZ")),
        "uz-Cyrl": clean(row.get("NameUZCyrl")),
    }
    display_name = {k: v for k, v in display_name.items() if v}

    values: dict[str, Any] = {
        "exercise_id": clean(row.get("ExerciseID")),
        "canonical_name": clean(row.get("CanonicalName")),
        "display_name": display_name or None,
        "specialty": clean(row.get("Specialty")),
        "body_system": clean(row.get("BodySystem")) or None,
        "body_region": clean(row.get("BodyRegion")) or None,
        "category": clean(row.get("Category")) or None,
        "subcategory": clean(row.get("Subcategory")) or None,
        "evidence_level": clean(row.get("EvidenceLevel")) or None,
        "evidence_source": clean(row.get("EvidenceSource")) or None,
        "safety_level": clean(row.get("SafetyLevel")) or None,
        "source_registry": clean(row.get("Specialty")) or None,
        "approval_status": "pending_review",
        "is_active": False,
        "updated_by": "csv_registry_import",
        "change_reason": "Imported/upserted exercise registry CSV; clinical approval is separate",
    }

    # Optional extended columns, supported if present in a later CSV.
    optional_map = {
        "Aliases": ("aliases", "json"),
        "AllowedPhases": ("allowed_phases", "json"),
        "ApplicableConditions": ("applicable_conditions", "json"),
        "Contraindications": ("contraindications", "json"),
        "Precautions": ("precautions", "json"),
        "DefaultSets": ("default_sets", "text"),
        "DefaultReps": ("default_reps", "text"),
        "DefaultHold": ("default_hold", "text"),
        "DefaultFrequency": ("default_frequency", "text"),
        "ProgressionCriteria": ("progression_criteria", "text"),
        "EquipmentNeeded": ("equipment_needed", "json"),
        "SupervisionLevel": ("supervision_level", "text"),
        "DosageRanges": ("dosage_ranges", "json"),
        "EquipmentMaterials": ("equipment_materials", "json"),
        "ExerciseTags": ("exercise_tags", "json"),
        "EvidencePMIDs": ("evidence_pmids", "json"),
        "ICFCodes": ("icf_codes", "json"),
        "ApprovalStatus": ("approval_status", "text"),
        "NextExerciseID": ("next_exercise_id", "text"),
        "PrerequisiteExerciseID": ("prerequisite_exercise_id", "text"),
        "DifficultyRank": ("difficulty_rank", "int"),
        "Version": ("version", "int"),
    }
    for csv_name, (model_name, kind) in optional_map.items():
        if csv_name not in row:
            continue
        raw = clean(row.get(csv_name))
        if not raw:
            continue
        if kind == "json":
            values[model_name] = parse_json_cell(raw)
        elif kind == "int":
            values[model_name] = int(raw)
        else:
            values[model_name] = raw

    values["is_active"] = values["approval_status"] == "approved"

    # Hydrate canonical text from its pinned reviewed asset, not a translation
    # provider or a language fallback. An explicit import must never leave a
    # new canonical row without its already-reviewed instructions.
    from app.core.exercise_text_catalogue import reviewed_exercise_text
    canonical = reviewed_exercise_text().get(values["exercise_id"])
    if canonical is not None:
        values["instructions"] = dict(canonical["instructions"])
    if quarantine_unresolved and clean(row.get("IdentityStatus")).casefold() == "source_review_required":
        values.update(is_active=False, approval_status="pending_review",
                      updated_by="canonical_bootstrap_quarantine",
                      change_reason="Source identity unresolved; retained inactive for clinician review")
    return values


def export_snapshot(db, path: Path) -> None:
    rows = db.query(ExerciseLibrary).order_by(ExerciseLibrary.exercise_id).all()
    fields = [
        "exercise_id",
        "canonical_name",
        "display_name",
        "instructions",
        "aliases",
        "specialty",
        "body_system",
        "body_region",
        "category",
        "subcategory",
        "allowed_phases",
        "applicable_conditions",
        "contraindications",
        "precautions",
        "evidence_level",
        "evidence_source",
        "safety_level",
        "default_sets",
        "default_reps",
        "default_hold",
        "default_frequency",
        "progression_criteria",
        "video_url",
        "thumbnail_url",
        "video_status",
        "equipment_needed",
        "supervision_level",
        "source_registry",
        "quality_score",
        "times_used",
        "is_active",
        "dosage_ranges",
        "equipment_materials",
        "exercise_tags",
        "version",
        "updated_by",
        "change_reason",
        "evidence_pmids",
        "icf_codes",
        "approval_status",
        "next_exercise_id",
        "prerequisite_exercise_id",
        "difficulty_rank",
    ]
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fields)
        writer.writeheader()
        for obj in rows:
            out = {}
            for field in fields:
                value = getattr(obj, field)
                if isinstance(value, (dict, list)):
                    value = json.dumps(value, ensure_ascii=False, separators=(",", ":"))
                out[field] = value
            writer.writerow(out)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--csv", required=True, help="Exercise registry CSV path")
    parser.add_argument("--apply", action="store_true", help="Commit changes")
    parser.add_argument(
        "--deactivate-missing",
        action="store_true",
        help="Mark DB rows absent from CSV inactive. Never deletes rows.",
    )
    parser.add_argument(
        "--snapshot-dir",
        default="registry_backups",
        help="Directory for pre-import DB snapshot CSV",
    )
    args = parser.parse_args()

    csv_path = Path(args.csv).resolve()
    rows = read_rows(csv_path)
    validate_rows(rows)
    incoming = {clean(r["ExerciseID"]): row_to_values(r) for r in rows}
    explicit_approval = {clean(r["ExerciseID"]) for r in rows if clean(r.get("ApprovalStatus"))}

    db = SessionLocal()
    created = updated = unchanged = deactivated = 0

    try:
        existing_rows = db.query(ExerciseLibrary).all()
        existing = {x.exercise_id: x for x in existing_rows}

        for ex_id, values in incoming.items():
            obj = existing.get(ex_id)
            if obj is None:
                created += 1
                if args.apply:
                    db.add(ExerciseLibrary(**values))
                continue

            changed = False
            for field, new_value in values.items():
                if field in {"exercise_id", "version"}:
                    continue
                if field in {"approval_status", "is_active"} and ex_id not in explicit_approval:
                    continue
                old_value = getattr(obj, field)
                # Existing instruction text may be a clinician revision. A CSV
                # import owns identity metadata, not replacement of that text.
                if field == "instructions" and old_value is not None:
                    continue
                if old_value != new_value:
                    changed = True
                    if args.apply:
                        setattr(obj, field, new_value)

            if changed:
                updated += 1
                if args.apply:
                    obj.version = (obj.version or 0) + 1
            else:
                unchanged += 1

        if args.deactivate_missing:
            incoming_ids = set(incoming)
            for obj in existing_rows:
                if obj.exercise_id not in incoming_ids and obj.is_active:
                    deactivated += 1
                    if args.apply:
                        obj.is_active = False
                        obj.updated_by = "csv_registry_import"
                        obj.change_reason = "Deactivated because absent from approved registry CSV"
                        obj.version = (obj.version or 0) + 1

        print(f"CSV rows: {len(rows)}")
        print(f"Current DB rows: {len(existing_rows)}")
        print(f"Would create: {created}")
        print(f"Would update: {updated}")
        print(f"Unchanged: {unchanged}")
        print(f"Would deactivate: {deactivated}")

        if not args.apply:
            db.rollback()
            print("DRY RUN ONLY — no database changes were committed.")
            return

        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        snapshot = Path(args.snapshot_dir) / f"exercise_library_before_{stamp}.csv"
        export_snapshot(db, snapshot)
        print(f"Pre-import snapshot: {snapshot}")

        db.commit()
        refresh_cache(db)

        active_count = db.query(ExerciseLibrary).filter(ExerciseLibrary.is_active.is_(True)).count()
        total_count = db.query(ExerciseLibrary).count()
        print(f"COMMITTED. Active exercises: {active_count}; total rows: {total_count}")

    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


if __name__ == "__main__":
    main()
