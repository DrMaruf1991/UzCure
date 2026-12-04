"""D8 / S2 / Z4: every durable generation and ledger row names the build that wrote it.

LIVE preview (2026-10-08, read-only): `llm_usage_logs.engine_version` was NULL on
all 373 rows; `plan_generation_jobs`, `plan_generation_calls` and
`retrieval_embedding_calls` carried no engine or image identity at all. 28 jobs
ran across at least nine container generations (worker host ids in the claimed
events) and no row could say which engine produced it, so stale-engine latency,
call and cost numbers could not be separated from a candidate's.

Invariant: one source (`app.core.runtime_identity`) stamps the engine commit and
the deployed image id on the job (at creation and at every claim, also in the
claim event), on every reserved model call, on every embedding request and on
every usage row (a usage copy of a call names the call's build, not the
writer's). An identity the runtime was not given is recorded as absent, never
invented.
"""

from __future__ import annotations

import asyncio

import pytest

from app.db.database import SessionLocal, engine
from app.features.plan_generation.application import call_ledger
from app.features.plan_generation.application.ports import LLMRequest, LLMResponse
from app.features.plan_generation.infrastructure.call_recorder import RecordingLLMProvider
from app.features.plan_generation.jobs.identity import get_worker_id
from app.models.llm_usage_log import LLMUsageLog
from app.models.plan_generation_call import PlanGenerationCall
from app.models.plan_generation_event import PlanGenerationEvent
from app.models.plan_generation_job import PlanGenerationJob
from app.models.retrieval_embedding_call import RetrievalEmbeddingCall
from tests._reference_rows import seed
from tests.fixture_schema import create_tables

COMMIT = "0123456789abcdef0123456789abcdef01234567"
IMAGE = "sha256:" + "ab" * 32
_JOB = "build-identity-job"
_QUEUED = "build-identity-queued"


@pytest.fixture
def stamped(monkeypatch):
    monkeypatch.setenv("GIT_COMMIT_SHA", COMMIT)
    monkeypatch.setenv("UZCURE_IMAGE_ID", IMAGE)
    for model in (PlanGenerationJob, PlanGenerationCall, PlanGenerationEvent, RetrievalEmbeddingCall, LLMUsageLog):
        create_tables(engine, model)
    with SessionLocal() as s:
        for model in (PlanGenerationCall, RetrievalEmbeddingCall, PlanGenerationEvent):
            s.query(model).filter(model.job_id.in_((_JOB, _QUEUED))).delete(synchronize_session=False)
        s.query(LLMUsageLog).filter(LLMUsageLog.job_id.in_((_JOB, _QUEUED))).delete(synchronize_session=False)
        s.query(PlanGenerationJob).filter(PlanGenerationJob.id.in_((_JOB, _QUEUED))).delete(synchronize_session=False)
        seed(s, users=[7], patients=[(5, 3), (6, 3)])
        s.add(PlanGenerationJob(id=_JOB, doctor_id=7, clinic_id=3, patient_id=5, request_payload={},
                                request_hash="build-identity", status="running", worker_id=get_worker_id(),
                                attempt_count=1))
        s.commit()
    yield
    call_ledger._CONTEXT.set(None)
    _cleanup()


def _cleanup():
    with SessionLocal() as s:
        for model in (PlanGenerationCall, RetrievalEmbeddingCall, PlanGenerationEvent):
            s.query(model).filter(model.job_id.in_((_JOB, _QUEUED))).delete(synchronize_session=False)
        s.query(LLMUsageLog).filter(LLMUsageLog.job_id.in_((_JOB, _QUEUED))).delete(synchronize_session=False)
        s.query(PlanGenerationJob).filter(PlanGenerationJob.id.in_((_JOB, _QUEUED))).delete(synchronize_session=False)
        s.commit()


def _response():
    return LLMResponse(tool_input={"ok": True}, raw_text="", input_tokens=10, output_tokens=5,
                       cache_read_tokens=0, cache_creation_tokens=0, latency_ms=1, estimated_cost_usd=0.0,
                       model="stub-model")


class _Leaf:
    async def call_with_tool(self, request):
        return _response()


def test_the_job_row_names_its_build(stamped):
    with SessionLocal() as s:
        job = s.get(PlanGenerationJob, _JOB)
        assert (job.engine_commit, job.image_id) == (COMMIT, IMAGE)


def test_a_reserved_model_call_names_its_build(stamped):
    async def run():
        call_ledger.begin(_JOB, 1)
        await RecordingLLMProvider(_Leaf(), record_artifacts=False).call_with_tool(
            LLMRequest(system=[], user_message="assess", tool_schema={}, tool_name="t",
                       generation_stage="assess_patient_context"))

    asyncio.run(run())
    with SessionLocal() as s:
        row = s.query(PlanGenerationCall).filter_by(job_id=_JOB).one()
        assert (row.engine_commit, row.image_id) == (COMMIT, IMAGE)


def test_an_embedding_request_names_its_build(stamped):
    from app.features.plan_generation.infrastructure.embedding_provider import (
        FixtureEmbeddingProvider,
        RecordingEmbeddingProvider,
    )

    async def run():
        call_ledger.begin(_JOB, 1)
        await RecordingEmbeddingProvider(FixtureEmbeddingProvider(), provider_name="local-fixture",
                                         usd_per_mtok=0.0).embed(["knee"], purpose="query_embedding")

    asyncio.run(run())
    with SessionLocal() as s:
        row = s.query(RetrievalEmbeddingCall).filter_by(job_id=_JOB).one()
        assert (row.engine_commit, row.image_id) == (COMMIT, IMAGE)


def test_a_usage_row_names_the_build_of_its_call_not_of_its_writer(stamped, monkeypatch):
    from app.services.monitoring import log_llm_usage

    with SessionLocal() as s:
        call = PlanGenerationCall(job_id=_JOB, attempt_no=1, stage="assess_patient_context", call_index=0,
                                  outcome="completed", reservation_token="identity-token")
        s.add(call)
        s.commit()
        call_id = call.id
    # A later deploy reconciles the copy: it must not claim the call as its own.
    monkeypatch.setenv("GIT_COMMIT_SHA", "f" * 40)
    with SessionLocal() as s:
        log_llm_usage(s, provider="openai", model="m", input_tokens=1, output_tokens=1, latency_ms=1,
                      estimated_cost_usd=0.0, job_id=_JOB, physical_call_id=call_id)
        log_llm_usage(s, provider="openai", model="m", input_tokens=1, output_tokens=1, latency_ms=1,
                      estimated_cost_usd=0.0, job_id=_JOB, endpoint="subtask")
        linked = s.query(LLMUsageLog).filter_by(physical_call_id=call_id).one()
        unlinked = s.query(LLMUsageLog).filter(LLMUsageLog.job_id == _JOB,
                                               LLMUsageLog.physical_call_id.is_(None)).one()
    assert linked.engine_version == COMMIT[:12]
    assert unlinked.engine_version == "f" * 12


def test_every_claim_restamps_the_job_and_records_the_build_in_its_event(stamped, monkeypatch):
    from app.features.plan_generation.infrastructure.job_repo import SqlJobRepo

    with SessionLocal() as s:
        s.add(PlanGenerationJob(id=_QUEUED, doctor_id=7, clinic_id=3, patient_id=6, request_payload={},
                                request_hash="build-identity-queued", status="queued", attempt_count=0))
        s.commit()
    monkeypatch.setenv("GIT_COMMIT_SHA", "e" * 40)
    with SessionLocal() as s:
        assert asyncio.run(SqlJobRepo(s).mark_running(job_id=_QUEUED)) is True
    with SessionLocal() as s:
        job = s.get(PlanGenerationJob, _QUEUED)
        event = s.query(PlanGenerationEvent).filter_by(job_id=_QUEUED, event_type="claimed").one()
        assert job.engine_commit == "e" * 40
        assert (event.meta or {}).get("engine_commit") == "e" * 40
        assert (event.meta or {}).get("image_id") == IMAGE


def test_an_identity_the_runtime_was_not_given_is_absent_not_invented(monkeypatch):
    from app.core import runtime_identity

    monkeypatch.setenv("GIT_COMMIT_SHA", "unknown")
    monkeypatch.delenv("UZCURE_IMAGE_ID", raising=False)
    assert runtime_identity.engine_commit() is None
    assert runtime_identity.image_id() is None
    assert runtime_identity.engine_version_label() is None
