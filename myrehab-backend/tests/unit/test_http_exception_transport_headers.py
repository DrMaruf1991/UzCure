"""Error envelopes preserve deliberate HTTP transport semantics."""

import asyncio
import pytest


@pytest.mark.parametrize(
    "status,headers",
    [(503, {"Retry-After": "2"}), (401, {"WWW-Authenticate": "Bearer"}), (404, None)],
)
def test_error_envelope_preserves_declared_transport_headers(status, headers):
    from fastapi import HTTPException
    from starlette.requests import Request
    from app.core.exception_handler import http_exception_handler

    request = Request(
        {"type": "http", "method": "GET", "path": "/fixture", "headers": [], "query_string": b""}
    )
    response = asyncio.run(
        http_exception_handler(
            request, HTTPException(status_code=status, detail="Fixture", headers=headers)
        )
    )
    assert response.status_code == status
    for key, value in (headers or {}).items():
        assert response.headers[key] == value
    assert response.headers["content-type"].startswith("application/json")
