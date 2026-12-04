"""
CSRF Double-Submit Middleware
=============================
Protects cookie-authenticated state-changing requests from cross-site
request forgery. Classic double-submit pattern:

  - Login / refresh issues an HMAC-signed token via the ``mr_csrf`` cookie
    (readable from JS so the SPA can mirror it into a header).
  - State-changing requests (POST/PUT/PATCH/DELETE) must echo the same
    value in the ``X-CSRF-Token`` header. The middleware verifies both
    match AND that the HMAC signature matches ``CSRF_SECRET``.

Intentional opt-outs
--------------------
- ``Authorization: Bearer`` callers skip CSRF: mobile apps + server-to-
  server scripts are not in a browser and cannot be cross-site-forged.
- Safe methods (GET/HEAD/OPTIONS) are never checked.
- The auth router's login / register / refresh / password-reset paths
  are exempt because they mint the first CSRF token — by definition
  the caller cannot have one yet.
- WebSocket upgrades are skipped; they handshake via token query string.
"""

from __future__ import annotations

from typing import Iterable

from fastapi import status
from fastapi.responses import JSONResponse
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.types import ASGIApp

from app.core.auth_cookies import verify_csrf_token
from app.core.config import settings


SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})

# Paths the CSRF check must never touch. These either mint the first
# token or run before the caller has a session at all.
DEFAULT_EXEMPT_PREFIXES: tuple[str, ...] = (
    "/api/auth/login",
    "/api/auth/workspace-access",
    "/api/auth/register",
    "/api/auth/refresh",
    "/api/auth/password/forgot",
    "/api/auth/password/verify",
    "/api/auth/password/reset",
    "/api/auth/verify-otp",
    "/api/auth/resend-otp",
    "/api/auth/logout",  # Logout must work even if the CSRF cookie was lost.
    "/api/webhooks",  # External systems can't mint our CSRF tokens.
    "/ws",  # WebSocket upgrades carry token via query.
    "/docs",
    "/redoc",
    "/openapi.json",
    "/health",
)


class CsrfMiddleware(BaseHTTPMiddleware):
    """Double-submit CSRF check for cookie-authenticated mutating requests."""

    def __init__(
        self,
        app: ASGIApp,
        exempt_prefixes: Iterable[str] = DEFAULT_EXEMPT_PREFIXES,
    ) -> None:
        super().__init__(app)
        self._exempt_prefixes: tuple[str, ...] = tuple(exempt_prefixes)

    async def dispatch(self, request: Request, call_next):  # type: ignore[override]
        method = request.method.upper()
        path = request.url.path

        if method in SAFE_METHODS:
            return await call_next(request)

        if any(path.startswith(prefix) for prefix in self._exempt_prefixes):
            return await call_next(request)

        # Bearer-token callers (mobile / server) are inherently CSRF-safe.
        if _has_bearer_auth(request):
            return await call_next(request)

        # At this point the caller is either unauthenticated OR using
        # cookie auth. Only enforce CSRF when a cookie is actually
        # present — unauthenticated requests will fail auth later with
        # 401, and we don't want to mask that with a 403.
        if not _has_any_auth_cookie(request):
            return await call_next(request)

        csrf_cookie = request.cookies.get(settings.CSRF_COOKIE_NAME)
        csrf_header = request.headers.get(settings.CSRF_HEADER_NAME) or request.headers.get(
            settings.CSRF_HEADER_NAME.lower()
        )

        if not verify_csrf_token(csrf_cookie, csrf_header):
            return JSONResponse(
                status_code=status.HTTP_403_FORBIDDEN,
                content={
                    "success": False,
                    "error": {
                        "code": "CSRF_FAILED",
                        "message": "Missing or invalid CSRF token",
                    },
                },
            )

        return await call_next(request)


def _has_bearer_auth(request: Request) -> bool:
    auth = request.headers.get("authorization") or request.headers.get("Authorization")
    if not auth:
        return False
    return auth.lower().startswith("bearer ")


def _has_any_auth_cookie(request: Request) -> bool:
    return bool(
        request.cookies.get(settings.COOKIE_NAME_ACCESS)
        or request.cookies.get("access_token")
        or request.cookies.get(settings.COOKIE_NAME_REFRESH)
    )
