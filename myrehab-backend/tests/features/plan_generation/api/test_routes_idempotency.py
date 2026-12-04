"""Idempotency-Key replays for approve, reject and edit come from the job's own
ledger in PostgreSQL, not from a cache production does not have (program C7).
6 of 9 production approvals answered 409 because the Redis cache was absent."""

from __future__ import annotations

from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.db.database import Base
from app.features.plan_generation.api import routes as routes_module
from app.features.plan_generation.api.schemas import (
    ApproveRequestDTO,
    EditRequestDTO,
    RejectRequestDTO,
)
from app.models.plan_generation_event import PlanGenerationEvent
from app.models.plan_generation_job import PlanGenerationJob

_DOCTOR = SimpleNamespace(id=42, role="doctor")
_AT = datetime(2026, 5, 21, 10, 0, tzinfo=timezone.utc)


@pytest.fixture
def sessions():
    engine = create_engine(
        "sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(
        engine, tables=[PlanGenerationJob.__table__, PlanGenerationEvent.__table__]
    )
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    with factory() as db:
        db.add(
            PlanGenerationJob(
                id="job-1",
                doctor_id=42,
                clinic_id=1,
                patient_id=99,
                request_payload={"output_language": "uz"},
                request_hash="h1",
                status="succeeded",
                edit_count=0,
            )
        )
        db.commit()
    yield factory
    engine.dispose()


class _Approves:
    """Stands in for ApprovePlanUseCase: approves inside the route's own
    transaction (commit_on_write=False) and returns what the real one returns."""

    calls = 0

    def __init__(self, jobs, writer):
        self._db = jobs._db

    async def execute(self, decision):
        type(self).calls += 1
        self._db.query(PlanGenerationJob).filter(PlanGenerationJob.id == decision.job_id).update(
            {"status": "approved", "plan_id": 7}, synchronize_session=False
        )
        return SimpleNamespace(
            job_id=decision.job_id, plan_id=7, patient_id=99, approved_at=_AT, output_language="uz"
        )


class _Rejects:
    calls = 0

    def __init__(self, jobs):
        self._db = jobs._db

    async def execute(self, decision):
        type(self).calls += 1
        self._db.query(PlanGenerationJob).filter(PlanGenerationJob.id == decision.job_id).update(
            {"status": "rejected"}, synchronize_session=False
        )
        return SimpleNamespace(
            job_id=decision.job_id, rejected_at=_AT, rejection_reason=decision.note
        )


class _Edits:
    calls = 0

    def __init__(self, jobs, registry_lookup=None, media_review_lookup=None):
        self._db = jobs._db
        self._registry_lookup = registry_lookup

    async def execute(self, decision):
        type(self).calls += 1
        self._db.query(PlanGenerationJob).filter(PlanGenerationJob.id == decision.job_id).update(
            {"edit_count": 1}, synchronize_session=False
        )
        return SimpleNamespace(job_id=decision.job_id, edit_count=1)


async def _approve(db, *, key, note="ok"):
    return await routes_module.approve_plan_job(
        job_id="job-1",
        body=ApproveRequestDTO(note=note, expected_edit_count=0),
        idempotency_key=key,
        db=db,
        current_user=_DOCTOR,
        clinic_id=1,
    )


async def test_a_retried_approve_returns_the_first_receipt_from_the_database(sessions):
    _Approves.calls = 0
    with patch.object(routes_module, "ApprovePlanUseCase", _Approves):
        with sessions() as db:
            first = await _approve(db, key="approve-1")
        with sessions() as another_process:
            again = await _approve(another_process, key="approve-1")
    assert _Approves.calls == 1, "the retry must not approve twice"
    assert again.model_dump() == first.model_dump()


async def test_an_approve_key_reused_for_a_different_decision_is_refused(sessions):
    _Approves.calls = 0
    with patch.object(routes_module, "ApprovePlanUseCase", _Approves):
        with sessions() as db:
            await _approve(db, key="approve-1")
        with sessions() as db:
            with pytest.raises(HTTPException) as refused:
                await _approve(db, key="approve-1", note="a different clinical review record")
    assert refused.value.status_code == 409
    assert refused.value.detail["code"] == "IDEMPOTENCY_KEY_REUSED"
    assert _Approves.calls == 1


async def test_a_retry_that_loses_the_job_row_to_the_first_request_replays_its_receipt(
    sessions, caplog
):
    """The web client retries with the same key while the first request is still
    running (doctor-plan-review-gate.tsx). Both miss the receipt; the retry waits
    on the job row while the first commits its approval and receipt, and P2-T4's
    guard then refuses it. The answer is the first request's receipt, not 409."""
    import logging

    from app.features.plan_generation.domain import JobNotApprovable

    caplog.set_level(logging.INFO, logger=routes_module.logger.name)

    first = []

    class _LosesTheJobRow:
        def __init__(self, jobs, writer):
            pass

        async def execute(self, decision):
            with patch.object(routes_module, "ApprovePlanUseCase", _Approves), sessions() as db:
                first.append(await _approve(db, key="approve-1"))
            raise JobNotApprovable("Job is already being approved.")

    _Approves.calls = 0
    with patch.object(routes_module, "ApprovePlanUseCase", _LosesTheJobRow), sessions() as db:
        again = await _approve(db, key="approve-1")
    assert _Approves.calls == 1
    assert again.model_dump() == first[0].model_dump()
    # The swallowed failure is named by class only, never by its message.
    assert "action=approve" in caplog.text and "JobNotApprovable" in caplog.text
    assert "already being approved" not in caplog.text


async def test_a_failed_decision_without_a_stored_answer_still_fails(sessions):
    from app.features.plan_generation.domain import JobNotApprovable

    class _Refuses:
        def __init__(self, jobs, writer):
            pass

        async def execute(self, decision):
            raise JobNotApprovable("Job is in 'running' state")

    with patch.object(routes_module, "ApprovePlanUseCase", _Refuses), sessions() as db:
        with pytest.raises(JobNotApprovable):
            await _approve(db, key="approve-1")


async def test_a_refused_approval_stores_no_receipt_so_the_same_key_approves_after_the_fix(
    sessions,
):
    """P2-T16: approval refuses a plan whose required content is blank; the doctor
    writes it and approves again with the web client's stable key. The refusal
    committed nothing, so the key is not bound to it."""
    from app.features.plan_generation.domain import JobNotApprovable

    class _RefusesBlankContent:
        def __init__(self, jobs, writer):
            pass

        async def execute(self, decision):
            raise JobNotApprovable(
                "These required parts of the plan are still empty; write them before approving: phases.0.goal"
            )

    with patch.object(routes_module, "ApprovePlanUseCase", _RefusesBlankContent), sessions() as db:
        with pytest.raises(JobNotApprovable):
            await _approve(db, key="approve-1")
    with sessions() as db:
        assert db.query(PlanGenerationEvent).count() == 0, "a refusal must store no receipt"

    _Approves.calls = 0
    with patch.object(routes_module, "ApprovePlanUseCase", _Approves), sessions() as db:
        answer = await _approve(db, key="approve-1")
    assert _Approves.calls == 1 and answer.plan_id == 7


@pytest.mark.parametrize("key", ["", "   ", "a\nb", "k" * 257])
async def test_a_malformed_key_is_refused_before_any_decision(sessions, key):
    _Approves.calls = 0
    with patch.object(routes_module, "ApprovePlanUseCase", _Approves), sessions() as db:
        with pytest.raises(HTTPException) as refused:
            await _approve(db, key=key)
    assert refused.value.status_code == 422
    assert _Approves.calls == 0


@pytest.mark.parametrize(
    "doctor_id, clinic_id, reassigned",
    [
        pytest.param(43, 1, False, id="another-doctor"),
        pytest.param(42, 2, False, id="another-clinic"),
        pytest.param(43, 1, True, id="the-job-was-reassigned"),
    ],
)
async def test_the_same_key_from_another_doctor_or_clinic_is_not_replayed(
    sessions, doctor_id, clinic_id, reassigned
):
    _Approves.calls = 0
    with patch.object(routes_module, "ApprovePlanUseCase", _Approves):
        with sessions() as db:
            await _approve(db, key="approve-1")
        with sessions() as db:
            if reassigned:
                db.query(PlanGenerationJob).update({"doctor_id": doctor_id, "clinic_id": clinic_id})
                db.commit()
            await routes_module.approve_plan_job(
                job_id="job-1",
                body=ApproveRequestDTO(note="ok", expected_edit_count=0),
                idempotency_key="approve-1",
                db=db,
                current_user=SimpleNamespace(id=doctor_id, role="doctor"),
                clinic_id=clinic_id,
            )
    assert _Approves.calls == 2, "another doctor's receipt must not answer this request"


async def test_an_approve_without_a_key_writes_no_receipt(sessions):
    _Approves.calls = 0
    with patch.object(routes_module, "ApprovePlanUseCase", _Approves):
        with sessions() as db:
            await _approve(db, key=None)
    with sessions() as db:
        assert db.query(PlanGenerationEvent).filter_by(event_type="approve_receipt").count() == 0


async def test_a_retried_reject_returns_the_first_receipt(sessions):
    _Rejects.calls = 0
    body = RejectRequestDTO(reason="Doctor rejected for clinical concern")
    with patch.object(routes_module, "RejectPlanUseCase", _Rejects):
        responses = []
        for _ in range(2):
            with sessions() as db:
                responses.append(
                    await routes_module.reject_plan_job(
                        job_id="job-1",
                        body=body,
                        idempotency_key="reject-1",
                        db=db,
                        current_user=_DOCTOR,
                        clinic_id=1,
                    )
                )
    assert _Rejects.calls == 1
    assert responses[1].model_dump() == responses[0].model_dump()
    with sessions() as db:
        (meta,) = db.query(PlanGenerationEvent.meta).filter_by(event_type="reject_receipt").one()
    assert "Doctor rejected" not in str(meta), "the ledger holds no clinical text"


async def test_a_retried_edit_returns_the_first_receipt(sessions):
    _Edits.calls = 0
    body = EditRequestDTO(edited_result={"plan_metadata": {}}, expected_edit_count=0)
    with patch.object(routes_module, "EditPlanUseCase", _Edits):
        responses = []
        for _ in range(2):
            with sessions() as db:
                responses.append(
                    await routes_module.edit_plan_job(
                        job_id="job-1",
                        body=body,
                        idempotency_key="edit-1",
                        db=db,
                        current_user=_DOCTOR,
                        clinic_id=1,
                    )
                )
    assert _Edits.calls == 1
    assert (
        responses[1].model_dump()
        == responses[0].model_dump()
        == {
            "job_id": "job-1",
            "edit_count": 1,
            "status": "succeeded",
        }
    )


async def test_a_delivered_plan_replays_from_its_state_without_notifying_again():
    outcome = SimpleNamespace(
        plan_id=7,
        patient_id=99,
        delivered_at=datetime(2026, 5, 21, 12, tzinfo=timezone.utc),
        visibility_max_phase=1,
        replayed=True,
    )
    with (
        patch.object(routes_module, "DeliverPlanUseCase") as use_case,
        patch("app.services.notification_router.notify") as notify,
    ):
        use_case.return_value.execute = AsyncMock(return_value=outcome)
        response = await routes_module.deliver_plan(
            plan_id=7, idempotency_key="retry", db=MagicMock(), current_user=_DOCTOR, clinic_id=1
        )
    assert response.replayed is True and response.patient_id == 99
    assert response.delivered_at == "2026-05-21T12:00:00+00:00"
    notify.assert_not_called()


def test_the_review_routes_no_longer_use_the_redis_cache():
    assert not hasattr(routes_module, "get_cached")
    assert not hasattr(routes_module, "set_cached")
