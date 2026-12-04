"""Regression: no global request-body size cap (memory-exhaustion DoS surface).

Proves the BodySizeLimitMiddleware rejects oversized JSON bodies with 413 while
leaving normal payloads and (larger) multipart uploads within their cap alone.
Uses a minimal Starlette app so it doesn't need the whole application wired.
"""

from starlette.applications import Starlette
from starlette.responses import PlainTextResponse
from starlette.routing import Route
from starlette.testclient import TestClient

from app.middleware.body_size_limit import BodySizeLimitMiddleware


def _app():
    async def echo(request):
        await request.body()
        return PlainTextResponse("ok")

    app = Starlette(routes=[Route("/echo", echo, methods=["POST"])])
    # Tight caps so the test doesn't have to send megabytes.
    app.add_middleware(
        BodySizeLimitMiddleware, max_body_bytes=1000, max_multipart_bytes=5000
    )
    return TestClient(app)


def test_small_json_body_allowed():
    c = _app()
    r = c.post("/echo", data=b"x" * 500, headers={"content-type": "application/json"})
    assert r.status_code == 200


def test_oversized_json_body_rejected_413():
    c = _app()
    r = c.post("/echo", data=b"x" * 2000, headers={"content-type": "application/json"})
    assert r.status_code == 413
    assert r.json()["error"]["code"] == "REQUEST_ENTITY_TOO_LARGE"


def test_multipart_gets_a_larger_cap():
    c = _app()
    # 2000 bytes: over the JSON cap (1000) but under the multipart cap (5000).
    r = c.post(
        "/echo",
        data=b"x" * 2000,
        headers={"content-type": "multipart/form-data; boundary=abc"},
    )
    assert r.status_code == 200


def test_oversized_multipart_rejected_413():
    c = _app()
    r = c.post(
        "/echo",
        data=b"x" * 6000,
        headers={"content-type": "multipart/form-data; boundary=abc"},
    )
    assert r.status_code == 413
