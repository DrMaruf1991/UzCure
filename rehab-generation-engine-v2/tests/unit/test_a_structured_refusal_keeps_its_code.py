"""A refusal that names its own code reaches the client under that code.

Four plan-generation refusals raise `HTTPException(detail={"code": ..., "message": ...})`:
CANDIDATE_DISPATCH_UNRESOLVED (POST /plans/jobs while an ended job's provider call may
still be in flight, Retry-After = when it cannot be), SUBMISSION_INTENT_CONFLICT,
IDEMPOTENCY_KEY_REUSED and the clinical-document refusal. The envelope handler mapped
every plain HTTPException to its status code ("CONFLICT", "VALIDATION_ERROR") and printed
the dict with `str()`, so the doctor read the generic "the record changed" sentence and,
under "What the server said", a Python repr: `{'code': 'CANDIDATE_DISPATCH_UNRESOLVED', ...}`.
`routes.py` already warned about this for the retry route and used AppException there;
the handler now honours a structured detail itself, so no route can fall into it again.
"""

from __future__ import annotations

from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from app.core.exception_handler import register_exception_handlers


def _client(detail, *, status_code=409, headers=None) -> TestClient:
    app = FastAPI()
    register_exception_handlers(app)

    @app.post("/refuse")
    def refuse():
        raise HTTPException(status_code=status_code, detail=detail, headers=headers)

    return TestClient(app, raise_server_exceptions=False)


def test_the_dispatch_hold_reaches_the_doctor_under_its_own_code_with_its_wait():
    response = _client(
        {"code": "CANDIDATE_DISPATCH_UNRESOLVED", "message": "A provider request may still be in flight."},
        headers={"Retry-After": "61"},
    ).post("/refuse")
    assert response.status_code == 409
    error = response.json()["error"]
    assert error["code"] == "CANDIDATE_DISPATCH_UNRESOLVED", error
    assert error["message"] == "A provider request may still be in flight.", error
    assert response.headers["retry-after"] == "61"


def test_a_structured_detail_is_never_printed_as_a_python_dict():
    for code, status_code in (
        ("SUBMISSION_INTENT_CONFLICT", 409),
        ("IDEMPOTENCY_KEY_REUSED", 409),
        ("CLINICAL_DOCUMENT_UNAVAILABLE", 422),
    ):
        response = _client({"code": code, "message": "Readable sentence."}, status_code=status_code).post("/refuse")
        error = response.json()["error"]
        assert error["code"] == code, error
        assert not error["message"].startswith("{"), error


def test_a_detail_without_a_code_keeps_the_status_code_mapping():
    # Consent and upload refusals carry dicts without a "code"; they keep the
    # status mapping, and a plain string detail is unchanged.
    plain = _client("Job not found", status_code=404).post("/refuse").json()["error"]
    assert plain == {**plain, "code": "NOT_FOUND", "message": "Job not found"}
    shaped = _client({"error": "operation_restricted", "message": "Restricted."}, status_code=403).post("/refuse")
    assert shaped.json()["error"]["code"] == "FORBIDDEN"
    # A lowercase or non-string "code" is not a machine code; it never replaces the mapping.
    odd = _client({"code": "not a code", "message": "x"}).post("/refuse").json()["error"]
    assert odd["code"] == "CONFLICT"
