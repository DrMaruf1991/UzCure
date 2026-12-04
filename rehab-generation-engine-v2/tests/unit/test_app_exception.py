"""Unit tests for AppException semantic error codes."""
import logging

from app.core.exception_handler import (
    AppException,
    GlobalExceptionMiddleware,
    http_exception_handler,
)
from app.core.messages import MessageKey
from fastapi import HTTPException
from starlette.requests import Request


def _fake_request() -> Request:
    scope = {
        "type": "http",
        "method": "GET",
        "path": "/test",
        "raw_path": b"/test",
        "query_string": b"",
        "headers": [],
        "scheme": "http",
        "server": ("testserver", 80),
        "state": {},
    }
    return Request(scope=scope)


def test_app_exception_conflict_carries_semantic_code():
    exc = AppException.conflict(MessageKey.BASELINE_EXISTS)
    assert exc.status_code == 409
    assert exc.code == "BASELINE_EXISTS"
    assert exc.message_key is MessageKey.BASELINE_EXISTS
    assert "baseline" in exc.detail.lower()


def test_app_exception_factory_helpers_set_correct_status():
    assert AppException.bad_request(MessageKey.INVALID_METHOD).status_code == 400
    assert AppException.unauthorized(MessageKey.INVALID_TOKEN).status_code == 401
    assert AppException.forbidden(MessageKey.ACCESS_DENIED).status_code == 403
    assert AppException.not_found(MessageKey.USER_NOT_FOUND).status_code == 404
    assert AppException.conflict(MessageKey.BASELINE_EXISTS).status_code == 409
    assert AppException.unprocessable(MessageKey.PHONE_REQUIRED).status_code == 422


def test_app_exception_code_is_message_key_name():
    # Code must be the enum member NAME (UPPER_CASE), not the value (lower_case)
    exc = AppException.not_found(MessageKey.PLAN_NOT_FOUND)
    assert exc.code == "PLAN_NOT_FOUND"
    assert exc.message_key.value == "plan_not_found"


def test_app_exception_details_default_empty():
    exc = AppException.forbidden(MessageKey.ACCESS_DENIED)
    assert exc.details == []


def test_app_exception_details_preserved():
    exc = AppException(
        status_code=422,
        message_key=MessageKey.PHONE_REQUIRED,
        details=[{"field": "phone", "message": "Required"}],
    )
    assert exc.details == [{"field": "phone", "message": "Required"}]


import pytest


@pytest.mark.asyncio
async def test_http_exception_handler_uses_app_exception_code():
    req = _fake_request()
    exc = AppException.conflict(MessageKey.BASELINE_EXISTS)
    resp = await http_exception_handler(req, exc)
    import json
    body = json.loads(resp.body)
    assert body["success"] is False
    assert body["error"]["code"] == "BASELINE_EXISTS"
    assert resp.status_code == 409


@pytest.mark.asyncio
async def test_http_exception_handler_falls_back_for_plain_http_exception():
    req = _fake_request()
    exc = HTTPException(status_code=404, detail="not found")
    resp = await http_exception_handler(req, exc)
    import json
    body = json.loads(resp.body)
    # Plain HTTPException → code from HTTP status map
    assert body["error"]["code"] == "NOT_FOUND"
    assert resp.status_code == 404


@pytest.mark.asyncio
async def test_global_middleware_logs_unhandled_traceback_at_error_level(caplog):
    """Production diagnostics must retain the stack even when DEBUG is disabled."""

    middleware = GlobalExceptionMiddleware(lambda scope, receive, send: None)

    async def _raise(_request):
        raise RuntimeError("diagnostic sentinel")

    caplog.set_level(logging.ERROR, logger="app.core.exception_handler")
    response = await middleware.dispatch(_fake_request(), _raise)

    assert response.status_code == 500
    matching = [
        record
        for record in caplog.records
        if record.name == "app.core.exception_handler"
        and "Unhandled exception on /test" in record.getMessage()
    ]
    assert matching
    assert matching[-1].exc_info is not None
