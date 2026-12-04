"""Record the owner's approval of the registry videos, file by file.

Owner, 2026-10-09, verbatim: "I approve the 959 videos for staging".

Root. The reviewed-media gate (app/core/registry_media_authority.py,
`registry_media_review`) binds a registry video only when
`video_content_review` holds an approval naming the row's exact file sha256,
address and exercise text, and `video_status` is `verified`. The only writer
of such a record was one Doctor's decision per video
(app/services/registry_video_review.py), so 0 of the 959 staging videos carried
a review and none could bind, although the owner has approved them.

What this records. For every manifest row (ExerciseID, BlobPath) it checks:
the registry row exists and is active, its `video_url` is exactly
`<media base>/<BlobPath>`, the stored file exists under --media-root and is
not empty, and it measures the file's sha256. Only a row that passes every
check receives a review in the shape `recorded_review` accepts, with
`authority: "owner_decision"`, `reviewed_by: "owner"`, `reviewer_role:
"owner"` and `reviewed_at` the decision date. It is never labelled a clinician
review. A row a clinician already decided about (approved or rejected, for this
exact content) is left as it is. Every other row stays pending and is reported
with its reason. Each recorded approval writes one `audit_logs` row in the same
transaction.

Dry run by default; --apply writes. Re-running is idempotent: a row already
carrying this owner approval for the same content is counted `unchanged`.

Run on the server by the release deploy (never from a workstation):

  docker compose ... run --rm -T --no-deps \
    -v /srv/myrehab/web/media/exercise-videos:/media/exercise-videos:ro \
    --entrypoint python api -m app.scripts.record_owner_video_approval \
    --manifest data/registry-import/exercise_video_manifest.csv \
    --media-root /media/exercise-videos --decision-date 2026-10-09 [--apply]
"""

from __future__ import annotations

import argparse
import csv
import json
from collections import Counter
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

from sqlalchemy.orm import Session

from app.core.registry_media_authority import (
    AVAILABLE_VIDEO_STATUSES,
    current_content_decision,
    exercise_content_fingerprint,
    matching_content_review,
)
from app.models.audit_log import AuditLog
from app.models.exercise_library import ExerciseLibrary
from app.services.registry_video_content import (
    MediaLocationError,
    sha256_of_stream,
    stored_file,
)

OWNER = "owner"
AUTHORITY = "owner_decision"
CONTRACT = "registry-video-owner-approval/v1"
OWNER_STATEMENT = "I approve the 959 videos for staging"


@dataclass
class Outcome:
    exercise_id: str
    result: str  # approved | unchanged | pending
    reason: str | None = None
    content_sha256: str | None = None


@dataclass
class Report:
    outcomes: list[Outcome] = field(default_factory=list)

    def counts(self) -> dict[str, int]:
        return dict(Counter(o.result for o in self.outcomes))

    def pending_reasons(self) -> dict[str, int]:
        return dict(Counter(o.reason for o in self.outcomes if o.result == "pending"))


def read_manifest(path: Path) -> list[tuple[str, str]]:
    with Path(path).open(newline="", encoding="utf-8") as handle:
        rows = [(r["ExerciseID"].strip(), r["BlobPath"].strip()) for r in csv.DictReader(handle)]
    return sorted(rows)


def _hash_file(path: Path) -> tuple[str, int]:
    with path.open("rb") as handle:
        return sha256_of_stream(handle)


def owner_review(row: ExerciseLibrary, decided_at: str) -> dict[str, Any]:
    return {
        "status": "approved",
        "authority": AUTHORITY,
        "reviewed_by": OWNER,
        "reviewer_role": OWNER,
        "reviewed_at": decided_at,
        "video_url": row.video_url,
        "content_sha256": row.video_content_sha256,
        "exercise_fingerprint": exercise_content_fingerprint(row),
        "owner_statement": OWNER_STATEMENT,
        "contract": CONTRACT,
    }


def _check(row: ExerciseLibrary | None, address: str, media_base_url: str, media_root: Path) -> tuple[str | None, str | None]:
    """(failure reason, measured sha256)."""
    if row is None:
        return "registry_row_missing", None
    if not row.is_active:
        return "registry_row_inactive", None
    if row.video_url != address:
        return "video_url_differs_from_manifest", None
    if row.video_status not in AVAILABLE_VIDEO_STATUSES:
        return f"video_status_{row.video_status or 'null'}", None
    try:
        path = stored_file(address, media_base_url=media_base_url, media_root=media_root)
    except MediaLocationError:
        return "address_not_under_media_base", None
    if not path.is_file():
        return "file_missing", None
    try:
        digest, size = _hash_file(path)
    except OSError:
        return "file_unreadable", None
    if size == 0:
        return "file_empty", None
    return None, digest


def record_owner_video_approval(
    db: Session,
    manifest: list[tuple[str, str]],
    *,
    media_base_url: str,
    media_root: Path,
    decision_date: date,
    apply: bool,
) -> Report:
    base = media_base_url.rstrip("/")
    decided_at = datetime(decision_date.year, decision_date.month, decision_date.day, tzinfo=timezone.utc)
    decided_at_text = decided_at.isoformat().replace("+00:00", "Z")
    report = Report()
    for exercise_id, blob_path in manifest:
        row = db.query(ExerciseLibrary).filter(ExerciseLibrary.exercise_id == exercise_id).one_or_none()
        reason, digest = _check(row, f"{base}/{blob_path}", base, Path(media_root))
        if reason is not None:
            report.outcomes.append(Outcome(exercise_id, "pending", reason))
            continue
        hash_before, status_before, review_before = row.video_content_sha256, row.video_status, row.video_content_review
        row.video_content_sha256 = digest
        decision = current_content_decision(row)
        if decision is not None and decision.get("authority") != AUTHORITY:
            # A clinician already decided about exactly this content: theirs stands.
            row.video_content_sha256 = hash_before
            report.outcomes.append(Outcome(exercise_id, "pending" if decision["status"] == "rejected" else "unchanged",
                                           f"clinician_{decision['status']}", digest))
            continue
        if decision is not None and status_before == "verified":
            report.outcomes.append(Outcome(exercise_id, "unchanged", None, digest))
            continue
        row.video_content_review = owner_review(row, decided_at_text)
        row.video_status = "verified" if matching_content_review(row) else "pending_review"
        if not apply:
            row.video_content_sha256, row.video_status, row.video_content_review = hash_before, status_before, review_before
            report.outcomes.append(Outcome(exercise_id, "approved", None, digest))
            continue
        row.version = int(row.version or 0) + 1
        row.updated_by = "owner_decision:2026-10-09-videos"
        row.change_reason = "Owner approval of registry video (owner_decision)"
        db.add(
            AuditLog(
                event_type="registry.video_review.owner_approval",
                actor_id=None,
                actor_role=OWNER,
                resource_type="exercise_video",
                resource_id=row.exercise_id,
                action="approve",
                detail=json.dumps(
                    {
                        "authority": AUTHORITY,
                        "decision_date": decision_date.isoformat(),
                        "owner_statement": OWNER_STATEMENT,
                        "video_url": row.video_url,
                        "content_sha256": digest,
                        "content_sha256_before": hash_before,
                        "video_status": {"before": status_before, "after": row.video_status},
                        "contract": CONTRACT,
                    },
                    sort_keys=True,
                    ensure_ascii=False,
                    separators=(",", ":"),
                ),
                success="true",
            )
        )
        report.outcomes.append(Outcome(exercise_id, "approved", None, digest))
    if apply:
        db.commit()
    else:
        db.rollback()
    return report


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--manifest", required=True)
    parser.add_argument("--media-root", required=True)
    parser.add_argument("--media-base-url", help="defaults to VIDEO_BASE_URL")
    parser.add_argument("--decision-date", required=True, type=date.fromisoformat)
    parser.add_argument("--apply", action="store_true", help="write (default: dry run)")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    from app.services.registry_video_content import configured_media_base_url

    base = (args.media_base_url or configured_media_base_url()).strip()
    if not base or not Path(args.media_root).is_dir():
        print("Need VIDEO_BASE_URL (or --media-base-url) and an existing --media-root directory.")
        return 2
    from app.db.database import SessionLocal

    db = SessionLocal()
    try:
        report = record_owner_video_approval(
            db, read_manifest(Path(args.manifest)), media_base_url=base, media_root=Path(args.media_root),
            decision_date=args.decision_date, apply=args.apply,
        )
    finally:
        db.close()
    print(json.dumps({"mode": "apply" if args.apply else "dry-run", "counts": report.counts(),
                      "pending_reasons": report.pending_reasons(),
                      "pending": [(o.exercise_id, o.reason) for o in report.outcomes if o.result == "pending"]},
                     indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
