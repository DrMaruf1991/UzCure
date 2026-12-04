"""Server-side mutation guard for one-click reviewer workspaces."""

from __future__ import annotations

from fastapi.responses import JSONResponse
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.types import ASGIApp

from app.core.config import settings
from app.core.security import decode_token


SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})
EXEMPT_PATHS = frozenset({"/api/auth/workspace-access", "/api/auth/logout"})


class WorkspaceReadOnlyMiddleware(BaseHTTPMiddleware):
    """Reject every mutation authenticated by a workspace read-only token."""

    def __init__(self, app: ASGIApp) -> None:
        super().__init__(app)

    async def dispatch(self, request: Request, call_next):  # type: ignore[override]
        if request.method.upper() in SAFE_METHODS or request.url.path in EXEMPT_PATHS:
            return await call_next(request)

        token = request.cookies.get(settings.COOKIE_NAME_ACCESS) or request.cookies.get(
            "access_token"
        )
        if not token:
            authorization = request.headers.get("authorization") or ""
            if authorization.lower().startswith("bearer "):
                token = authorization[7:].strip()

        if token:
            try:
                payload = decode_token(token)
            except Exception:
                payload = {}
            if payload.get("workspace_read_only") is True:
                return JSONResponse(
                    status_code=403,
                    content={
                        "success": False,
                        "error": {
                            "code": "WORKSPACE_READ_ONLY",
                            "message": "This workspace is read-only.",
                        },
                    },
                )

        return await call_next(request)
