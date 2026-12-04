"""Measure the sha256 of every registry video we serve, from our own storage.

The reviewed-media gate (app/core/registry_media_authority.py) binds a registry
video only when a recorded review names the file by the sha256 of its bytes.
Nothing produced that hash: `video_content_sha256` was NULL on all 2,461
staging rows (read-only query, 2026-10-01), so no review could be recorded and
no registry video could ever bind (audit D-17).

Where the bytes are. A registry `video_url` is
`<VIDEO_BASE_URL>/<dir>/<file>.mp4`, for staging
`https://staging.uzcure.com/media/exercise-videos/...`. The edge nginx serves
that path from `/srv/myrehab/web/media/exercise-videos/` on the host (alias in
/srv/myrehab/infra/nginx/sites/20-staging.conf). The API container does not
mount that directory, so the operator mounts it read-only into a one-off
container and points `--media-root` at it; the URL maps onto it by stripping
`VIDEO_BASE_URL`. Reading the stored file is preferred; an HTTPS read of the
same address is available (`--http`) and is restricted to our own media
address, never a third-party host.

What it writes. Only `video_content_sha256`. A changed file therefore stops
matching any review recorded for the old bytes, by the gate's own equality, and
the row returns to the review queue. It never writes a review, never changes
`video_status`, and never fetches anything but our own media.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any, Callable, Iterable, Protocol
from urllib.parse import unquote, urlsplit

from sqlalchemy.orm import Session

from app.core.registry_media_authority import (
    AVAILABLE_VIDEO_STATUSES,
    matching_content_review,
)
from app.models.exercise_library import ExerciseLibrary

#: One read never holds more than this many bytes; a 190 MB demonstration
#: (the largest on staging) is hashed in about 180 reads.
CHUNK_BYTES = 1024 * 1024

Reader = Callable[[str], tuple[str, int]]


class MediaLocationError(ValueError):
    """The address is not a file under our own media base."""


class MediaReadError(OSError):
    """Our own media address could not be read as a video."""


class _Readable(Protocol):
    def read(self, size: int = ...) -> bytes: ...


def configured_media_base_url() -> str:
    from app.core.config import get_settings

    return str(getattr(get_settings(), "VIDEO_BASE_URL", "") or "").strip()


def stored_relative_path(video_url: str, media_base_url: str) -> str:
    """The path below the media root that `video_url` names, or raise.

    Ours means: https, the media host and port exactly, below the media base
    path, with no query, fragment or credentials, and no empty, `.` or `..`
    segment or backslash after percent-decoding.
    """
    try:
        base = urlsplit((media_base_url or "").strip())
        target = urlsplit((video_url or "").strip())
        target_port = target.port
        base_port = base.port
    except ValueError as exc:
        raise MediaLocationError("not a valid address") from exc
    if base.scheme != "https" or not base.hostname:
        raise MediaLocationError("the media base must be an https address")
    if (
        target.scheme != "https"
        or (target.hostname or "").lower() != base.hostname.lower()
        or target_port != base_port
        or target.username
        or target.password
        or target.query
        or target.fragment
    ):
        raise MediaLocationError("not an address on our media host")
    prefix = base.path.rstrip("/") + "/"
    if not target.path.startswith(prefix):
        raise MediaLocationError("not below the media base path")
    relative = unquote(target.path[len(prefix):])
    segments = relative.split("/")
    if (
        not relative
        or "\\" in relative
        or "\x00" in relative
        or any(segment in {"", ".", ".."} for segment in segments)
    ):
        raise MediaLocationError("not a plain file path below the media base")
    return relative


def stored_file(video_url: str, *, media_base_url: str, media_root: Path) -> Path:
    """The stored file for `video_url`, proven to resolve inside `media_root`."""
    relative = stored_relative_path(video_url, media_base_url)
    root = Path(media_root).resolve()
    path = (root / relative).resolve()
    if not path.is_relative_to(root):
        raise MediaLocationError("resolves outside the media root")
    return path


def sha256_of_stream(stream: _Readable, chunk_bytes: int = CHUNK_BYTES) -> tuple[str, int]:
    digest = hashlib.sha256()
    size = 0
    while chunk := stream.read(chunk_bytes):
        digest.update(chunk)
        size += len(chunk)
    return digest.hexdigest(), size


def local_reader(media_base_url: str, media_root: Path, chunk_bytes: int = CHUNK_BYTES) -> Reader:
    def read(video_url: str) -> tuple[str, int]:
        path = stored_file(video_url, media_base_url=media_base_url, media_root=media_root)
        try:
            with path.open("rb") as handle:
                return sha256_of_stream(handle, chunk_bytes)
        except OSError as exc:
            raise MediaReadError(f"cannot read the stored file: {exc.__class__.__name__}") from exc

    return read


def https_reader(media_base_url: str, client: Any, chunk_bytes: int = CHUNK_BYTES) -> Reader:
    """Stream our own media over HTTPS. Redirects are refused, not followed."""

    def read(video_url: str) -> tuple[str, int]:
        stored_relative_path(video_url, media_base_url)
        with client.stream(
            "GET", video_url, headers={"Accept-Encoding": "identity"}, follow_redirects=False
        ) as response:
            if response.status_code != 200:
                raise MediaReadError(f"HTTP {response.status_code}")
            kind = (response.headers.get("content-type") or "").split(";", 1)[0].strip().lower()
            if not (kind.startswith("video/") or kind == "application/octet-stream"):
                raise MediaReadError(f"not a video ({kind or 'no content type'})")
            digest = hashlib.sha256()
            size = 0
            for chunk in response.iter_bytes(chunk_bytes):
                digest.update(chunk)
                size += len(chunk)
            return digest.hexdigest(), size

    return read


def _audit(db: Session, event_type: str, resource_id: str | None, detail: dict) -> None:
    from app.models.audit_log import AuditLog

    db.add(
        AuditLog(
            event_type=event_type,
            actor_id=None,
            actor_role="operator",
            resource_type="exercise_video",
            resource_id=resource_id,
            action="measure",
            detail=json.dumps(detail, sort_keys=True, separators=(",", ":")),
            success="true",
        )
    )


def backfill_content_hashes(
    db: Session,
    *,
    read: Reader,
    apply: bool,
    exercise_ids: Iterable[str] | None = None,
    limit: int | None = None,
    progress: Callable[[int, int], None] | None = None,
) -> dict[str, Any]:
    """Hash every available registry video and, with `apply`, record the hash.

    Idempotent: an unchanged file is counted and left alone. Concurrency-safe:
    each file is read with no lock or transaction held; the row is then re-read
    under a row lock and written only if its address and stored hash are still
    the ones that were read (compare-and-set), and committed at once, so a
    concurrent relink or review is never overwritten and never waits on a file
    read.
    """
    query = (
        db.query(
            ExerciseLibrary.id,
            ExerciseLibrary.exercise_id,
            ExerciseLibrary.video_url,
            ExerciseLibrary.video_content_sha256,
        )
        .filter(
            ExerciseLibrary.video_status.in_(sorted(AVAILABLE_VIDEO_STATUSES)),
            ExerciseLibrary.video_url.isnot(None),
            ExerciseLibrary.video_url != "",
        )
        .order_by(ExerciseLibrary.exercise_id)
    )
    wanted = sorted(set(exercise_ids or ()))
    if wanted:
        query = query.filter(ExerciseLibrary.exercise_id.in_(wanted))
    if limit:
        query = query.limit(limit)
    candidates = query.all()
    db.rollback()  # hold no transaction while files are read

    summary: dict[str, Any] = {
        "applied": bool(apply),
        "scanned": len(candidates),
        "recorded": 0,
        "changed": 0,
        "unchanged": 0,
        "reviews_invalidated": 0,
        "not_ours": 0,
        "unreadable": 0,
        "moved_during_run": 0,
        "bytes_read": 0,
    }
    for done, (row_id, exercise_id, video_url, stored) in enumerate(candidates, start=1):
        if progress is not None:
            progress(done, len(candidates))
        try:
            digest, size = read(video_url)
        except MediaLocationError:
            summary["not_ours"] += 1
            continue
        except (MediaReadError, OSError):
            summary["unreadable"] += 1
            continue
        summary["bytes_read"] += size
        if digest == stored:
            summary["unchanged"] += 1
            continue
        query = db.query(ExerciseLibrary).filter(ExerciseLibrary.id == row_id).populate_existing()
        row = (query.with_for_update() if apply else query).one_or_none()
        if row is None or row.video_url != video_url or row.video_content_sha256 != stored:
            summary["moved_during_run"] += 1
            db.rollback()
            continue
        approval_invalidated = stored is not None and matching_content_review(row) is not None
        summary["recorded" if stored is None else "changed"] += 1
        summary["reviews_invalidated"] += int(approval_invalidated)
        if not apply:
            db.rollback()
            continue
        row.video_content_sha256 = digest
        if stored is not None:
            # A replaced file is clinically significant: an approval of the old
            # bytes stops binding. One audit row per occurrence.
            _audit(
                db,
                "registry.video_hash.changed",
                exercise_id,
                {
                    "video_url": video_url,
                    "before": stored,
                    "after": digest,
                    "approval_invalidated": approval_invalidated,
                },
            )
        db.commit()
    if apply:
        _audit(db, "registry.video_hash.backfill", None, dict(summary))
        db.commit()
    else:
        db.rollback()
    return summary
