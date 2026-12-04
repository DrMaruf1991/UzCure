"""Actual SQL checkpoints/worker persistence; local provider and telemetry doubles."""

from __future__ import annotations

import json
import logging

import pytest
from sqlalchemy import text

from app.features.plan_generation.application.candidate_recovery import (
    CandidateRecoveryError,
    CandidateRecoveryProvider,
)
from app.features.plan_generation.domain.errors import LLMPostprocessingError, LLMUpstreamError
from app.features.plan_generation.infrastructure.candidate_checkpoint import SqlCandidateCheckpoint
from app.features.plan_generation.jobs import worker
from tests.unit.test_candidate_durable_recovery import SequenceProvider, no_sleep, request, response
from tests.unit.test_worker_reliability_fixes import (
    db as worker_db,
    _seed,
    _row,
    _payload,
    _stub_generation,
)


@pytest.fixture
def db():
    yield from worker_db.__wrapped__()


MARKER = "SYNTHETIC_PRIVATE_ECHO_4711 left ankle medication 5 mg"


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ["postprocessing", "dependency"])
async def test_sql_restart_cannot_repurchase_a_known_local_runtime_failure(db, kind):
    job_id = _seed(db, f"wrf-runtime-{kind}", status="running", worker_id="owner")
    payload = _payload()
    subject = dict(
        job_id=job_id,
        patient_id=None,
        clinic_id=payload["clinic_id"],
        doctor_id=payload["doctor_id"],
    )
    error = (
        LLMPostprocessingError("Local adapter processing failed.")
        if kind == "postprocessing"
        else ModuleNotFoundError("required runtime dependency")
    )
    first = SequenceProvider(error)
    with pytest.raises(type(error)):
        await CandidateRecoveryProvider(
            first,
            SqlCandidateCheckpoint(subject=subject, policy_hash="policy", worker_id="owner"),
            sleep=no_sleep,
        ).call_with_tool(request())
    assert len(first.requests) == 1
    # A new provider/controller reads the committed checkpoint, not process memory.
    second = SequenceProvider(response())
    try:
        await CandidateRecoveryProvider(
            second,
            SqlCandidateCheckpoint(subject=subject, policy_hash="policy", worker_id="owner"),
            sleep=no_sleep,
        ).call_with_tool(request())
    except CandidateRecoveryError:
        pass
    assert not second.requests, (
        "A new worker purchased another response for a known local implementation fault."
    )
    entry = next(iter(_row(db, job_id).candidate_checkpoint_json["entries"].values()))
    assert entry["retry_refused"] is True
    assert entry["retry_refused_reason"] == "LOCAL_RUNTIME_FAILURE"


class RecordingSpan:
    def __init__(self):
        self.exceptions = []
        self.attributes = {}

    def is_recording(self):
        return True

    def record_exception(self, error):
        self.exceptions.append(error)

    def set_attribute(self, key, value):
        self.attributes[key] = value


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ["unexpected", "wrapped_provider"])
async def test_worker_keeps_provider_echo_only_in_encrypted_forensics(
    db, monkeypatch, caplog, kind
):
    from opentelemetry import trace

    job_id = _seed(db, f"wrf-private-{kind}")
    span = RecordingSpan()
    monkeypatch.setattr(trace, "get_current_span", lambda *args, **kwargs: span)

    class ProviderError(RuntimeError):
        status_code = 503

    async def execute(*args, **kwargs):
        if kind == "wrapped_provider":
            try:
                raise ProviderError(MARKER)
            except ProviderError as cause:
                raise LLMUpstreamError("Generation provider unavailable.") from cause
        raise RuntimeError(MARKER)

    _stub_generation(monkeypatch, execute)
    with caplog.at_level(logging.INFO):
        await worker._run_job_inner(job_id=job_id, payload=_payload())
    row = _row(db, job_id)
    if kind == "wrapped_provider":
        # A provider 503 is transient: the job waits for the AI service and
        # resumes (NEVER-FAIL-TRANSIENT). The echo reaches no plaintext column,
        # no wait event and no log line; the event names only the code.
        from app.features.plan_generation.jobs.ai_service_wait import WAIT_EVENT, WAIT_STEP

        assert (row.status, row.progress_step) == ("queued", WAIT_STEP)
        events = db.execute(
            text("SELECT event_type, meta FROM plan_generation_events WHERE job_id=:job"),
            {"job": job_id},
        ).all()
        assert [e for e in events if e[0] == WAIT_EVENT]
        assert MARKER not in json.dumps([str(e[1]) for e in events])
        assert MARKER not in str(row.error_detail) and MARKER not in str(row.error_message)
        assert MARKER not in caplog.text
        return
    # NEVER-FAIL d28: an unexpected error waits for the operator instead of
    # failing. The echo still reaches no plaintext column, no wait event and no
    # log line; the event names only the code.
    from app.features.plan_generation.jobs.ai_service_wait import WAIT_EVENT, WAIT_STEP

    assert (row.status, row.progress_step) == ("queued", WAIT_STEP)
    events = db.execute(
        text("SELECT event_type, meta FROM plan_generation_events WHERE job_id=:job"),
        {"job": job_id},
    ).all()
    assert [e for e in events if e[0] == WAIT_EVENT]
    assert "UNEXPECTED_ERROR" in json.dumps([str(e[1]) for e in events])
    assert MARKER not in json.dumps([str(e[1]) for e in events])
    assert MARKER not in str(row.error_detail) and MARKER not in str(row.error_message)
    assert MARKER not in caplog.text, "Provider echo escaped through logging."


@pytest.mark.asyncio
async def test_failure_audit_outage_does_not_export_the_active_provider_exception(
    monkeypatch, caplog
):
    from app.features.plan_generation.jobs import failure_audit

    def fail_write(*args, **kwargs):
        raise RuntimeError(MARKER)

    monkeypatch.setattr(failure_audit, "write_failure_audit", fail_write)
    with caplog.at_level(logging.INFO):
        try:
            raise RuntimeError(MARKER)
        except RuntimeError:
            await failure_audit.audit_failure(
                None,
                payload={},
                job_id="privacy-test",
                code="UNEXPECTED_ERROR",
                message="Generation failed.",
            )
    assert "plan_v2_failure_audit_write_failed" in caplog.text
    assert MARKER not in caplog.text
