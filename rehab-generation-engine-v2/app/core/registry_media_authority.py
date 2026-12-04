"""Recorded content association, distinct from a reachable video asset.

A registry video BINDS to a plan only when a qualified clinician has recorded,
for this exact file (sha256), this exact address and this exact exercise text,
that the video demonstrates the exercise. That record is written by
app/services/registry_video_review.py (one verified Doctor's explicit decision)
over the file hash measured by app/services/registry_video_content.py. Nothing
here infers, imports or defaults a review.

A video the registry can play but nobody has reviewed is not authority. It is
still the registry's own video for the exercise, so generation delivers it as a
CANDIDATE the Doctor may preview and confirm for one plan
(`registry_media_candidate_url`), never as a reviewed binding.
"""

from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime
from typing import Any

_SHA = re.compile(r"^[0-9a-f]{64}$")

#: Asset states in which the registry holds a file a person can watch:
#: transport-checked (`verified`) or linked and awaiting its content review
#: (`pending_review`). `placeholder`, `unavailable` and `not_required` hold
#: nothing to watch, so nothing in those states is ever offered for preview or
#: review. Measured on staging 2026-10-01: 55 active `unavailable` rows still
#: carry a disabled Azure blob address (HTTP 403), and the deployed binder
#: offered every one of them as "Internal video awaits Doctor content review".
AVAILABLE_VIDEO_STATUSES = frozenset({"verified", "pending_review"})

#: The two recorded content decisions. Only an approval is binding authority; a
#: rejection is the record that this video does NOT show this exercise.
REVIEW_DECISIONS = frozenset({"approved", "rejected"})
_APPROVED = frozenset({"approved"})


def exercise_content_fingerprint(row: Any) -> str:
    content = {
        key: getattr(row, key, None)
        for key in ("exercise_id", "canonical_name", "display_name", "instructions")
    }
    return hashlib.sha256(
        json.dumps(content, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()
    ).hexdigest()


def _recorded(review: Any, statuses: frozenset[str]) -> bool:
    if not isinstance(review, dict) or review.get("status") not in statuses:
        return False
    actor = review.get("reviewed_by")
    if not isinstance(actor, str) or not actor.strip():
        return False
    if not all(
        isinstance(review.get(key), str) and _SHA.fullmatch(review[key])
        for key in ("content_sha256", "exercise_fingerprint")
    ):
        return False
    try:
        instant = datetime.fromisoformat(
            str(review.get("reviewed_at") or "").replace("Z", "+00:00")
        )
        if instant.tzinfo is None:
            return False
    except ValueError:
        return False
    return bool(isinstance(review.get("video_url"), str) and review["video_url"])


def recorded_review(review: Any) -> bool:
    """A complete recorded APPROVAL, the only content review that binds a video."""
    return _recorded(review, _APPROVED)


def recorded_decision(review: Any) -> bool:
    """A complete recorded approval or rejection; a rejection states why."""
    if not _recorded(review, REVIEW_DECISIONS):
        return False
    reason = review.get("reason")
    return review["status"] == "approved" or (isinstance(reason, str) and bool(reason.strip()))


def _names_current_content(review: dict, row: Any) -> bool:
    return (
        review["content_sha256"] == getattr(row, "video_content_sha256", None)
        and review["video_url"] == getattr(row, "video_url", None)
        and review["exercise_fingerprint"] == exercise_content_fingerprint(row)
    )


def registry_media_review(row: Any) -> dict | None:
    if getattr(row, "video_status", None) != "verified":
        return None
    return matching_content_review(row)


def matching_content_review(row: Any) -> dict | None:
    """Recorded association, independent of transport availability status."""
    review = getattr(row, "video_content_review", None)
    if not recorded_review(review) or not _names_current_content(review, row):
        return None
    return dict(review)


def current_content_decision(row: Any) -> dict | None:
    """The recorded decision about exactly this row's current file, address and
    exercise text. A decision about other bytes, another address or an earlier
    wording of the exercise is stale and answers None."""
    review = getattr(row, "video_content_review", None)
    if not recorded_decision(review) or not _names_current_content(review, row):
        return None
    return dict(review)


def registry_media_candidate_url(row: Any) -> str | None:
    """The registry's own video for this exercise, offered for a Doctor's preview.

    Present only when the registry holds a watchable file
    (`AVAILABLE_VIDEO_STATUSES`) that is not already reviewed (a reviewed video
    binds directly) and that no reviewer has rejected for this exact content.
    A candidate is never a binding: the plan states DOCTOR_MAY_ADD until a
    Doctor previews and confirms it for that plan, or a content review is
    recorded for the registry row.
    """
    url = getattr(row, "video_url", None)
    if not isinstance(url, str) or not url.strip():
        return None
    if getattr(row, "video_status", None) not in AVAILABLE_VIDEO_STATUSES:
        return None
    if registry_media_review(row) is not None:
        return None
    decision = current_content_decision(row)
    if decision is not None and decision["status"] == "rejected":
        return None
    return url
