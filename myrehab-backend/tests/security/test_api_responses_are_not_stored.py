"""W8 cache safety: an authenticated API response is never stored unless its route says so.

LIVE (staging api-staging.uzcure.com, 2026-10-09, unauthenticated): an /api response
carries no Cache-Control at all; only `/api/auth/session-context` and the few routes that
set their own header were marked. A browser keeps such responses in its HTTP cache on
disk, and a FileResponse (MDT chat files, app/api/endpoints/mdt.py) also carries
Last-Modified/ETag, which makes it heuristically fresh for reuse. On a shared clinic
computer a patient's record or attachment then survives the session that read it.

The owner is SecurityHeadersMiddleware: every /api response is `private, no-store`
unless the route chose its own policy (the job read's validated `private, no-cache`,
public client config's `private, max-age=60`, media `private, no-store`).
"""

import os
import tempfile

import pytest
from fastapi import FastAPI, Response
from fastapi.responses import FileResponse
from fastapi.testclient import TestClient

from app.middleware.security_headers import SecurityHeadersMiddleware


@pytest.fixture(scope="module")
def client():
    app = FastAPI()
    app.add_middleware(SecurityHeadersMiddleware)
    fd, path = tempfile.mkstemp(suffix=".pdf")
    os.write(fd, b"%PDF-1.4 synthetic")
    os.close(fd)

    @app.get("/api/patients/{patient_id}")
    def patient(patient_id: int):
        return {"id": patient_id, "diagnosis": "synthetic"}

    @app.get("/api/mdt/teams/{team_id}/chat/files/{name}")
    def chat_file(team_id: int, name: str):
        return FileResponse(path)

    @app.get("/api/plans/jobs/{job_id}")
    def job(job_id: str, response: Response):
        response.headers["Cache-Control"] = "private, no-cache"
        response.headers["ETag"] = '"v1"'
        return {"job_id": job_id}

    @app.get("/api/public/client-config")
    def client_config(response: Response):
        response.headers["Cache-Control"] = "private, max-age=60"
        return {"schema_version": 1}

    @app.get("/health")
    def health():
        return {"ok": True}

    yield TestClient(app)
    os.unlink(path)


@pytest.mark.parametrize("path", ["/api/patients/7", "/api/mdt/teams/1/chat/files/report.pdf"])
def test_api_response_without_its_own_policy_is_not_stored(client, path):
    response = client.get(path)
    assert response.status_code == 200
    assert response.headers.get("Cache-Control") == "private, no-store"
    vary = {v.strip().lower() for v in response.headers.get("Vary", "").split(",")}
    assert {"cookie", "authorization"} <= vary


def test_api_error_response_is_not_stored(client):
    response = client.get("/api/patients/not-a-number")
    assert response.status_code == 422
    assert response.headers.get("Cache-Control") == "private, no-store"


@pytest.mark.parametrize(
    "path,expected",
    [("/api/plans/jobs/abc", "private, no-cache"), ("/api/public/client-config", "private, max-age=60")],
)
def test_a_route_that_chose_its_policy_keeps_it(client, path, expected):
    assert client.get(path).headers.get("Cache-Control") == expected


def test_non_api_paths_are_unchanged(client):
    assert "Cache-Control" not in client.get("/health").headers
