"""
Security Headers Middleware — HIPAA / OWASP compliance.

NOTE: The production `SecurityHeadersMiddleware` is defined inline in
`app/main.py` (see `main.py:447`). This module mirrors the same policy so it
remains import-compatible for tests and any future refactor that consolidates
the two implementations. Keep the header values in sync with `main.py`.

Adds HTTP security headers to every response:
- Content-Security-Policy    : XSS protection
- X-Frame-Options            : Clickjacking protection
- X-Content-Type-Options     : MIME sniffing protection
- Strict-Transport-Security  : Enforce HTTPS (HSTS)
- Referrer-Policy            : Restrict referrer data
- Permissions-Policy         : Gated browser features (camera/mic allowed
  for same-origin because Zoom Video SDK is embedded in the app)
"""

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import Response

_NO_STORE_PATHS = frozenset({"/api/auth/session-context"})


def _merge_vary(response: Response, *names: str) -> None:
    existing = [
        part.strip() for part in response.headers.get("Vary", "").split(",") if part.strip()
    ]
    seen = {part.lower() for part in existing}
    for name in names:
        if name.lower() not in seen:
            existing.append(name)
            seen.add(name.lower())
    response.headers["Vary"] = ", ".join(existing)


class SecurityHeadersMiddleware(BaseHTTPMiddleware):
    """Injects OWASP/HIPAA-aligned security headers into every HTTP response."""

    async def dispatch(self, request: Request, call_next) -> Response:
        response = await call_next(request)

        if request.url.path.startswith("/docs"):
            response.headers["Content-Security-Policy"] = (
                "default-src 'self'; "
                "script-src 'self' 'unsafe-inline' https://cdn.jsdelivr.net; "
                "style-src 'self' 'unsafe-inline' https://cdn.jsdelivr.net; "
                "img-src 'self' data: https://fastapi.tiangolo.com; "
                "frame-ancestors 'none'"
            )
        else:
            # NO 'unsafe-inline' OUTSIDE /docs.
            #
            # This is a JSON API: /docs, /redoc and /openapi.json all return 404
            # in production (verified 2026-08-31), so nothing here renders HTML
            # or executes an inline script, and permitting inline execution
            # bought exactly nothing while weakening the policy for every
            # response the API sends.
            #
            # The /docs branch above keeps 'unsafe-inline' because Swagger UI
            # genuinely needs it, so an environment that enables docs is
            # unaffected.
            response.headers["Content-Security-Policy"] = (
                "default-src 'self'; script-src 'self'; style-src 'self'; frame-ancestors 'none'"
            )

        # Do not advertise the server implementation. Starlette/uvicorn sets
        # `Server: uvicorn`, which names the stack and its version surface to
        # anyone probing the API for free.
        response.headers["Server"] = "UzCure"

        response.headers["X-Frame-Options"] = "DENY"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
        response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"

        # Zoom Video SDK requires camera/microphone/display-capture on same-origin.
        response.headers["Permissions-Policy"] = (
            "camera=(self), microphone=(self), display-capture=(self), geolocation=()"
        )

        if request.url.path.rstrip("/") in _NO_STORE_PATHS:
            response.headers["Cache-Control"] = "private, no-store, max-age=0, must-revalidate"
            response.headers["Pragma"] = "no-cache"
            response.headers["Expires"] = "0"
            _merge_vary(response, "Cookie", "Authorization", "X-Clinic-Slug", "Host")
        elif request.url.path.startswith("/api/") and "cache-control" not in response.headers:
            # W8: an API response is per-user clinical data unless its route
            # chose a policy (validated `private, no-cache`, public config's
            # `private, max-age=60`, media `private, no-store`). Without a
            # header a browser keeps it on disk, and a FileResponse's
            # Last-Modified makes it heuristically fresh for reuse.
            response.headers["Cache-Control"] = "private, no-store"
            _merge_vary(response, "Cookie", "Authorization")

        return response
