"""Global request body-size limit.

Before this middleware the app had NO global cap on request body size — only the
document-upload endpoints enforced their own per-file/total limits. Every JSON
endpoint (login, plan submit, feedback, …) would accept an arbitrarily large body,
which uvicorn buffers in memory: a handful of concurrent multi-hundred-MB POSTs is
a trivial memory-exhaustion DoS.

This is a coarse, fast pre-check on the declared ``Content-Length``:

  * ``multipart/form-data`` (the file-upload content type) gets a generous cap so
    the existing 50 MB multi-file upload path keeps working; those handlers still
    enforce their own finer per-file/total limits.
  * everything else (JSON and friends) gets a tight cap — real clinical payloads
    are a few KB; even a large generated-plan echo is well under a megabyte.

Requests over the cap are rejected with 413 before the body is read. Limits are
env-overridable so they can be tuned without a code change.

Note: this checks the declared Content-Length header (present on all normal
clients incl. browsers/uvicorn). A chunked request with no Content-Length is not
pre-measured here; ASGI server-level limits remain the backstop for that case.
"""

from __future__ import annotations

import os

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse

_MB = 1024 * 1024


def _env_int(name: str, default: int) -> int:
    try:
        v = int(os.environ.get(name, "") or default)
        return v if v > 0 else default
    except (TypeError, ValueError):
        return default


class BodySizeLimitMiddleware(BaseHTTPMiddleware):
    """Reject requests whose declared Content-Length exceeds the per-type cap."""

    def __init__(
        self,
        app,
        max_body_bytes: int | None = None,
        max_multipart_bytes: int | None = None,
    ):
        super().__init__(app)
        # Read at construction so tests can override via env before instantiation.
        self.max_body_bytes = max_body_bytes or _env_int("MAX_REQUEST_BODY_BYTES", 2 * _MB)
        self.max_multipart_bytes = max_multipart_bytes or _env_int(
            "MAX_UPLOAD_BODY_BYTES", 52 * _MB
        )

    def _limit_for(self, content_type: str) -> int:
        if content_type.lower().startswith("multipart/form-data"):
            return self.max_multipart_bytes
        return self.max_body_bytes

    async def dispatch(self, request: Request, call_next):
        content_length = request.headers.get("content-length")
        if content_length is not None:
            try:
                declared = int(content_length)
            except ValueError:
                declared = None
            if declared is not None:
                limit = self._limit_for(request.headers.get("content-type", ""))
                if declared > limit:
                    return JSONResponse(
                        status_code=413,
                        content={
                            "success": False,
                            "error": {
                                "code": "REQUEST_ENTITY_TOO_LARGE",
                                "message": "Request body too large.",
                            },
                        },
                    )
        return await call_next(request)
