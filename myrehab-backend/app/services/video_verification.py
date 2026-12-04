"""Check video transport availability without inventing a clinical content review.

Resolvable assets remain pending_review unless their exact current content and
exercise association already carry a recorded review.
"""

from __future__ import annotations

import logging
import time

import httpx
from sqlalchemy.orm import Session

from app.models.exercise_library import ExerciseLibrary
from app.core.registry_media_authority import matching_content_review

logger = logging.getLogger(__name__)

# A response is treated as a real, playable asset only for these content types.
_VIDEO_CONTENT_TYPES = ("video/", "application/octet-stream", "application/mp4")
# Hard-missing: demote to unavailable so it stops being retried every run.
_HARD_MISSING = (404, 410)


def _asset_exists(client: httpx.Client, url: str) -> bool | None:
    """True = confirmed playable, False = confirmed missing, None = unknown/retry."""
    try:
        resp = client.head(url, follow_redirects=True)
        # Some CDNs reject HEAD; fall back to a ranged GET of the first byte.
        if resp.status_code in (405, 501):
            resp = client.get(url, headers={"Range": "bytes=0-0"})
    except httpx.HTTPError as exc:  # timeout, DNS, connection, TLS, proxy block
        logger.info("[VideoVerify] transient failure for %s: %s", url, exc)
        return None
    if resp.status_code in _HARD_MISSING:
        return False
    if resp.status_code >= 400:
        return None  # 401/403/5xx — unknown, retry later
    ctype = (resp.headers.get("content-type") or "").lower()
    if ctype and not any(ctype.startswith(t) for t in _VIDEO_CONTENT_TYPES):
        # 200 but not a video body (e.g. an HTML error page served with 200).
        return False
    return True


def verify_exercise_videos(
    db: Session,
    *,
    limit: int | None = None,
    timeout: float = 10.0,
    max_seconds: float | None = 15.0,
) -> dict[str, int]:
    """Check placeholder video availability and preserve recorded content authority.

    Returns a summary:
        {"checked", "verified", "unavailable", "retry", "remaining", "stopped_early"}.

    Safe to run repeatedly and safe when egress is blocked (everything stays
    placeholder and is retried next run — nothing is falsely verified).

    Bounded work — the class-of-bug guard:
      This runs *live outbound HTTP* (one HEAD per placeholder row). The registry
      holds hundreds of rows, so an unbounded sweep on a request thread runs for
      minutes and, when egress is slow/blocked, every HEAD burns the full per-URL
      `timeout` — the handler never returns and the worker stalls. Two bounds make
      that impossible regardless of row count or egress health:
        * `max_seconds` — an overall wall-clock budget. Once elapsed, no new HEAD
          is started; unreached rows stay `placeholder` and are picked up on the
          next (idempotent) run. Set to None only for offline/batch callers that
          genuinely want to drain the whole registry in one shot.
        * per-URL `timeout` with a short *connect* cap so a dead host fails fast
          instead of hanging for the full read window.
      Worst-case wall time is therefore `max_seconds` + one per-URL `timeout`.
    """
    query = (
        db.query(ExerciseLibrary)
        .filter(
            ExerciseLibrary.video_status == "placeholder",
            ExerciseLibrary.video_url.isnot(None),
            ExerciseLibrary.video_url != "",
        )
        .order_by(ExerciseLibrary.exercise_id)
    )
    if limit:
        query = query.limit(limit)
    rows = query.all()

    summary = {
        "checked": 0,
        "verified": 0,
        "pending_review": 0,
        "unavailable": 0,
        "retry": 0,
        "remaining": 0,
        "stopped_early": False,
    }
    if not rows:
        return summary

    # Fail fast on unreachable hosts: cap connect separately from the read window
    # so a dead host does not consume the whole per-URL budget before the overall
    # `max_seconds` guard can stop the sweep.
    client_timeout = httpx.Timeout(timeout, connect=min(timeout, 5.0))
    started = time.monotonic()
    with httpx.Client(timeout=client_timeout) as client:
        for idx, row in enumerate(rows):
            if max_seconds is not None and time.monotonic() - started >= max_seconds:
                # Out of budget: leave this row and the rest as placeholder.
                summary["remaining"] = len(rows) - idx
                summary["stopped_early"] = True
                break
            summary["checked"] += 1
            result = _asset_exists(client, row.video_url)
            if result is True:
                row.video_status = "verified" if matching_content_review(row) else "pending_review"
                summary[row.video_status] += 1
            elif result is False:
                row.video_status = "unavailable"
                summary["unavailable"] += 1
            else:
                summary["retry"] += 1  # left as placeholder

    db.commit()
    logger.info(
        "[VideoVerify] checked=%(checked)d verified=%(verified)d "
        "unavailable=%(unavailable)d retry=%(retry)d remaining=%(remaining)d "
        "stopped_early=%(stopped_early)s",
        summary,
    )
    return summary
