"""Short-lived playback handles for protected plan media.

A browser media element (`<video src>`) sends the session cookie and nothing
else: no X-Clinic-Slug, no Authorization, no CSRF header. The protected
content route resolves its clinic from X-Clinic-Slug, the API host or the
default clinic, and an ordinary session whose signed clinic differs is refused
(app/api/deps/__init__.py, "Token clinic context does not match the current
domain clinic"). So the web viewer downloaded whole objects through fetch and
played a blob: no Range request, no seeking before the full download.

A handle is issued by an ordinary authenticated API call that already carries
the clinic header and CSRF token, after the full content authorization. It is
a SELECTOR, never a permission:

* it is sealed (Fernet: AES-128-CBC + HMAC-SHA256, key derived only for this
  purpose) and carries a 128-bit random nonce, so it is opaque and unforgeable;
* it names the user, session id, clinic, job, asset, storage kind, content
  digest and clinical-review identity it was issued for;
* it expires after HANDLE_TTL_SECONDS;
* every GET/HEAD presenting it must also carry the SAME live session cookie,
  and re-runs current clinic access, the complete content authorization and
  (native) the per-chunk authority recheck. The handle alone grants nothing.

It travels in the URL path, never in a query string, and no application log
statement writes it. It IS recorded wherever request paths are logged: the
API server access log (start.sh: gunicorn `--access-logfile -`) and the edge
access log (deploy/hetzner/nginx/nginx.conf: `log_format main` records
`"$request"`). That exposure is bounded, not absent: a logged handle
grants nothing without the same live session cookie, names only one asset for
one session and clinic, and expires after HANDLE_TTL_SECONDS. Removing it from
access logs is an edge/server log-format decision (mask the segment after
`/api/plans/media/playback/`), not something this module can enforce.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from cryptography.fernet import Fernet, InvalidToken

from app.core.config import get_settings

HANDLE_TTL_SECONDS = 600
HANDLE_PATTERN = r"^[A-Za-z0-9_-]{120,1024}={0,2}$"
_PURPOSE = b"uzcure/plan-media-playback-handle/v1"


@dataclass(frozen=True)
class PlaybackBinding:
    user_id: int
    session_id: int
    clinic_id: int
    job_id: str
    asset_id: str
    storage_kind: str
    content_sha256: str
    review_identity: str | None


def review_identity(asset) -> str | None:
    """A stable digest of the clinical-review record bound to the asset."""
    review = getattr(asset, "registry_content_review", None)
    if not review:
        return None
    if getattr(asset, 'registry_media_candidate_id', None) is not None:
        from .catalogue_candidate_admission import copy_candidate_identity
        review = {'review': review, 'candidate': copy_candidate_identity(asset)}
    canonical = json.dumps(review, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def asset_identity(asset) -> dict:
    return {
        "storage_kind": str(asset.storage_kind or "encrypted_inline"),
        "content_sha256": str(asset.content_sha256),
        "review_identity": review_identity(asset),
    }


def _fernet() -> Fernet:
    secret = str(get_settings().SECRET_KEY).encode("utf-8")
    key = hmac.new(secret, _PURPOSE, hashlib.sha256).digest()
    return Fernet(base64.urlsafe_b64encode(key))


def issue_handle(binding: PlaybackBinding) -> tuple[str, datetime]:
    payload = {
        "v": 1,
        "n": secrets.token_hex(16),
        "u": binding.user_id,
        "s": binding.session_id,
        "c": binding.clinic_id,
        "j": binding.job_id,
        "a": binding.asset_id,
        "k": binding.storage_kind,
        "h": binding.content_sha256,
        "r": binding.review_identity,
    }
    token = _fernet().encrypt(json.dumps(payload, separators=(",", ":")).encode("utf-8"))
    expires_at = datetime.now(timezone.utc) + timedelta(seconds=HANDLE_TTL_SECONDS)
    return token.decode("ascii"), expires_at


def open_handle(handle: str) -> PlaybackBinding | None:
    """The binding a handle names, or None for an expired, altered or foreign handle."""
    try:
        raw = _fernet().decrypt(handle.encode("ascii"), ttl=HANDLE_TTL_SECONDS)
        payload = json.loads(raw)
        if payload.get("v") != 1 or len(str(payload.get("n") or "")) != 32:
            return None
        return PlaybackBinding(
            user_id=int(payload["u"]),
            session_id=int(payload["s"]),
            clinic_id=int(payload["c"]),
            job_id=str(payload["j"]),
            asset_id=str(payload["a"]),
            storage_kind=str(payload["k"]),
            content_sha256=str(payload["h"]),
            review_identity=payload["r"] if payload.get("r") is None else str(payload["r"]),
        )
    except (InvalidToken, ValueError, TypeError, KeyError, UnicodeError):
        return None
