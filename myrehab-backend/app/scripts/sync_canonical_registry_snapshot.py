"""Reconcile staging with a hash-pinned snapshot of the approved production catalogue.

This copies existing canonical records, not candidate CSV approval decisions.
Patient records, local primary keys, usage and existing translations are untouched.
Dry run is the default. The caller must keep a destination snapshot before applying.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
from urllib.parse import urlsplit

from sqlalchemy import text

from app.db.database import SessionLocal
from app.models.exercise_library import ExerciseLibrary
from app.core.registry_media_authority import matching_content_review
from app.features.plan_generation.application.registry_naming import validated_registry_name
from app.features.plan_generation.domain.entities import PlanLanguage

LOCALES = {
    "en": PlanLanguage.EN,
    "ru": PlanLanguage.RU,
    "uz-Latn": PlanLanguage.UZ,
    "uz-Cyrl": PlanLanguage.UZ_CYRILLIC,
}
EXCLUDED = {"id", "created_at", "updated_at", "times_used", "last_used_at"}


def load_snapshot(path: Path, expected_sha256: str) -> list[dict]:
    raw = path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != expected_sha256:
        raise ValueError("Canonical snapshot hash mismatch")
    document = json.loads(raw)
    if document.get("database") != "myrehab":
        raise ValueError("Expected an explicitly identified production snapshot")
    rows = document["rows"]
    identities = [r["exercise_id"] for r in rows]
    if not rows or len(set(identities)) != len(identities):
        raise ValueError("Empty or duplicate canonical identities")
    for r in rows:
        if not r.get("is_active") or r.get("approval_status") != "approved":
            raise ValueError(f"Source record is not approved/active: {r['exercise_id']}")
        if not r["exercise_id"] or not r.get("canonical_name"):
            raise ValueError("Missing canonical identity/name")
        names = r.get("display_name") or {}
        for key, language in LOCALES.items():
            if validated_registry_name(names.get(key), language) is None:
                raise ValueError(f"Invalid stored translation: {r['exercise_id']} {key}")
        if r.get("video_url"):
            url = urlsplit(r["video_url"])
            if url.scheme != "https" or not url.hostname or url.query or url.fragment:
                raise ValueError("Media must be an HTTPS URL without embedded credentials")
    return rows


def reconcile(db, rows: list[dict], source_hash: str, *, apply: bool) -> dict:
    if db.get_bind().url.database != "myrehab_staging":
        raise ValueError("Registry synchronization is restricted to staging")
    if db.execute(
        text("SELECT count(*) FROM plan_generation_jobs WHERE status IN ('queued','running')")
    ).scalar():
        raise ValueError("Cannot change the registry during generation")
    existing = {r.exercise_id: r for r in db.query(ExerciseLibrary).with_for_update().all()}
    source = {r["exercise_id"]: r for r in rows}
    if set(existing) - set(source):
        raise ValueError("Destination has additional canonical IDs; review rather than delete")
    columns = {c.name for c in ExerciseLibrary.__table__.columns} - EXCLUDED
    created = linked = unchanged = 0
    for eid, values in source.items():
        row = existing.get(eid)
        if row is None:
            created += 1
            if apply:
                fields = {k: v for k, v in values.items() if k in columns}
                fields.update(
                    updated_by="production_registry_sync",
                    change_reason=f"Existing approved production canonical record; snapshot_sha256={source_hash}",
                )
                new_row = ExerciseLibrary(**fields)
                if new_row.video_url and not matching_content_review(new_row):
                    new_row.video_status = "pending_review"
                db.add(new_row)
            continue
        if values.get("video_status") in {"verified", "pending_review"} and values.get("video_url"):
            if row.video_url and row.video_url != values["video_url"]:
                raise ValueError(f"Conflicting existing media: {eid}")
            target_status = "verified" if matching_content_review(row) else "pending_review"
            if row.video_url != values["video_url"] or row.video_status != target_status:
                linked += 1
                if apply:
                    row.video_url = values["video_url"]
                    row.thumbnail_url = values.get("thumbnail_url")
                    row.video_status = target_status
                    row.version = (row.version or 0) + 1
                    row.updated_by = "production_registry_sync"
                    row.change_reason = (
                        f"Existing production media mapping; snapshot_sha256={source_hash}"
                    )
                continue
        unchanged += 1
    return {
        "source_rows": len(rows),
        "destination_before": len(existing),
        "created": created,
        "existing_video_links_restored": linked,
        "unchanged_existing": unchanged,
        "expected_after": len(existing) + created,
        "apply": apply,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--snapshot", type=Path, required=True)
    parser.add_argument("--sha256", required=True)
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    rows = load_snapshot(args.snapshot, args.sha256)
    with SessionLocal() as db:
        result = reconcile(db, rows, args.sha256, apply=args.apply)
        if args.apply:
            db.flush()
            actual = db.query(ExerciseLibrary).count()
            if actual != result["expected_after"]:
                raise ValueError("Post-write count mismatch; transaction rolled back")
            db.commit()
        else:
            db.rollback()
        print(json.dumps(result))


if __name__ == "__main__":
    main()
