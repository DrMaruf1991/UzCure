"""Request correlation and language-context middleware shared by API profiles."""

from __future__ import annotations

import uuid

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.datastructures import Headers, MutableHeaders

from app.core.messages import extract_lang_from_header
from app.core.request_context import (
    reset_request_id,
    reset_request_lang,
    set_request_id,
    set_request_lang,
    valid_request_id,
)


class RequestIDMiddleware(BaseHTTPMiddleware):
    """Attach a stable request ID and request language to the current context."""

    def __init__(self, app, *, correlate_access: bool = False):
        super().__init__(app)
        self.correlate_access = correlate_access

    async def __call__(self, scope, receive, send):
        # Website opt-in preserves the separate mobile profile's existing
        # behavior. Pure ASGI keeps context until actual response emission;
        # BaseHTTPMiddleware dispatch resets it before server access logging.
        if not self.correlate_access or scope["type"] != "http":
            return await super().__call__(scope, receive, send)
        headers = Headers(scope=scope)
        candidates = headers.getlist("x-request-id")
        request_id = valid_request_id(candidates[0]) if len(candidates) == 1 else ""
        request_id = request_id or str(uuid.uuid4())
        scope.setdefault("state", {})["request_id"] = request_id
        rid_token = set_request_id(request_id)
        lang_token = set_request_lang(extract_lang_from_header(headers.get("accept-language")))
        async def correlated_send(message):
            if message["type"] == "http.response.start":
                MutableHeaders(scope=message)["X-Request-ID"] = request_id
            await send(message)
        try:
            await self.app(scope, receive, correlated_send)
        finally:
            reset_request_id(rid_token)
            reset_request_lang(lang_token)

    async def dispatch(self, request: Request, call_next):  # type: ignore[override]
        # The same bounded contract as the website path (R22): a malformed or
        # repeated header is replaced, never echoed into responses and logs.
        candidates = request.headers.getlist("x-request-id")
        request_id = valid_request_id(candidates[0]) if len(candidates) == 1 else ""
        request_id = request_id or str(uuid.uuid4())
        request.state.request_id = request_id
        rid_token = set_request_id(request_id)
        lang = extract_lang_from_header(request.headers.get("accept-language"))
        lang_token = set_request_lang(lang)
        try:
            response = await call_next(request)
            response.headers["X-Request-ID"] = request_id
            return response
        finally:
            reset_request_id(rid_token)
            reset_request_lang(lang_token)
