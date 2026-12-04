"""
Auth cookie + CSRF helpers
==========================
Centralizes the Set-Cookie / Delete-Cookie / CSRF-token plumbing so the
auth endpoints stop hardcoding cookie attributes and the attributes can
be tuned per-environment via the ``COOKIE_*`` / ``CSRF_*`` settings.

Design notes
------------
- The access token is issued as ``mr_at`` (short-lived, ``path=/``) AND
  as a legacy ``access_token`` cookie so the existing ``get_token_from_request``
  dep keeps working while clients migrate. Both cookies carry the same
  value; a future cleanup can drop the legacy name once every client
  reads the new one.
- The refresh token is issued as ``mr_rt`` with ``path=/api/auth`` so the
  browser only attaches it to refresh + logout calls. Not echoed under
  any other path, which narrows the CSRF blast radius.
- CSRF uses the classic double-submit pattern: a readable ``mr_csrf``
  cookie that the JS layer copies into the ``X-CSRF-Token`` header on
  state-changing requests. Requests authenticated via ``Authorization:
  Bearer`` (mobile apps) skip CSRF by design since mobile clients are
  not vulnerable to the cross-site request confusion that CSRF fixes.
"""

from __future__ import annotations

import hmac
import secrets
from hashlib import sha256
from typing import Optional

from fastapi import Request, Response

from app.core.config import settings


REFRESH_TOKEN_MAX_AGE_SECONDS = 30 * 24 * 60 * 60  # 30 days
CSRF_TOKEN_MAX_AGE_SECONDS = 30 * 24 * 60 * 60
REFRESH_COOKIE_PATH = "/api/auth"

# Legacy cookie name kept during rollout so existing clients (including
# the current web dashboard build) continue to authenticate. Can be
# removed once every deployment reads ``COOKIE_NAME_ACCESS``.
LEGACY_ACCESS_COOKIE_NAME = "access_token"


def _access_token_max_age_seconds() -> int:
    """Keep browser cookie expiry aligned with the configured JWT lifetime."""
    return settings.ACCESS_TOKEN_EXPIRE_MINUTES * 60


def _common_cookie_kwargs(*, samesite_override: Optional[str] = None) -> dict:
    samesite = (samesite_override or settings.COOKIE_SAMESITE or "lax").lower()
    kwargs: dict = {
        "httponly": True,
        "secure": bool(settings.COOKIE_SECURE),
        "samesite": samesite,
    }
    if settings.COOKIE_DOMAIN:
        kwargs["domain"] = settings.COOKIE_DOMAIN
    return kwargs


def set_access_cookie(response: Response, access_token: str) -> None:
    """Issue the access-token cookie (both new + legacy name)."""
    common = _common_cookie_kwargs()
    response.set_cookie(
        key=settings.COOKIE_NAME_ACCESS,
        value=access_token,
        max_age=_access_token_max_age_seconds(),
        path="/",
        **common,
    )
    # Keep the legacy cookie in sync during rollout.
    response.set_cookie(
        key=LEGACY_ACCESS_COOKIE_NAME,
        value=access_token,
        max_age=_access_token_max_age_seconds(),
        path="/",
        **common,
    )


def set_refresh_cookie(response: Response, refresh_token: str) -> None:
    """Issue the refresh-token cookie, scoped to the auth router only."""
    common = _common_cookie_kwargs()
    response.set_cookie(
        key=settings.COOKIE_NAME_REFRESH,
        value=refresh_token,
        max_age=REFRESH_TOKEN_MAX_AGE_SECONDS,
        path=REFRESH_COOKIE_PATH,
        **common,
    )


def clear_auth_cookies(response: Response) -> None:
    """Drop every auth cookie (access + legacy access + refresh + csrf)."""
    domain = settings.COOKIE_DOMAIN or None
    response.delete_cookie(
        key=settings.COOKIE_NAME_ACCESS,
        path="/",
        domain=domain,
    )
    response.delete_cookie(
        key=LEGACY_ACCESS_COOKIE_NAME,
        path="/",
        domain=domain,
    )
    response.delete_cookie(
        key=settings.COOKIE_NAME_REFRESH,
        path=REFRESH_COOKIE_PATH,
        domain=domain,
    )
    response.delete_cookie(
        key=settings.CSRF_COOKIE_NAME,
        path="/",
        domain=domain,
    )


def issue_csrf_token(response: Response) -> str:
    """Mint a new CSRF token, set it as a readable cookie, return the value.

    Uses a signed ``value.sig`` format so tampering is detectable; the
    sig validates that the cookie was issued by this server and not
    injected by an attacker via a compromised CDN or MITM.
    """
    raw = secrets.token_urlsafe(32)
    signed = _sign_csrf(raw)
    common = _common_cookie_kwargs()
    # CSRF cookie must be readable from JS, so httpOnly is forced off.
    common["httponly"] = False
    response.set_cookie(
        key=settings.CSRF_COOKIE_NAME,
        value=signed,
        max_age=CSRF_TOKEN_MAX_AGE_SECONDS,
        path="/",
        **common,
    )
    return signed


def verify_csrf_token(cookie_value: Optional[str], header_value: Optional[str]) -> bool:
    """Double-submit validation.

    Returns True iff both cookie and header are present, equal, and the
    signature in the cookie matches our CSRF_SECRET. Constant-time
    comparison to avoid timing oracles.
    """
    if not cookie_value or not header_value:
        return False
    if not hmac.compare_digest(cookie_value, header_value):
        return False
    return _verify_csrf_sig(cookie_value)


def reuse_or_issue_csrf_token(request: Request, response: Response) -> str:
    """Keep existing tabs' valid proof stable within an authenticated session."""
    cookie = request.cookies.get(settings.CSRF_COOKIE_NAME)
    if verify_csrf_token(cookie, cookie):
        return cookie
    return issue_csrf_token(response)


def _csrf_secret_bytes() -> bytes:
    secret = settings.CSRF_SECRET or settings.SECRET_KEY or ""
    if not secret:
        # Fallback to a deterministic dev-only value; config validator
        # prevents this in production.
        secret = "myrehab-dev-csrf"
    return secret.encode("utf-8")


def _sign_csrf(raw: str) -> str:
    sig = hmac.new(_csrf_secret_bytes(), raw.encode("utf-8"), sha256).hexdigest()
    return f"{raw}.{sig}"


def _verify_csrf_sig(signed: str) -> bool:
    try:
        raw, sig = signed.rsplit(".", 1)
    except ValueError:
        return False
    expected = hmac.new(_csrf_secret_bytes(), raw.encode("utf-8"), sha256).hexdigest()
    return hmac.compare_digest(sig, expected)
