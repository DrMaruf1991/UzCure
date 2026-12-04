"""A new Generate for the same request never re-buys a dead job's completed call (RC-1).

Offline: the jobs/conftest in-memory ledger, the real checkpoint, recovery
provider and recording leaf, and in-process fake providers. No network.

Before the fix the checkpoint identity bound every paid answer to its job id:
when a job died mid-author (deploy cancel, SIGKILL, crash) it failed
CANDIDATE_DISPATCH_UNRESOLVED, its Retry was refused, and the doctor's next
Generate - a new job - bought the completed assessment again.
"""

from __future__ import annotations

import asyncio
from dataclasses import replace

import pytest

from app.features.plan_generation.application import call_ledger
from app.features.plan_generation.application.candidate_recovery import (
    CandidateRecoveryProvider,
)
from app.features.plan_generation.infrastructure.call_recorder import RecordingLLMProvider
from app.features.plan_generation.infrastructure.candidate_checkpoint import SqlCandidateCheckpoint
from app.features.plan_generation.infrastructure.configured_policy import load_configured_policy
from app.features.plan_generation.jobs.identity import get_worker_id
from app.models.plan_generation_call import PlanGenerationCall
from app.models.plan_generation_event import PlanGenerationEvent
from app.models.plan_generation_job import PlanGenerationJob
from tests.unit.test_candidate_durable_recovery import SequenceProvider, no_sleep, request, response
from tests.support import reached

DEAD, NEW = "dead-job", "new-job"
PATIENT, CLINIC, DOCTOR = 41, 11, 7
ASSESS, AUTHOR = "assess_patient_context", "author_grounded_rehabilitation_plan"
ADOPTION_EVENT = "completed_calls_adopted"  # candidate_checkpoint.ADOPTION_EVENT


@pytest.fixture(autouse=True)
def _outside_any_run():
    yield
    call_ledger._CONTEXT.set(None)


def author_request():
    return replace(
        request(),
        generation_stage=AUTHOR,
        tool_name="author",
        user_message='{"assessment": "from layer 1", "evidence": []}',
    )


def seed(factory, job_id: str, *, request_hash: str = "same-request") -> None:
    with factory() as db:
        db.add(
            PlanGenerationJob(
                id=job_id,
                doctor_id=DOCTOR,
                clinic_id=CLINIC,
                patient_id=PATIENT,
                request_payload={},
                request_hash=request_hash,
                status="running",
                worker_id=get_worker_id(),
                attempt_count=1,
            )
        )
        db.commit()


def checkpoint(job_id: str, *, policy_hash: str | None = None) -> SqlCandidateCheckpoint:
    return SqlCandidateCheckpoint(
        subject={"job_id": job_id, "patient_id": PATIENT, "clinic_id": CLINIC, "doctor_id": DOCTOR},
        policy_hash=policy_hash or load_configured_policy().policy_hash(),
        worker_id=get_worker_id(),
    )


class Blocking:
    """A vendor request in flight: it never answers until cancelled."""

    def __init__(self) -> None:
        self.entered = asyncio.Event()

    async def call_with_tool(self, req):
        self.entered.set()
        await asyncio.sleep(3600)


async def die_mid_author(factory, *, status="failed", code="CANDIDATE_DISPATCH_UNRESOLVED",
                         step=AUTHOR) -> None:
    """The dead job: assessment answered and paid, authoring cut mid-request."""
    seed(factory, DEAD)
    call_ledger.begin(DEAD, 1)
    provider = CandidateRecoveryProvider(
        RecordingLLMProvider(SequenceProvider(response())), checkpoint(DEAD), sleep=no_sleep
    )
    await provider.call_with_tool(request())
    leaf = Blocking()
    run = asyncio.create_task(
        CandidateRecoveryProvider(
            RecordingLLMProvider(leaf), checkpoint(DEAD), sleep=no_sleep
        ).call_with_tool(author_request())
    )
    await reached(leaf.entered, run)
    run.cancel()  # the process went away mid-call
    with pytest.raises(asyncio.CancelledError):
        await run
    call_ledger._CONTEXT.set(None)
    with factory() as db:
        db.query(PlanGenerationJob).filter_by(id=DEAD).update(
            {"status": status, "error_code": code, "progress_step": step, "worker_id": None}
        )
        db.commit()


async def generate_again(factory, *, policy_hash=None, request_hash="same-request"):
    """The doctor's next Generate: a NEW job running both layers again."""
    seed(factory, NEW, request_hash=request_hash)
    call_ledger.begin(NEW, 1)
    vendor = SequenceProvider(response(), response())
    provider = CandidateRecoveryProvider(
        RecordingLLMProvider(vendor), checkpoint(NEW, policy_hash=policy_hash), sleep=no_sleep
    )
    assessed = await provider.call_with_tool(request())
    await provider.call_with_tool(author_request())
    call_ledger._CONTEXT.set(None)
    return vendor, assessed


def physical(factory, job_id: str) -> list[str]:
    with factory() as db:
        rows = db.query(PlanGenerationCall).filter_by(job_id=job_id).order_by(PlanGenerationCall.id)
        return [row.stage for row in rows]


def adoption_events(factory, job_id: str) -> list[dict]:
    with factory() as db:
        return [
            row.meta
            for row in db.query(PlanGenerationEvent).filter_by(
                job_id=job_id, event_type=ADOPTION_EVENT
            )
        ]


@pytest.mark.asyncio
async def test_the_next_generate_replays_the_completed_assessment_and_buys_only_authoring(factory):
    await die_mid_author(factory)
    assert physical(factory, DEAD) == [ASSESS, AUTHOR]

    vendor, assessed = await generate_again(factory)

    assert [r.generation_stage for r in vendor.requests] == [AUTHOR], (
        "the completed assessment was bought a second time"
    )
    assert assessed.replayed is True and assessed.tool_input == response().tool_input
    assert physical(factory, NEW) == [AUTHOR]
    [event] = adoption_events(factory, NEW)
    assert event["donor_job_id"] == DEAD
    assert [row["stage"] for row in event["adopted"]] == [ASSESS]
    # The adopted answer is copied into this job with its provenance.
    with factory() as db:
        entries = db.get(PlanGenerationJob, NEW).candidate_checkpoint_json["entries"]
    assess_entry = next(v for k, v in entries.items() if k.startswith(f"llm:{ASSESS}:"))
    assert assess_entry["adopted_from"]["job_id"] == DEAD
    assert assess_entry["adopted_from"]["call_id"] is not None


@pytest.mark.asyncio
async def test_a_cancelled_job_donates_its_completed_assessment_too(factory):
    await die_mid_author(factory, status="cancelled", code=None)
    vendor, _ = await generate_again(factory)
    assert [r.generation_stage for r in vendor.requests] == [AUTHOR]


@pytest.mark.asyncio
async def test_nothing_is_adopted_under_another_policy(factory):
    await die_mid_author(factory)
    vendor, assessed = await generate_again(factory, policy_hash="another-policy")
    assert [r.generation_stage for r in vendor.requests] == [ASSESS, AUTHOR]
    assert assessed.replayed is False
    assert adoption_events(factory, NEW) == []


@pytest.mark.asyncio
async def test_nothing_is_adopted_for_a_different_request(factory):
    await die_mid_author(factory)
    vendor, _ = await generate_again(factory, request_hash="changed-case")
    assert [r.generation_stage for r in vendor.requests] == [ASSESS, AUTHOR]


@pytest.mark.asyncio
async def test_a_succeeded_job_is_never_a_donor(factory):
    await die_mid_author(factory, status="succeeded", code=None)
    vendor, _ = await generate_again(factory)
    assert [r.generation_stage for r in vendor.requests] == [ASSESS, AUTHOR]


@pytest.mark.asyncio
async def test_an_answer_the_dead_job_failed_on_is_not_adopted(factory):
    # A failure decided on the assessment's own content: a Retry of the dead
    # job would re-assess (reset_for_retry), so a new job must too.
    await die_mid_author(factory, code="SAFETY_BLOCKED", step=ASSESS)
    vendor, _ = await generate_again(factory)
    assert [r.generation_stage for r in vendor.requests] == [ASSESS, AUTHOR]


@pytest.mark.asyncio
async def test_a_stored_answer_that_no_longer_fits_its_schema_is_not_adopted(factory):
    await die_mid_author(factory)
    with factory() as db:
        db.query(PlanGenerationCall).filter_by(job_id=DEAD, stage=ASSESS).update(
            {"response_json": {"unexpected": True}}
        )
        db.commit()
    vendor, _ = await generate_again(factory)
    assert [r.generation_stage for r in vendor.requests] == [ASSESS, AUTHOR]


@pytest.mark.asyncio
async def test_after_a_429_the_next_generate_buys_only_the_layer_that_hit_it(factory):
    """HX L-08 / F-01 / R1-06 (job 9ae55e, $0.377): a rate-limited job's doctor
    pressed Generate again, and the new episode's empty checkpoint re-bought
    every completed stage. The failed donor's completed assessment is adopted;
    only the layer the 429 stopped is bought."""
    await die_mid_author(factory, status="failed", code="PROVIDER_RATE_LIMIT")
    vendor, assessed = await generate_again(factory)
    assert [r.generation_stage for r in vendor.requests] == [AUTHOR], (
        "the completed assessment was bought again after the 429"
    )
    assert assessed.replayed is True
