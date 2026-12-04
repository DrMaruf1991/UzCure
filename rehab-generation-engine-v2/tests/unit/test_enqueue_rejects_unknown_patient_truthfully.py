"""Enqueue must validate the patient BEFORE creating a job, and must never
report an unidentified constraint failure as a duplicate submission.

Reproduced on the live staging slot 2026-09-01. Its database genuinely has no
patient 179, and `plan_generation_jobs.patient_id` carries a FK to
`patients(id)`, so the INSERT raised IntegrityError. The route's handler assumed
IntegrityError could only mean "lost the idempotency race", found no in-flight
job, and re-raised into the generic handler:

    POST /api/plans/jobs -> 409
    {"code":"CONFLICT","message":"A data conflict occurred.
     The resource may already exist."}

The clinician was told a duplicate existed when the truth was that the patient
did not. Two separate defects:
  * the tenancy/existence guard ran only in the WORKER, so a bad patient_id
    produced a durable job row that was claimed, started and only then failed;
  * a blanket IntegrityError handler made a false statement about a failure it
    had not identified.
"""

from __future__ import annotations

import asyncio

import pytest
from fastapi import HTTPException, Response
from sqlalchemy.exc import IntegrityError

import app.features.plan_generation.api.routes as routes


def _Body(**over):
    """A request body built FROM THE REAL DTO, not hand-listed beside it.

    The hand-written stub carried eight attributes and the route grew a ninth:
    `document_ids`, for multi-document intake. Every call then died on
    `AttributeError: '_Body' object has no attribute 'document_ids'` — a test
    failing because the double drifted from the contract, which says nothing
    about the route and hides whatever the test was actually guarding.

    Constructing it from `GeneratePlanRequestDTO` means the double cannot drift
    again: a field added to the contract arrives here with its own default.
    """
    from app.features.plan_generation.api.schemas import GeneratePlanRequestDTO

    values = {
        "patient_id": 179,
        "patient_gender": "female",
        "is_pregnant": False,
        # Admission requires twenty words. This valid synthetic history lets
        # the test reach the patient authorization / persistence boundary.
        "case_history_text": (
            "Synthetic adult after knee replacement, postoperative day five. Knee flexion is "
            "zero to eighty-five degrees. Walking requires a frame and assistance with transfers."
        ),
        "output_language": "en",
    }
    values.update(over)
    return GeneratePlanRequestDTO.model_validate(values)


class _User:
    id = 1
    role = "doctor"


def _install(monkeypatch, *, create):
    """Wire the route with the smallest set of real-shaped collaborators."""
    from app.features.plan_generation.domain.entities import PlanLanguage

    class _Res:
        language = PlanLanguage.EN
        source = "explicit"

    monkeypatch.setattr(routes, "_resolve_output_language", lambda *a, **k: _Res())
    monkeypatch.setattr(routes, "schedule_job", lambda *a, **k: None)
    import app.core.telemetry as telemetry

    monkeypatch.setattr(telemetry, "inject_trace_context", lambda p: p)

    async def _no_inflight(*a, **k):
        return None

    monkeypatch.setattr(routes, "_find_inflight_job_by_hash", _no_inflight)

    class _Repo:
        def __init__(self, *a, **k):
            pass

        async def create(self, **kw):
            return create(**kw)

    monkeypatch.setattr(routes, "SqlJobRepo", _Repo)
    async def _enqueue(*args, **kwargs):
        return create(**kwargs)
    monkeypatch.setattr(routes, "enqueue_submission", _enqueue)
    return _Repo


def _call(monkeypatch, **over):
    async def _run():
        return await routes.enqueue_plan_job(
            request=None, body=_Body(), response=Response(), idempotency_key=None,
            db=object(), current_user=_User(), clinic_id=1, **over)
    return asyncio.run(_run())


def test_inaccessible_patient_never_creates_a_job(monkeypatch):
    created = []

    def _create(**kw):
        created.append(kw)
        raise AssertionError("job must not be created for an inaccessible patient")

    _install(monkeypatch, create=_create)

    def _deny(db, user, patient_id, clinic_id):
        raise HTTPException(status_code=403, detail="patient access required")

    monkeypatch.setattr(routes, "assert_patient_access", _deny)

    with pytest.raises(HTTPException) as exc:
        _call(monkeypatch)
    assert exc.value.status_code in (403, 404)
    assert created == [], "no durable job row may be created"


def test_unidentified_integrity_error_is_not_reported_as_a_duplicate(monkeypatch):
    def _create(**kw):
        raise IntegrityError("INSERT", {}, Exception("patient_id_fkey violated"))

    _install(monkeypatch, create=_create)
    monkeypatch.setattr(routes, "assert_patient_access", lambda *a, **k: None)

    class _DB:
        def rollback(self):
            pass

    async def _run():
        return await routes.enqueue_plan_job(
            request=None, body=_Body(), response=Response(), idempotency_key=None,
            db=_DB(), current_user=_User(), clinic_id=1)

    with pytest.raises(HTTPException) as exc:
        asyncio.run(_run())
    assert exc.value.status_code == 422, "409 CONFLICT falsely implies a duplicate"
    detail = str(exc.value.detail).lower()
    assert "not a duplicate" in detail
    assert "already exist" not in detail
