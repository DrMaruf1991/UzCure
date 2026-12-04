"""The registry video content review: the queue, and one Doctor's recorded decision.

Root (audit D-17, verified on staging 2026-10-01). The reviewed-media gate
(app/core/registry_media_authority.py) binds a registry video only when
`video_content_review` holds an approval naming the row's exact file hash,
address and exercise text. Nothing could record one: the only writer of
`video_content_review` (app/scripts/link_exercise_videos.py) cleared it. So
0 of the 959 verified staging videos could ever bind, against 50 of 62 bound
bindings before the gate. The gate was built and its input never produced.

Who decides. A verified Doctor (`require_verified_doctor`): the decision is a
clinical attestation that this video demonstrates this exercise. The system
administrator is refused, as by every clinical guard (app/api/RBAC_GUIDE.md,
"System administration is not clinical access"); the admin registry routes
administer catalogue rows, they do not attest clinical content.

What is recorded, and from where. Only server-read values: the stored file
hash (`video_content_sha256`, measured by app/services/registry_video_content.py),
the stored address, and the exercise fingerprint computed here from the
stored text. The client sends its decision, a reason, and the revision it was
shown; never a hash, an address or a fingerprint. The record has exactly the
shape `recorded_review` accepts, so an approval binds and a rejection does not.

Concurrency. The row is locked (SELECT ... FOR UPDATE) and the decision is
compare-and-set against the revision the reviewer saw: the file, its address,
the exercise text and any decision already recorded. A decision about content
the reviewer did not see is refused, never silently applied. Repeating the
same decision on the same content is answered as a replay and writes nothing.

Every recorded decision writes one row to the security audit log in the same
transaction as the decision itself.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections import Counter
from datetime import datetime, timezone
from typing import Any, Iterable

from sqlalchemy.orm import Session

from app.core.registry_media_authority import (
    AVAILABLE_VIDEO_STATUSES,
    REVIEW_DECISIONS,
    current_content_decision,
    exercise_content_fingerprint,
    matching_content_review,
)
from app.models.audit_log import AuditLog
from app.models.exercise_library import ExerciseLibrary

#: Version of the recorded decision's shape, carried in every record.
REVIEW_CONTRACT = "registry-video-content-review/v1"

#: Review states of one eligible video.
#:   hash_missing  the file has not been measured; no decision can name it
#:   pending       measured, never decided
#:   stale         a decision exists for other bytes, address or exercise text
#:   approved      a current approval: the video binds
#:   rejected      a current rejection: the video is neither bound nor offered
AWAITING_STATES = ("pending", "stale", "hash_missing")
QUEUE_STATES = ("awaiting", *AWAITING_STATES, "approved", "rejected", "all")

DECISION_STATUS = {"approve": "approved", "reject": "rejected"}

_SHA = re.compile(r"^[0-9a-f]{64}$")


class VideoReviewNotFound(LookupError):
    """No active registry row with a watchable video has this exercise id."""


class VideoReviewHashMissing(ValueError):
    """The file has not been measured, so no decision can name its content."""


class VideoReviewChanged(ValueError):
    """The content or its decision changed after the reviewer was shown it."""

    def __init__(self, item: dict[str, Any]):
        super().__init__("the video, the exercise or its review changed")
        self.item = item


def _eligible(row: ExerciseLibrary | None) -> bool:
    return bool(
        row is not None
        and row.is_active
        and isinstance(row.video_url, str)
        and row.video_url.strip()
        and row.video_status in AVAILABLE_VIDEO_STATUSES
    )


def _hash_recorded(row: ExerciseLibrary) -> bool:
    return isinstance(row.video_content_sha256, str) and bool(_SHA.fullmatch(row.video_content_sha256))


def review_state(row: ExerciseLibrary) -> str:
    if not _hash_recorded(row):
        return "hash_missing"
    decision = current_content_decision(row)
    if decision is not None:
        return decision["status"]
    review = row.video_content_review
    if isinstance(review, dict) and review.get("status") in REVIEW_DECISIONS:
        return "stale"
    return "pending"


def review_revision(row: ExerciseLibrary) -> str:
    """What the reviewer was shown: file, address, exercise text and decision."""
    material = json.dumps(
        {
            "video_url": row.video_url,
            "video_status": row.video_status,
            "content_sha256": row.video_content_sha256,
            "exercise_fingerprint": exercise_content_fingerprint(row),
            "review": row.video_content_review,
        },
        sort_keys=True,
        ensure_ascii=False,
        separators=(",", ":"),
        default=str,
    )
    return hashlib.sha256(material.encode("utf-8")).hexdigest()[:32]


def _texts(value: Any) -> dict[str, str]:
    if not isinstance(value, dict):
        return {}
    return {str(k): v for k, v in value.items() if isinstance(v, str)}


def review_playback(row: ExerciseLibrary, playback_base: str | None = None) -> tuple[str | None, str]:
    """The reviewer's playback: the managed review endpoint, or the explicit reason there is none.

    Never the stored address. That address is still served anonymously by the
    static media alias, so publishing it handed every reviewer a playable copy
    with no source authority (P3 queue/review projection root, 2026-10-08).
    The endpoint re-evaluates the clinic reviewer's current source rights for
    the admitted managed object on every request and every chunk.
    """
    from app.features.plan_generation.infrastructure.catalogue_media import (
        STORAGE_UNAVAILABLE,
        review_playback_path,
    )

    if not getattr(row, "video_managed_object_id", None):
        return None, STORAGE_UNAVAILABLE
    path = review_playback_path(row.exercise_id)
    return ((playback_base.rstrip("/") + path) if playback_base else path), "managed"


def queue_item(row: ExerciseLibrary, playback_base: str | None = None) -> dict[str, Any]:
    state = review_state(row)
    review = row.video_content_review if isinstance(row.video_content_review, dict) else None
    decision = None
    if review is not None and review.get("status") in REVIEW_DECISIONS:
        decision = {
            "status": review.get("status"),
            "reviewed_by": review.get("reviewed_by"),
            "reviewed_at": review.get("reviewed_at"),
            "reason": review.get("reason"),
            "current": state in REVIEW_DECISIONS,
        }
    conditions = row.applicable_conditions if isinstance(row.applicable_conditions, list) else []
    playback, playback_state = review_playback(row, playback_base)
    return {
        "exercise_id": row.exercise_id,
        "canonical_name": row.canonical_name,
        "display_name": _texts(row.display_name),
        "instructions": _texts(row.instructions),
        "specialty": row.specialty,
        "body_region": row.body_region,
        "category": row.category,
        "applicable_conditions": [str(c) for c in conditions if isinstance(c, str)],
        # Both fields carry the managed endpoint (or None with playback_state):
        # clients that fall back from playback_url to video_url never reach the
        # raw static alias either.
        "video_url": playback,
        "playback_url": playback,
        "playback_state": playback_state,
        "video_status": row.video_status,
        "content_sha256": row.video_content_sha256 if _hash_recorded(row) else None,
        "exercise_fingerprint": exercise_content_fingerprint(row),
        "review_state": state,
        "reviewable": state != "hash_missing",
        "decision": decision,
        "revision": review_revision(row),
    }


def _eligible_rows(db: Session) -> list[ExerciseLibrary]:
    rows = (
        db.query(ExerciseLibrary)
        .filter(
            ExerciseLibrary.is_active.is_(True),
            ExerciseLibrary.video_url.isnot(None),
            ExerciseLibrary.video_url != "",
            ExerciseLibrary.video_status.in_(sorted(AVAILABLE_VIDEO_STATUSES)),
        )
        .all()
    )
    # Sorted here, not in SQL: NULL regions sort first on SQLite and last on
    # PostgreSQL, and a reviewer's next/previous must not depend on the engine.
    return sorted(rows, key=lambda r: (r.specialty or "", r.body_region or "", r.exercise_id))


def _matches_text(row: ExerciseLibrary, needle: str) -> bool:
    haystack: Iterable[Any] = (row.exercise_id, row.canonical_name, *_texts(row.display_name).values())
    return any(needle in str(value).casefold() for value in haystack if value)


def _distinct(values: Iterable[Any]) -> list[str]:
    return sorted({str(v) for v in values if isinstance(v, str) and v.strip()})


def list_queue(
    db: Session,
    *,
    state: str = "awaiting",
    specialty: str | None = None,
    body_region: str | None = None,
    condition: str | None = None,
    q: str | None = None,
    limit: int = 20,
    offset: int = 0,
    playback_base: str | None = None,
) -> dict[str, Any]:
    if state not in QUEUE_STATES:
        raise ValueError(f"unknown review state {state!r}")
    rows = _eligible_rows(db)
    facets = {
        "specialties": _distinct(r.specialty for r in rows),
        "body_regions": _distinct(r.body_region for r in rows),
        "conditions": _distinct(
            c for r in rows if isinstance(r.applicable_conditions, list) for c in r.applicable_conditions
        ),
    }
    needle = (q or "").strip().casefold()
    selected = [
        r
        for r in rows
        if (not specialty or r.specialty == specialty)
        and (not body_region or r.body_region == body_region)
        and (
            not condition
            or (isinstance(r.applicable_conditions, list) and condition in r.applicable_conditions)
        )
        and (not needle or _matches_text(r, needle))
    ]
    states = {r.exercise_id: review_state(r) for r in selected}
    counted = Counter(states.values())
    summary = {
        "eligible": len(selected),
        "awaiting": sum(counted[s] for s in AWAITING_STATES),
        "pending": counted["pending"],
        "stale": counted["stale"],
        "hash_missing": counted["hash_missing"],
        "approved": counted["approved"],
        "rejected": counted["rejected"],
    }
    if state == "awaiting":
        wanted = set(AWAITING_STATES)
    elif state == "all":
        wanted = None
    else:
        wanted = {state}
    matching = [r for r in selected if wanted is None or states[r.exercise_id] in wanted]
    page = matching[offset : offset + limit]
    return {
        "items": [queue_item(r, playback_base) for r in page],
        "total": len(matching),
        "limit": limit,
        "offset": offset,
        "summary": summary,
        "facets": facets,
    }


def eligible_row(db: Session, exercise_id: str) -> ExerciseLibrary | None:
    """The active registry row with a watchable video under review, freshly read."""
    row = (
        db.query(ExerciseLibrary)
        .filter(ExerciseLibrary.exercise_id == exercise_id)
        .populate_existing()
        .one_or_none()
    )
    return row if _eligible(row) else None


def get_item(db: Session, exercise_id: str, playback_base: str | None = None) -> dict[str, Any] | None:
    row = eligible_row(db, exercise_id)
    return queue_item(row, playback_base) if row is not None else None


def _decision_summary(review: Any) -> dict[str, Any] | None:
    if not isinstance(review, dict):
        return None
    return {k: review.get(k) for k in ("status", "reviewed_by", "reviewed_at", "content_sha256", "video_url")}


def record_decision(
    db: Session,
    *,
    exercise_id: str,
    decision: str,
    reason: str | None,
    expected_revision: str,
    reviewer: Any,
    ip_address: str | None = None,
    playback_base: str | None = None,
) -> tuple[str, dict[str, Any]]:
    """Record one Doctor's decision about one registry video.

    Returns ("recorded" | "replayed", the item as it now stands). Raises
    VideoReviewNotFound, VideoReviewHashMissing or VideoReviewChanged (with the
    current item) and then writes nothing.
    """
    status = DECISION_STATUS[decision]
    reason = (reason or "").strip() or None
    if status == "rejected" and not reason:
        raise ValueError("a rejection states why the video does not show this exercise")
    row = (
        db.query(ExerciseLibrary)
        .filter(ExerciseLibrary.exercise_id == exercise_id)
        .populate_existing()
        .with_for_update()
        .one_or_none()
    )
    try:
        if not _eligible(row):
            raise VideoReviewNotFound(exercise_id)
        if not _hash_recorded(row):
            raise VideoReviewHashMissing(exercise_id)
        current = current_content_decision(row)
        if current is not None and current["status"] == status and (
            status == "approved" or current.get("reason") == reason
        ):
            item = queue_item(row, playback_base)
            db.rollback()
            return "replayed", item
        if expected_revision != review_revision(row):
            raise VideoReviewChanged(queue_item(row, playback_base))
    except BaseException:
        db.rollback()
        raise

    previous = row.video_content_review if isinstance(row.video_content_review, dict) else None
    status_before = row.video_status
    record: dict[str, Any] = {
        "status": status,
        "reviewed_by": str(reviewer.id),
        "reviewer_role": str(getattr(reviewer, "role", "") or "doctor"),
        "reviewed_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        "video_url": row.video_url,
        "content_sha256": row.video_content_sha256,
        "exercise_fingerprint": exercise_content_fingerprint(row),
        "contract": REVIEW_CONTRACT,
    }
    if reason:
        record["reason"] = reason
    row.video_content_review = record
    # The rule every other writer of this column applies (video_verification,
    # link_exercise_videos, sync_canonical_registry_snapshot): an available
    # asset is `verified` exactly when its content review matches.
    row.video_status = "verified" if matching_content_review(row) else "pending_review"
    row.version = int(row.version or 0) + 1
    row.updated_by = f"video_content_review:{reviewer.id}"
    row.change_reason = f"Video content review: {status}"
    detail = {
        "decision": status,
        "video_url": row.video_url,
        "content_sha256": row.video_content_sha256,
        "exercise_fingerprint": record["exercise_fingerprint"],
        "video_status": {"before": status_before, "after": row.video_status},
        "previous_decision": _decision_summary(previous),
        "version": row.version,
        "contract": REVIEW_CONTRACT,
    }
    if reason:
        detail["reason"] = reason
    db.add(
        AuditLog(
            event_type=f"registry.video_review.{decision}",
            actor_id=reviewer.id,
            actor_role=str(getattr(reviewer, "role", "") or "doctor"),
            resource_type="exercise_video",
            resource_id=row.exercise_id,
            action=decision,
            detail=json.dumps(detail, sort_keys=True, ensure_ascii=False, separators=(",", ":")),
            ip_address=ip_address,
            success="true",
        )
    )
    db.commit()
    return "recorded", queue_item(row, playback_base)
