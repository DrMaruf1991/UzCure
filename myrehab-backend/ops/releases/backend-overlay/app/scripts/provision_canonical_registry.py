"""Provision the pinned catalogue separately from schema migrations.

Existing rows, clinical edits and subsequent approvals are never overwritten.
Unresolved incoming identities are retained inactive/pending_review. Schema head
alone is not catalogue readiness: --check exits nonzero for missing identities,
empty eligibility, invalid active approval states or incomplete offerable text.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path

from sqlalchemy import text

from app.core.exercise_text_catalogue import LOCALES, reviewed_exercise_text
from app.db.database import SessionLocal
from app.models.exercise_library import ExerciseLibrary
from app.scripts.import_exercise_registry_csv import read_rows, row_to_values, validate_rows

CATALOGUE_PATH = (
    Path(__file__).resolve().parents[2] / "data/registry-import/exercise_registry_v5_2461.csv"
)
# v2 (2026-10-06): exercise_registry_v5_2461.csv carries the reviewed names after every text migration
# (app.core.exercise_text_catalogue: v1143 + v1156 + v1185), so PD_BOXING_001 and PD_PWR_MOVES_001 have
# the corrected Russian/Uzbek names; host 6a240767 pinned the v1143-only bytes (ac89f49f...).
CATALOGUE_SHA256 = "f4d4d8e07cc40f09202f15e351299131832cf3f38457ba5859eea749ad507753"


def source_rows():
    if hashlib.sha256(CATALOGUE_PATH.read_bytes()).hexdigest() != CATALOGUE_SHA256:
        raise ValueError("Canonical registry bootstrap hash mismatch")
    rows = read_rows(CATALOGUE_PATH)
    validate_rows(rows, quarantine_unresolved=True)
    if {row["ExerciseID"] for row in rows} != set(reviewed_exercise_text()):
        raise ValueError("Canonical identity and reviewed-text catalogues differ")
    return rows


def inspect_readiness(rows, source):
    expected = {row["ExerciseID"] for row in source}
    by_id = {row.exercise_id: row for row in rows}
    errors = [
        {"kind": "missing_canonical_identity", "id": eid} for eid in sorted(expected - by_id.keys())
    ]
    active_approved = 0
    quarantined = 0
    for eid in sorted(expected & by_id.keys()):
        row = by_id[eid]
        if not row.is_active:
            quarantined += row.approval_status == "pending_review"
            continue
        if row.approval_status in ("pending_review", "rejected"):
            # Stored activity alone is not clinical eligibility. These rows are
            # retained but excluded by the active AND approved offering rule.
            quarantined += 1
            continue
        if row.approval_status != "approved":
            errors.append({"kind": "active_identity_not_approved", "id": eid})
            continue
        active_approved += 1
        for field in ("display_name", "instructions"):
            saved = getattr(row, field, None)
            if not isinstance(saved, dict) or any(
                not isinstance(saved.get(locale), str) or not saved[locale].strip()
                for locale in LOCALES
            ):
                errors.append({"kind": "incomplete_active_" + field, "id": eid})
    if not active_approved:
        errors.append(
            {
                "kind": "approval_required",
                "detail": "No active canonical rows with stored approval; provisioning is not clinical approval",
            }
        )
    return {
        "catalogue_ready": not errors,
        "expected_identities": len(expected),
        "present_identities": len(expected & by_id.keys()),
        "active_approved": active_approved,
        "quarantined": quarantined,
        "catalogue_hash": CATALOGUE_SHA256,
        "errors": errors,
    }


def provision(db, *, bootstrap_empty=False):
    source = source_rows()
    # Serialize simultaneous process starts; transactions own and release the
    # lock. This command never uses the patient/job queue or provider services.
    if db.get_bind().dialect.name == "postgresql":
        db.execute(text("SELECT pg_advisory_xact_lock(20261001, 114043)"))
    existing = db.query(ExerciseLibrary).all()
    by_id = {row.exercise_id: row for row in existing}
    created = 0
    if not bootstrap_empty or not existing:
        for source_row in source:
            if source_row["ExerciseID"] in by_id:
                continue
            values = row_to_values(source_row, quarantine_unresolved=True)
            values["video_status"] = "unavailable"
            if values["updated_by"] != "canonical_bootstrap_quarantine":
                values["updated_by"] = "canonical_bootstrap_pending_review"
                values["change_reason"] = (
                    "Pinned identity/text imported; no clinical approval supplied"
                )
            row = ExerciseLibrary(**values)
            db.add(row)
            by_id[row.exercise_id] = row
            created += 1
        db.flush()
    result = inspect_readiness(list(by_id.values()), source)
    result["created"] = created
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--check", action="store_true")
    mode.add_argument("--bootstrap-empty", action="store_true")
    mode.add_argument(
        "--apply",
        action="store_true",
        help="Insert missing pinned identities; never update an existing row",
    )
    args = parser.parse_args()
    with SessionLocal() as db:
        if args.check:
            result = inspect_readiness(db.query(ExerciseLibrary).all(), source_rows())
        else:
            result = provision(db, bootstrap_empty=args.bootstrap_empty)
        # Persist the pending catalogue even when clinical approval is absent.
        # Readiness remains a separate truthful failure, never an implied signoff.
        if not args.check:
            db.commit()
        else:
            db.rollback()
    print(json.dumps(result))
    if not result["catalogue_ready"]:
        raise SystemExit(2)


if __name__ == "__main__":
    main()
