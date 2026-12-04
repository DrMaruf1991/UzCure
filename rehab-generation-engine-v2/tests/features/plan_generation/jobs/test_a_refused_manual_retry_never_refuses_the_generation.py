"""NEVER-FAIL e13 (owner 2026-10-04): the manual-retry mechanics never stop a generation.

Inventory e13 lists the refusals around the doctor's manual Retry and Generate:
JOB_NOT_RETRYABLE, JOB_SUPERSEDED, RETRY_LIMIT_REACHED (POST /jobs/{id}/retry),
PATIENT_GENERATION_IN_PROGRESS, SUBMISSION_INTENT_CONFLICT (POST /jobs), and a
GenerationEpisodeInFlight that admission re-raised on its second attempt with no
handler: an untyped 500. Its decided design is "AutoResume replaces manual
retry": a transient cause waits and resumes (ai_service_wait), an operator's
cause is held (d28, d29, e5-e8, e10, e12), a deploy mid-job carries forward
(e9), an internal stop is a doctor draft. What is left of the manual Retry is a
job that failed before those changes; these tests prove its refusals never
stop the doctor's generation, and that no refusal is an untyped 500.
"""

from __future__ import annotations

import asyncio

import pytest

from app.features.plan_generation.infrastructure.job_repo import SqlJobRepo
from app.models.plan_generation_job import PlanGenerationJob
from tests.features.plan_generation.jobs.test_an_interrupted_call_never_blocks_the_patient import (  # noqa: F401
    CLINIC,
    DOCTOR,
    PATIENT,
    generate,
    ledger,
)


def _legacy_failure(factory, *, job_id: str, request_hash: str, error_code: str) -> None:
    with factory() as db:
        db.add(
            PlanGenerationJob(
                id=job_id,
                doctor_id=DOCTOR,
                clinic_id=CLINIC,
                patient_id=PATIENT,
                request_payload={"output_language": "en"},
                request_hash=request_hash,
                status="failed",
                progress_step="author_grounded_rehabilitation_plan",
                error_code=error_code,
                failure_class="validation",
                attempt_count=3,
            )
        )
        db.commit()


@pytest.mark.parametrize("error_code", ["CANDIDATE_TECHNICAL_FAILURE:EVIDENCE_NOT_FOUND", "PROVIDER_TIMEOUT"])
async def test_a_job_whose_retry_is_refused_leaves_the_generate_open(ledger, error_code):
    """The same input, Generate again: a new job is admitted - not joined to the
    failed one, not answered by it, not refused."""
    _legacy_failure(ledger, job_id="old-failure", request_hash="same-input", error_code=error_code)
    with ledger() as db:
        verdict = await SqlJobRepo(db).requeue_for_manual_retry(
            job_id="old-failure", doctor_id=DOCTOR, clinic_id=CLINIC, max_manual_retries=0
        )
    assert verdict in {"not_retryable", "exhausted"}, verdict

    answer = await generate(ledger, request_hash="same-input")
    assert not isinstance(answer, Exception), answer
    assert answer.created and not answer.joined and not getattr(answer, "reused", False)
    assert answer.job_id != "old-failure"


def test_an_episode_in_flight_race_answers_409_with_its_code_not_an_untyped_500(monkeypatch):
    from app.core.exception_handler import AppException
    from app.services.generation_episode import GenerationEpisodeInFlight
    from tests.features.plan_generation.infrastructure.test_patient_single_flight import _enqueue_route

    with pytest.raises(AppException) as raised:
        _enqueue_route(monkeypatch, GenerationEpisodeInFlight("A patient generation or approval is in progress"))
    assert raised.value.status_code == 409
    assert raised.value.code == "PATIENT_GENERATION_IN_PROGRESS"
