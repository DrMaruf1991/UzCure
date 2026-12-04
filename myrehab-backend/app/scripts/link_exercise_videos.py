"""Attach Azure-hosted exercise videos to ExerciseLibrary rows.

Usage from the backend directory:
  python -m app.scripts.link_exercise_videos --manifest PATH
  python -m app.scripts.link_exercise_videos --manifest PATH --apply

The exercise CSV deliberately does not own media (see import_exercise_registry_csv
docstring), so video linkage lives here instead.

WHY A COMMITTED MANIFEST rather than listing the container at runtime:
the app container holds no storage credentials, and we do not want to give it
any. The manifest is generated out-of-band from the live container listing and
shipped with the image, so this script needs nothing but the database.

The manifest establishes an asset address, never its clinical correspondence.
New or changed links remain pending_review. Only an existing recorded content
review for the exact asset and current exercise can retain verified status.
This importer does not issue, infer, or fabricate a clinical review.
"""

from __future__ import annotations

import argparse
import csv
import os
from pathlib import Path

from app.db.database import SessionLocal
from app.models.exercise_library import ExerciseLibrary
from app.services.db_exercise_registry import refresh_cache


def read_manifest(path: Path) -> list[dict[str, str]]:
    with path.open(encoding="utf-8-sig", newline="") as f:
        rows = list(csv.DictReader(f))
    if not rows:
        raise ValueError("Manifest has no rows.")
    required = {"ExerciseID", "BlobPath"}
    missing = required - set(rows[0].keys())
    if missing:
        raise ValueError(f"Manifest missing columns: {sorted(missing)}")
    seen: set[str] = set()
    for i, r in enumerate(rows, start=2):
        eid = (r.get("ExerciseID") or "").strip()
        blob = (r.get("BlobPath") or "").strip()
        if not eid or not blob:
            raise ValueError(f"line {i}: blank ExerciseID or BlobPath")
        if eid in seen:
            raise ValueError(f"line {i}: duplicate ExerciseID {eid!r}")
        seen.add(eid)
    return rows


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--manifest", required=True, type=Path)
    p.add_argument("--apply", action="store_true", help="write changes (default: dry run)")
    return p


def main() -> None:
    args = build_parser().parse_args()
    rows = read_manifest(args.manifest)

    base = (os.getenv("VIDEO_BASE_URL") or "").rstrip("/")
    if not base:
        # Refuse rather than write URLs that cannot resolve. See module docstring.
        print("VIDEO_BASE_URL is not set — refusing to link videos.")
        print("Set it to the public base of the container, e.g.")
        print("  https://myrehabvideos.blob.core.windows.net/exercise-videos")
        raise SystemExit(2)

    db = SessionLocal()
    try:
        existing = {e.exercise_id: e for e in db.query(ExerciseLibrary).all()}
        linked = unchanged = missing = 0
        missing_ids: list[str] = []

        for r in rows:
            eid = r["ExerciseID"].strip()
            url = f"{base}/{r['BlobPath'].strip()}"
            obj = existing.get(eid)
            if obj is None:
                missing += 1
                missing_ids.append(eid)
                continue
            from app.core.registry_media_authority import registry_media_review
            reviewed = registry_media_review(obj) if obj.video_url == url else None
            status = "verified" if reviewed else "pending_review"
            if obj.video_url == url and obj.video_status == status:
                unchanged += 1
                continue
            linked += 1
            if args.apply:
                if obj.video_url != url:
                    obj.video_content_sha256 = None
                    obj.video_content_review = None
                obj.video_url = url
                obj.video_status = status
                obj.updated_by = "video_manifest_link"
                obj.change_reason = "Linked manifest asset; content association requires recorded Doctor review"
                obj.version = (obj.version or 0) + 1

        print(f"Manifest rows: {len(rows)}")
        print(f"DB exercises: {len(existing)}")
        print(f"Would link: {linked}" if not args.apply else f"Linked: {linked}")
        print(f"Already correct: {unchanged}")
        print(f"Manifest ids absent from DB: {missing}")
        if missing_ids:
            print("  e.g. " + ", ".join(missing_ids[:10]))

        if args.apply:
            db.commit()
            # refresh_cache REQUIRES the session (db_exercise_registry.py:76).
            # Calling it bare raised TypeError *after* the commit had already
            # succeeded, so the run linked all 1,014 rows correctly and then
            # exited 1 — start.sh logged "video linkage FAILED" for a run that
            # had in fact worked. A false failure is worse than a real one: it
            # invites a re-run and hides that the data is already correct.
            refresh_cache(db)
            print("Committed; exercise cache refreshed.")
        else:
            print("Dry run — no changes written. Re-run with --apply.")
    finally:
        db.close()


if __name__ == "__main__":
    main()
