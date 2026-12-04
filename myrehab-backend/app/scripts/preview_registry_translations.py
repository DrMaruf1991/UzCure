"""Reconcile existing approved registry names; dry-run unless --apply is given.

Only display names and their change-audit fields are updated. New IDs are never
admitted, absent rows never deactivated, and approval/media/clinical data stay
unchanged. The versioned CSV is the translation source, not a new approval.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from app.features.plan_generation.application.registry_naming import validated_registry_name
from app.features.plan_generation.domain.entities import PlanLanguage

_LOCALES = {
    "en": ("NameEN", PlanLanguage.EN),
    "ru": ("NameRU", PlanLanguage.RU),
    "uz-Latn": ("NameUZ", PlanLanguage.UZ),
    "uz-Cyrl": ("NameUZCyrl", PlanLanguage.UZ_CYRILLIC),
}


def preview_reconciliation(
    existing: list[dict[str, Any]], source: list[dict[str, str]]
) -> dict[str, Any]:
    """Propose only names for existing approved IDs; preserve every other field."""
    by_id: dict[str, dict[str, str]] = {}
    for row in source:
        identifier = str(row.get("ExerciseID") or "").strip()
        if not identifier or identifier in by_id:
            raise ValueError("Source exercise IDs must be nonempty and unique")
        by_id[identifier] = row
    existing_ids = [row.get("exercise_id") for row in existing]
    if any(not identifier for identifier in existing_ids) or len(set(existing_ids)) != len(
        existing_ids
    ):
        raise ValueError("Existing exercise IDs must be nonempty and unique")
    proposals, rejected, skipped = [], [], []
    for row in existing:
        identifier = row["exercise_id"]
        source_row = by_id.get(identifier)
        if source_row is None or row.get("approval_status") != "approved":
            skipped.append(identifier)
            continue
        names = dict(row.get("display_name") or {})
        updates = {}
        for locale, (column, language) in _LOCALES.items():
            raw = source_row.get(column)
            valid = validated_registry_name(raw, language)
            if valid is None:
                rejected.append(
                    {
                        "exercise_id": identifier,
                        "locale": locale,
                        "reason": "missing_or_invalid_source_translation",
                    }
                )
                continue
            if names.get(locale) != valid:
                updates[locale] = valid
            if locale == "uz-Latn" and names.get("uz") != valid:
                updates["uz"] = valid
        if updates:
            proposals.append(
                {
                    "exercise_id": identifier,
                    "before": names,
                    "proposed_display_name": {**names, **updates},
                    "changed_locales": sorted(updates),
                }
            )
    return {
        "mode": "dry_run",
        "source_review_provenance": "Repository commit a809eb7e labels these four-language names reviewed; this operation does not approve exercises",
        "existing_rows": len(existing),
        "source_rows": len(source),
        "new_source_ids_not_admitted": sorted(set(by_id) - set(existing_ids)),
        "proposals": proposals,
        "rejected": rejected,
        "skipped_existing_ids": skipped,
    }


def apply_reconciliation(db: Any, report: dict[str, Any], *, source_sha256: str) -> int:
    """Atomically apply a preview to matching unchanged rows; never upsert.

    Caller owns the transaction. Validation/optimistic comparison precedes every
    mutation; cache refresh belongs after the caller commits successfully.
    """
    from app.models.exercise_library import ExerciseLibrary

    if report["rejected"]:
        raise ValueError("Every existing approved source row must pass four-language validation")
    if len(source_sha256) != 64 or any(ch not in "0123456789abcdef" for ch in source_sha256):
        raise ValueError("A SHA-256 source hash is required")
    planned = []
    for proposal in report["proposals"]:
        row = (
            db.query(ExerciseLibrary)
            .filter(ExerciseLibrary.exercise_id == proposal["exercise_id"])
            .with_for_update()
            .one_or_none()
        )
        if (
            row is None
            or row.approval_status != "approved"
            or (row.display_name or {}) != proposal["before"]
        ):
            raise ValueError(f"Registry row changed or disappeared: {proposal['exercise_id']}")
        planned.append((row, proposal))
    for row, proposal in planned:
        row.display_name = dict(proposal["proposed_display_name"])
        row.version = (row.version or 0) + 1
        row.updated_at = datetime.now(timezone.utc)
        row.updated_by = "registry_translation_reconciliation"
        row.change_reason = (
            f"Existing-row translation reconciliation; source_sha256={source_sha256}"
        )
    db.flush()
    return len(planned)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--csv", type=Path, required=True)
    parser.add_argument(
        "--existing-json", type=Path, help="Offline dry-run capture; incompatible with --apply"
    )
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    with args.csv.open(encoding="utf-8-sig", newline="") as handle:
        source = list(csv.DictReader(handle))
    if args.existing_json and args.apply:
        parser.error(
            "--existing-json is for offline preview only; --apply reads current database rows"
        )
    source_hash = hashlib.sha256(args.csv.read_bytes()).hexdigest()
    if args.existing_json:
        captured = json.loads(args.existing_json.read_text(encoding="utf-8"))
        existing = captured["rows"] if isinstance(captured, dict) else captured
        report = preview_reconciliation(existing, source)
        report["existing_capture_sha256"] = hashlib.sha256(
            args.existing_json.read_bytes()
        ).hexdigest()
        report["source_sha256"] = source_hash
        args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        return
    from app.db.database import SessionLocal
    from app.models.exercise_library import ExerciseLibrary
    from app.services.db_exercise_registry import refresh_cache

    with SessionLocal() as db:
        with db.begin():
            existing = [
                {
                    "exercise_id": row.exercise_id,
                    "approval_status": row.approval_status,
                    "display_name": row.display_name,
                }
                for row in db.query(ExerciseLibrary).all()
            ]
            report = preview_reconciliation(existing, source)
            report["source_sha256"] = source_hash
            # Persist the old/new change packet before a write transaction can commit.
            args.output.write_text(
                json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
            )
            if args.apply:
                report["changed_rows"] = apply_reconciliation(db, report, source_sha256=source_hash)
        if args.apply:
            report["mode"] = "applied"
            try:
                refresh_cache(db)
                report["cache"] = (
                    "Current process refreshed; other workers observe updated_at within existing 300s TTL"
                )
            finally:
                args.output.write_text(
                    json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
                )


if __name__ == "__main__":
    main()
