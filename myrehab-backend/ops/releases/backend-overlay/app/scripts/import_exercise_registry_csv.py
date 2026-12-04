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
- refuses the whole file, before the database is opened, when a DosageRanges cell is a recorded
  bulk placeholder range (registry_metadata_review): a template nobody reviewed is not a dose
- never replaces stored clinical metadata (the fields registry_clinical_metadata.fill_missing
  owns: phases, conditions, contraindications, precautions, default dose, ranges, equipment,
  supervision, aliases, progression criteria). A file fills such a field only where the stored
  value is NULL, never resurrects a consistency-repair tombstone or an audited deliberate clear,
  and refuses the whole file before any write if maintained source context has drifted; the cells
  it kept are printed. A stored value is replaced only by the audited paths: the admin registry
  update, the registry metadata review, or the pinned source alignment
- absent optional identity headers never erase stored identity fields or display_name languages;
  providing only a subset of language columns preserves the other language keys, and blank cells
  in present optional identity columns do not accidentally clear stored values
- stamps the row (updated_by, change_reason, version) only when it changed a value
- writes a durable typed full-row rollback artifact alongside the compatibility pre-import CSV
  before it changes any row (recording no clinical approval), and aborts before any DB mutation if
  the artifact cannot be written
- never hard-deletes exercises
- optional --deactivate-missing marks absent rows inactive
- preserves video fields because the exercise CSV does not own media
- an approval cell decides approval; it changes availability (is_active) only when this
  import itself grants or removes the approval, and it never activates a row whose latest
  audited availability decision (audit_logs: registry.exercise.update or
  registry.exercise.retired) took it out of use. That row stays inactive until an
  administrator reactivates it
- rows and availability history are read under the registry's own write lease, the one
  every ORM registry writer takes at its first write, so no audited decision can commit
  between what this import read and what it writes
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import os
import tempfile
from datetime import date, datetime, timezone
from decimal import Decimal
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

IDENTITY_SCALAR_COLUMNS: dict[str, str] = {
    "BodySystem": "body_system",
    "BodyRegion": "body_region",
    "Category": "category",
    "Subcategory": "subcategory",
    "EvidenceLevel": "evidence_level",
    "EvidenceSource": "evidence_source",
    "SafetyLevel": "safety_level",
}

DISPLAY_NAME_COLUMNS: dict[str, tuple[str, ...]] = {
    "NameEN": ("en",),
    "NameRU": ("ru",),
    "NameUZ": ("uz", "uz-Latn"),
    "NameUZCyrl": ("uz-Cyrl",),
}

ROLLBACK_CONTRACT = "registry-csv-import-rollback/1"


class SourceContextDriftError(ValueError):
    """The stored row's maintained source context differs from the CSV or pinned source."""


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


def clinical_metadata_fields() -> frozenset[str]:
    """The exercise_library columns that hold clinical metadata: fill_missing's own list.

    One list, read from its owner, so the file import and the pinned metadata fill cannot
    disagree about which stored values a file may not replace.
    """
    from app.services.registry_clinical_metadata import COLUMNS

    return frozenset(field for _, field, _ in COLUMNS)


def _same_numbers(value: Any) -> Any:
    """`30.0` and `30` are one number in a range; a file may spell either."""
    if isinstance(value, float) and value.is_integer():
        return int(value)
    if isinstance(value, dict):
        return {key: _same_numbers(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_same_numbers(item) for item in value]
    return value


def unreviewed_bulk_range_problems(rows: list[dict[str, str]]) -> list[str]:
    """One problem per row whose DosageRanges cell is a recorded bulk placeholder range.

    The recorded placeholders (registry_metadata_review, from the hash-pinned pending record) are
    templates stamped on rows in bulk; generation already treats them as no dose support. A file
    that carries one would store it again, on a new row or over a NULL, with no review and no
    audit row (measured 2026-11-29 on an isolated database: it replaced a source-aligned range,
    exit 0). Row identity does not matter here: the shape itself is what was never reviewed.
    """
    problems: list[str] = []
    known = None
    for line_no, row in enumerate(rows, start=2):
        raw = clean(row.get("DosageRanges"))
        if not raw:
            continue
        try:
            value = json.loads(raw)
            if isinstance(value, str):  # a JSON object written as a JSON string
                value = json.loads(value)
        except (TypeError, ValueError):
            continue  # row_to_values reports an unreadable cell; text that is not JSON matches nothing
        if known is None:
            from app.services.registry_metadata_review import is_known_bulk_placeholder_range as known
        if known(_same_numbers(value)):
            problems.append(
                f"line {line_no}: {clean(row.get('ExerciseID')) or '<missing>'} DosageRanges is a recorded "
                "bulk placeholder range, not a reviewed dose; remove the cell (ranges are set by the "
                "registry metadata review or the pinned source alignment)"
            )
    return problems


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

    problems.extend(unreviewed_bulk_range_problems(rows))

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


# The registry model's own write lease (exercise_library._serialize_registry_identity_writes takes
# it before the first registry write of a transaction and holds it to commit or rollback).
REGISTRY_WRITE_LEASE = "SELECT pg_advisory_xact_lock(1380271954, 31)"


def hold_registry_write_lease(db) -> None:
    """Take the registry write lease now, before this import reads anything it decides on.

    The flush guard would take the same lease only at the first write, after the rows and the
    availability history were read. An administrator's audited withdrawal committed in between
    was then overwritten by a decision made on stale history (measured 2026-11-15, two real
    transactions). Holding it from here, another writer waits until this import commits or rolls
    back and then applies its decision to the imported row; READ COMMITTED lets this import see
    every writer that finished before it. The lease is re-entrant for the guard's own request.
    """
    from sqlalchemy import text

    connection = db.connection()
    if connection.dialect.name == "postgresql":
        connection.execute(text(REGISTRY_WRITE_LEASE))


# The registry's audited availability decisions. Both events are written by existing code; the
# importer only reads them.
AVAILABILITY_UPDATE_EVENT = "registry.exercise.update"  # admin_registry.update_exercise
AVAILABILITY_RETIREMENT_EVENT = "registry.exercise.retired"  # owner retirement, migration v1216


def withdrawn_by_audited_decision(db, exercise_ids) -> set[str]:
    """Exercises whose LATEST audited availability decision took them out of use.

    The audited admin update (admin_registry.update_exercise) is the registry's availability
    authority: each change of is_active is one audit_logs row, event registry.exercise.update,
    whose detail records before and after. The row itself cannot say why it is inactive (never
    approved, un-approved by a file, or withdrawn by an administrator); this history can, and
    needs no second record. A later audited reactivation ends the withdrawal.

    An owner retirement is the same kind of decision under its own event: the row keeps its
    approval and is inactive, and one registry.exercise.retired row records it.
    """
    from app.models.audit_log import AuditLog

    wanted = sorted({str(i) for i in exercise_ids if i})
    latest: dict[str, bool] = {}
    for start in range(0, len(wanted), 500):
        rows = (
            db.query(AuditLog.resource_id, AuditLog.event_type, AuditLog.detail)
            .filter(
                AuditLog.event_type.in_((AVAILABILITY_UPDATE_EVENT, AVAILABILITY_RETIREMENT_EVENT)),
                AuditLog.resource_type == "exercise_library",
                AuditLog.resource_id.in_(wanted[start:start + 500]),
            )
            .order_by(AuditLog.id.asc())
            .all()
        )
        for resource_id, event_type, detail in rows:
            if event_type == AVAILABILITY_RETIREMENT_EVENT:
                latest[resource_id] = False
                continue
            change = (json.loads(detail or "{}").get("changes") or {}).get("is_active")
            if isinstance(change, dict) and isinstance(change.get("after"), bool):
                latest[resource_id] = change["after"]
    return {exercise_id for exercise_id, active in latest.items() if active is False}


# The registry's audited clinical-field writers. All events are written by existing code; the
# importer only reads them so a deliberate audited clear to NULL is never resurrected by CSV.
CLINICAL_AUDIT_EVENTS = (
    AVAILABILITY_UPDATE_EVENT,
    "registry.consistency_repair",
    "registry.metadata.accept",
    "registry.metadata.withdraw",
    "registry.dosage_ranges.source_align",
)


def cleared_clinical_fields_by_audit(
    db, exercise_ids, clinical_fields: frozenset[str]
) -> set[tuple[str, str]]:
    """(exercise_id, field) pairs whose LATEST audited write set the clinical field to NULL.

    Honors existing audit_logs authorities (`registry.exercise.update`, `registry.consistency_repair`,
    `registry.metadata.accept` / `withdraw`, `registry.dosage_ranges.source_align`) without
    inventing a second journal. A later audited write that populates a non-NULL value ends the
    clear (and the stored non-NULL value is already protected from CSV replacement).
    """
    from app.models.audit_log import AuditLog

    wanted = sorted({str(i) for i in exercise_ids if i})
    latest: dict[tuple[str, str], Any] = {}
    for start in range(0, len(wanted), 500):
        rows = (
            db.query(AuditLog.resource_id, AuditLog.detail)
            .filter(
                AuditLog.event_type.in_(CLINICAL_AUDIT_EVENTS),
                AuditLog.resource_type == "exercise_library",
                AuditLog.resource_id.in_(wanted[start:start + 500]),
            )
            .order_by(AuditLog.id.asc())
            .all()
        )
        for resource_id, detail in rows:
            try:
                parsed = json.loads(detail or "{}")
            except (TypeError, ValueError):
                continue
            if not isinstance(parsed, dict):
                continue
            changes = parsed.get("changes")
            if isinstance(changes, dict):
                for field, change in changes.items():
                    if field in clinical_fields and isinstance(change, dict) and "after" in change:
                        latest[(resource_id, field)] = change["after"]
            field_name = parsed.get("field")
            if isinstance(field_name, str) and field_name in clinical_fields and "after" in parsed:
                latest[(resource_id, field_name)] = parsed["after"]
            after_map = parsed.get("after")
            if isinstance(after_map, dict):
                for field, after_val in after_map.items():
                    if field in clinical_fields:
                        latest[(resource_id, field)] = after_val
    return {key for key, after in latest.items() if after is None}


def _merge_display_name(
    existing_display_name: Any,
    raw_row: dict[str, str],
    *,
    blank_ignored: list[str],
) -> Any:
    """Merge only the display_name language columns present and non-blank in the CSV.

    Absent language columns never erase stored keys; providing only NameEN updates 'en' and
    preserves 'ru', 'uz', 'uz-Latn', 'uz-Cyrl' (and any other stored language keys). Explicit
    blank cells in present Name* columns never accidentally clear stored language keys.
    """
    if not any(col in raw_row for col in DISPLAY_NAME_COLUMNS):
        return existing_display_name

    merged = dict(existing_display_name) if isinstance(existing_display_name, dict) else {}
    wrote_any = False
    for csv_col, lang_keys in DISPLAY_NAME_COLUMNS.items():
        if csv_col not in raw_row:
            continue
        val = clean(raw_row.get(csv_col))
        if not val:
            if any(merged.get(k) for k in lang_keys):
                blank_ignored.append(csv_col)
            continue
        for key in lang_keys:
            merged[key] = val
        wrote_any = True
    if not wrote_any:
        return existing_display_name
    return merged or None


def _assert_explicit_source_binding(
    ex_id: str, raw_row: dict[str, str], obj: ExerciseLibrary | None
) -> None:
    """When a CSV row carries SourceContract/SourceContext/SourceSHA256, require exact live match."""
    raw_contract = clean(raw_row.get("SourceContract"))
    raw_context = clean(raw_row.get("SourceContext"))
    raw_sha = clean(raw_row.get("SourceSHA256"))
    if not (raw_contract or raw_context or raw_sha):
        return

    from app.services.registry_metadata_review import SOURCE_CONTRACT, SOURCE_FIELDS, source_digest

    if obj is None:
        raise SourceContextDriftError(
            f"SOURCE_CONTEXT_DRIFT: {ex_id}:row does not exist for source-bound import"
        )
    if raw_contract and raw_contract != SOURCE_CONTRACT:
        raise SourceContextDriftError(
            f"SOURCE_CONTEXT_DRIFT: {ex_id}:unsupported SourceContract {raw_contract!r}"
        )

    expected_digest: str | None = None
    if raw_context:
        try:
            ctx = json.loads(raw_context)
        except (TypeError, ValueError) as exc:
            raise SourceContextDriftError(
                f"SOURCE_CONTEXT_DRIFT: {ex_id}:invalid SourceContext JSON"
            ) from exc
        if not isinstance(ctx, dict) or set(ctx) != set(SOURCE_FIELDS) or ctx.get("exercise_id") != ex_id:
            raise SourceContextDriftError(
                f"SOURCE_CONTEXT_DRIFT: {ex_id}:SourceContext fields or identity mismatch"
            )
        ctx_digest = source_digest(ctx)
        if raw_sha and raw_sha != ctx_digest:
            raise SourceContextDriftError(
                f"SOURCE_CONTEXT_DRIFT: {ex_id}:SourceContext and SourceSHA256 differ"
            )
        expected_digest = ctx_digest
    elif raw_sha:
        if len(raw_sha) != 64 or any(c not in "0123456789abcdef" for c in raw_sha):
            raise SourceContextDriftError(
                f"SOURCE_CONTEXT_DRIFT: {ex_id}:invalid SourceSHA256 format"
            )
        expected_digest = raw_sha
    else:
        raise SourceContextDriftError(
            f"SOURCE_CONTEXT_DRIFT: {ex_id}:SourceContract requires SourceContext or SourceSHA256"
        )

    live_source = {field: getattr(obj, field) for field in SOURCE_FIELDS}
    if source_digest(live_source) != expected_digest:
        raise SourceContextDriftError(
            f"SOURCE_CONTEXT_DRIFT: {ex_id}:live row source context differs from declared CSV source"
        )


def encode_rollback_value(value: Any) -> Any:
    """Lossless typed JSON encoding for full-row rollback artifacts (NULL != '', Decimal/datetime typed)."""
    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    if isinstance(value, Decimal):
        return {"__type__": "decimal", "value": str(value)}
    if isinstance(value, datetime):
        return {"__type__": "datetime", "value": value.isoformat()}
    if isinstance(value, date):
        return {"__type__": "date", "value": value.isoformat()}
    if isinstance(value, (list, tuple)):
        return [encode_rollback_value(item) for item in value]
    if isinstance(value, dict):
        return {str(k): encode_rollback_value(v) for k, v in value.items()}
    raise TypeError(f"Unsupported rollback snapshot value type: {type(value).__name__}")


def decode_rollback_value(value: Any) -> Any:
    """Reverse `encode_rollback_value`, preserving NULL vs empty string and exact scalar types."""
    if isinstance(value, dict) and set(value) == {"__type__", "value"}:
        kind = value["__type__"]
        raw = value["value"]
        if kind == "decimal":
            return Decimal(raw)
        if kind == "datetime":
            return datetime.fromisoformat(raw)
        if kind == "date":
            return date.fromisoformat(raw)
    if isinstance(value, list):
        return [decode_rollback_value(item) for item in value]
    if isinstance(value, dict):
        return {k: decode_rollback_value(v) for k, v in value.items()}
    return value


def _atomic_write_bytes(path: Path, data: bytes) -> None:
    """Write a file durably (temp file + flush + fsync + atomic replace); clean up on failure."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent))
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_path, path)
    except BaseException:
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise


def _allocate_snapshot_paths(snapshot_dir: Path, stamp: str) -> tuple[Path, Path]:
    """Allocate non-colliding compatibility CSV and typed rollback JSON paths."""
    base_name = f"exercise_library_before_{stamp}"
    csv_path = snapshot_dir / f"{base_name}.csv"
    rb_path = snapshot_dir / f"{base_name}.rollback.json"
    seq = 1
    while csv_path.exists() or rb_path.exists():
        csv_path = snapshot_dir / f"{base_name}_{seq}.csv"
        rb_path = snapshot_dir / f"{base_name}_{seq}.rollback.json"
        seq += 1
    return csv_path, rb_path


def export_rollback_snapshot(
    db,
    path: Path,
    *,
    rows: list[ExerciseLibrary] | None = None,
    csv_path: Path | None = None,
    csv_sha256: str | None = None,
    compatibility_csv: Path | None = None,
) -> Path:
    """Write a durable, typed, full-row pre-import rollback artifact covering all ORM columns.

    Preserves SQL NULL vs empty string, exact types (bool, int, Decimal, datetime, JSON, ARRAY),
    and every column on ExerciseLibrary (including id, amount_requirement, video_content_*,
    created_at, updated_at). Records no clinical approval (`clinical_approval: false`).
    """
    ordered = (
        sorted(rows, key=lambda obj: obj.exercise_id)
        if rows is not None
        else db.query(ExerciseLibrary).order_by(ExerciseLibrary.exercise_id).all()
    )
    table_cols = list(ExerciseLibrary.__table__.columns)
    serialized_rows = [
        {col.name: encode_rollback_value(getattr(obj, col.name)) for col in table_cols}
        for obj in ordered
    ]
    rows_canonical = json.dumps(
        serialized_rows, sort_keys=True, separators=(",", ":"), ensure_ascii=False
    ).encode("utf-8")
    payload = {
        "contract": ROLLBACK_CONTRACT,
        "clinical_approval": False,
        "note": "Exact pre-import full-row database state for rollback; records no clinical approval.",
        "created_at": datetime.now(timezone.utc).isoformat(),
        "csv_path": str(csv_path) if csv_path is not None else None,
        "csv_sha256": csv_sha256,
        "compatibility_csv": compatibility_csv.name if compatibility_csv is not None else None,
        "columns": [
            {"name": col.name, "type": str(col.type), "nullable": bool(col.nullable)}
            for col in table_cols
        ],
        "row_count": len(serialized_rows),
        "rows_sha256": hashlib.sha256(rows_canonical).hexdigest(),
        "rows": serialized_rows,
    }
    encoded = json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8")
    _atomic_write_bytes(path, encoded)
    return path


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
    buf = io.StringIO(newline="")
    writer = csv.DictWriter(buf, fieldnames=fields)
    writer.writeheader()
    for obj in rows:
        out = {}
        for field in fields:
            value = getattr(obj, field)
            if isinstance(value, (dict, list)):
                value = json.dumps(value, ensure_ascii=False, separators=(",", ":"))
            out[field] = value
        writer.writerow(out)
    _atomic_write_bytes(path, buf.getvalue().encode("utf-8-sig"))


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
        help="Directory for pre-import DB snapshot CSV and typed rollback artifact",
    )
    args = parser.parse_args()

    csv_path = Path(args.csv).resolve()
    csv_sha256 = hashlib.sha256(csv_path.read_bytes()).hexdigest()
    rows = read_rows(csv_path)
    validate_rows(rows)
    raw_by_id = {clean(r["ExerciseID"]): r for r in rows}
    incoming = {ex_id: row_to_values(raw_row) for ex_id, raw_row in raw_by_id.items()}
    explicit_approval = {ex_id for ex_id, raw_row in raw_by_id.items() if clean(raw_row.get("ApprovalStatus"))}

    clinical_fields = clinical_metadata_fields()
    # The row's own record of who last changed it and why. Written only with a change of value.
    stamp_fields = ("updated_by", "change_reason")
    identity_scalar_model_fields = frozenset(IDENTITY_SCALAR_COLUMNS.values())

    from app.core.exercise_text_catalogue import reviewed_exercise_text
    from app.services.registry_consistency_repairs import (
        RepairError,
        assert_repaired_fill_source,
        compose_repair_guards,
        load_repair_packets,
        source_anchor_fields,
    )

    repairs = compose_repair_guards(load_repair_packets())
    reviewed_text = reviewed_exercise_text()

    db = SessionLocal()
    created = updated = unchanged = deactivated = kept_inactive = 0
    kept_clinical: dict[str, list[str]] = {}
    kept_repaired_null: dict[str, list[str]] = {}
    kept_audited_clear: dict[str, list[str]] = {}
    blank_identity_ignored: dict[str, list[str]] = {}

    try:
        hold_registry_write_lease(db)
        existing_rows = db.query(ExerciseLibrary).all()
        existing = {x.exercise_id: x for x in existing_rows}
        withdrawn = withdrawn_by_audited_decision(db, explicit_approval & existing.keys())
        audited_clears = cleared_clinical_fields_by_audit(
            db, existing.keys() & incoming.keys(), clinical_fields
        )

        # PHASE 1: Plan every create/update/deactivation and run all source-context & repair guards
        # BEFORE writing any rollback artifact or mutating any ORM object. A refused file leaves
        # both the database and snapshot directory untouched.
        planned_creates: list[dict[str, Any]] = []
        planned_updates: list[tuple[ExerciseLibrary, dict[str, Any], dict[str, Any]]] = []
        planned_deactivations: list[ExerciseLibrary] = []

        for ex_id, values in incoming.items():
            raw_row = raw_by_id[ex_id]
            obj = existing.get(ex_id)
            _assert_explicit_source_binding(ex_id, raw_row, obj)

            if obj is None:
                created += 1
                planned_creates.append(values)
                continue

            row_updates: dict[str, Any] = {}
            planned_clinical_fills: dict[str, Any] = {}
            row_blank_ignored: list[str] = []

            # AN APPROVAL FILE DECIDES APPROVAL, NOT THE AVAILABILITY OF A ROW IT DOES NOT APPROVE.
            # row_to_values derives is_active from the approval cell, which is right for a row
            # this import approves (first approval) or un-approves. For a row whose stored
            # approval the file merely repeats, availability belongs to whoever set it: an
            # approved row an administrator deactivated (admin_registry.update_exercise:
            # audited, versioned) was re-offered by any file still saying "approved", with no
            # audit row (measured 2026-11-15 on a migrated database: a file written before the
            # deactivation reactivated the row). Reactivation is the administrator's audited update.
            approval_repeated = obj.approval_status == values["approval_status"]
            repair = repairs.get(ex_id)
            stored_repair_source = (
                {
                    "exercise_id": obj.exercise_id,
                    **{anchor: getattr(obj, anchor) for anchor in source_anchor_fields(repair)},
                }
                if repair is not None
                else None
            )

            # 1. Optional scalar identity columns: absent header must not write stored fields;
            #    present blank cell follows the non-clearing contract (never erases stored values
            #    or conflates NULL vs empty string).
            for csv_col, model_field in IDENTITY_SCALAR_COLUMNS.items():
                if csv_col not in raw_row:
                    continue
                cell = clean(raw_row.get(csv_col))
                old_value = getattr(obj, model_field)
                if not cell:
                    if old_value is not None:
                        row_blank_ignored.append(model_field)
                    continue
                if old_value != cell:
                    row_updates[model_field] = cell

            # 2. Display name: merge only present non-blank language columns so sparse CSVs or
            #    English-only updates preserve all other stored language keys.
            merged_display = _merge_display_name(
                obj.display_name, raw_row, blank_ignored=row_blank_ignored
            )
            if merged_display != obj.display_name:
                row_updates["display_name"] = merged_display

            # 3. Remaining fields from row_to_values (required identity, approval/availability,
            #    non-clinical optional fields, instructions, and clinical metadata).
            for field, new_value in values.items():
                if (
                    field in {"exercise_id", "version", "display_name"}
                    or field in stamp_fields
                    or field in identity_scalar_model_fields
                ):
                    continue
                if field == "source_registry":
                    if obj.specialty != values["specialty"] or obj.source_registry is None:
                        if obj.source_registry != new_value:
                            row_updates[field] = new_value
                    continue
                if field in {"approval_status", "is_active"} and ex_id not in explicit_approval:
                    continue
                # ...and a file never activates a row an audited decision took out of use, whatever the
                # approval did in between: un-approving and re-approving by file used to end
                # the withdrawal (measured 2026-11-15). Taking a row out of use stays allowed.
                if field == "is_active" and (approval_repeated or (new_value is True and ex_id in withdrawn)):
                    if getattr(obj, field) != new_value:
                        kept_inactive += 1
                    continue
                old_value = getattr(obj, field)
                # Existing instruction text may be a clinician revision. A CSV
                # import owns identity metadata, not replacement of that text.
                if field == "instructions" and old_value is not None:
                    continue
                # STORED CLINICAL METADATA IS NOT A FILE'S TO REPLACE. A range, a contraindication
                # or a default dose already on the row may be a clinician's audited edit, a
                # reviewed value or a source-aligned one; the row cannot say which, and this
                # import writes no audit row. The rule is fill_missing's: write only where the
                # stored value is NULL, never resurrect a consistency-repair tombstone or audited
                # deliberate clear, and refuse when maintained source context has changed.
                if field in clinical_fields:
                    if old_value is not None:
                        if old_value != new_value:
                            kept_clinical.setdefault(ex_id, []).append(field)
                        continue
                    if repair is not None:
                        assert_repaired_fill_source(stored_repair_source, repair)
                        if field in repair["after"]:
                            if repair["after"][field] is None:
                                kept_repaired_null.setdefault(ex_id, []).append(field)
                                continue
                            if (
                                repair["before"].get(field) is not None
                                and new_value == repair["before"][field]
                                and new_value != repair["after"][field]
                            ):
                                raise RepairError(
                                    f"REGISTRY_REPAIR_FILL_SOURCE_DRIFT: {ex_id}:{field} carries superseded pre-repair value"
                                )
                    if (ex_id, field) in audited_clears:
                        kept_audited_clear.setdefault(ex_id, []).append(field)
                        continue
                    if old_value != new_value:
                        planned_clinical_fills[field] = new_value
                        row_updates[field] = new_value
                    continue
                if old_value != new_value:
                    row_updates[field] = new_value

            if row_blank_ignored:
                blank_identity_ignored[ex_id] = row_blank_ignored

            # Source-context drift guards whenever a CSV attempts to NULL-fill clinical metadata.
            if planned_clinical_fills:
                if repair is not None:
                    effective_source = {
                        **stored_repair_source,
                        **{k: v for k, v in row_updates.items() if k in stored_repair_source},
                    }
                    assert_repaired_fill_source(effective_source, repair)
                canonical_entry = reviewed_text.get(ex_id)
                if (
                    canonical_entry is not None
                    and obj.instructions is not None
                    and obj.instructions != canonical_entry["instructions"]
                ):
                    raise SourceContextDriftError(
                        f"SOURCE_CONTEXT_DRIFT: {ex_id}:instructions differs from reviewed canonical "
                        f"source; refusing to apply clinical metadata {sorted(planned_clinical_fills)}"
                    )
                if values["canonical_name"] != obj.canonical_name or values["specialty"] != obj.specialty:
                    raise SourceContextDriftError(
                        f"SOURCE_CONTEXT_DRIFT: {ex_id}:identity context differs from stored row; "
                        f"refusing to apply clinical metadata {sorted(planned_clinical_fills)}"
                    )

            if row_updates:
                updated += 1
                planned_updates.append((obj, row_updates, values))
            else:
                unchanged += 1

        if args.deactivate_missing:
            incoming_ids = set(incoming)
            for obj in existing_rows:
                if obj.exercise_id not in incoming_ids and obj.is_active:
                    deactivated += 1
                    planned_deactivations.append(obj)

        print(f"CSV rows: {len(rows)}")
        print(f"Current DB rows: {len(existing_rows)}")
        print(f"Would create: {created}")
        print(f"Would update: {updated}")
        print(f"Unchanged: {unchanged}")
        print(f"Would deactivate: {deactivated}")
        print(f"Availability kept as stored (approval repeated, or taken out of use by an audited decision): {kept_inactive}")
        print(
            "Stored clinical metadata kept (the file differs; a stored value is replaced only by an "
            f"audited update, review or source alignment): {sum(map(len, kept_clinical.values()))} "
            f"cell(s) on {len(kept_clinical)} row(s)"
        )
        for ex_id in sorted(kept_clinical)[:50]:
            print(f"  kept {ex_id}: {', '.join(kept_clinical[ex_id])}")
        if len(kept_clinical) > 50:
            print(f"  ... and {len(kept_clinical) - 50} more row(s)")
        if kept_repaired_null:
            print(
                "Consistency-repair cleared clinical metadata kept NULL (tombstone not resurrected): "
                f"{sum(map(len, kept_repaired_null.values()))} cell(s) on {len(kept_repaired_null)} row(s)"
            )
            for ex_id in sorted(kept_repaired_null)[:50]:
                print(f"  tombstone {ex_id}: {', '.join(kept_repaired_null[ex_id])}")
        if kept_audited_clear:
            print(
                "Audited cleared clinical metadata kept NULL (not resurrected): "
                f"{sum(map(len, kept_audited_clear.values()))} cell(s) on {len(kept_audited_clear)} row(s)"
            )
            for ex_id in sorted(kept_audited_clear)[:50]:
                print(f"  cleared {ex_id}: {', '.join(kept_audited_clear[ex_id])}")
        if blank_identity_ignored:
            print(
                "Blank identity cells ignored (stored value kept; blank cells do not clear stored fields): "
                f"{sum(map(len, blank_identity_ignored.values()))} cell(s) on {len(blank_identity_ignored)} row(s)"
            )

        if not args.apply:
            db.rollback()
            print("DRY RUN ONLY — no database changes were committed.")
            return

        # PHASE 2: Write durable typed full-row rollback artifact alongside compatibility CSV
        # BEFORE ANY DB MUTATION. If either write fails, abort cleanly with zero DB changes.
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        snapshot, rollback_snapshot = _allocate_snapshot_paths(Path(args.snapshot_dir), stamp)
        export_rollback_snapshot(
            db,
            rollback_snapshot,
            rows=existing_rows,
            csv_path=csv_path,
            csv_sha256=csv_sha256,
            compatibility_csv=snapshot,
        )
        export_snapshot(db, snapshot)

        # PHASE 3: Apply planned mutations to the ORM session and commit.
        for values in planned_creates:
            db.add(ExerciseLibrary(**values))

        for obj, row_updates, values in planned_updates:
            for field, new_value in row_updates.items():
                setattr(obj, field, new_value)
            # The actor and reason are this import's only when it changed a value. Stamped
            # on every listed row, they replaced the record of the last real writer on rows
            # the import left alone (and moved the version with it).
            for field in stamp_fields:
                setattr(obj, field, values[field])
            obj.version = (obj.version or 0) + 1

        for obj in planned_deactivations:
            obj.is_active = False
            obj.updated_by = "csv_registry_import"
            obj.change_reason = "Deactivated because absent from approved registry CSV"
            obj.version = (obj.version or 0) + 1

        print(f"Pre-import snapshot: {snapshot}")
        print(f"Pre-import rollback artifact: {rollback_snapshot}")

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
