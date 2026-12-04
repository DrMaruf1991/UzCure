"""An interrupted provider call never blocks the patient (audit C: R5-01, R5-02, C7, C8).

Offline only: in-memory SQLite shared by the checkpoint's and the recording
leaf's own sessions (`factory`, jobs/conftest.py), the real checkpoint,
recovery provider, recording leaf, job repository, admission, single-flight
and settlement code, and in-process fake providers. No network, no vendor.

Codex's rule is kept and asserted here: a request whose outcome is unknown is
never sent again by replaying the dead job's checkpoint. What the engine got
wrong is that the rule bound the PATIENT instead of the job:

* a pending entry with no reservation row was never sent (write-ahead: no row,
  no dispatch), so it is not uncertain and the job may dispatch it;
* a reserved request with no answer holds the patient only while it can still
  be in flight (row start + its deadline, or the longest provider ceiling, plus
  a grace); after that it is abandoned - possibly billed - and recorded on the
  dead job, the dead job stays refused, and a new intent for the patient is
  admitted as a fresh job;
* a Generate never joins a terminal job (C6 joins executing work only);
* an operator can settle a cancelled or timed-out call as abandoned.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone

import pytest

from app.features.plan_generation.application import call_ledger
from app.features.plan_generation.application.candidate_recovery import (
    CandidateRecoveryProvider,
    PendingDispatchUnresolved,
)
from app.features.plan_generation.infrastructure import request_receipts as receipts
from app.features.plan_generation.infrastructure.call_recorder import (
    ClaimNotCurrentError,
    RecordingLLMProvider,
)
from app.features.plan_generation.infrastructure.candidate_checkpoint import SqlCandidateCheckpoint
from app.features.plan_generation.infrastructure.configured_policy import load_configured_policy
from app.features.plan_generation.infrastructure.historical_settlement import (
    EVENT as SETTLED_EVENT,
    SettlementRefused,
    inspect_or_settle,
    is_historically_settled,
)
from app.features.plan_generation.infrastructure.job_repo import SqlJobRepo
from app.features.plan_generation.infrastructure.unresolved_dispatch import unresolved_patient_job
from app.features.plan_generation.jobs.identity import get_worker_id
from app.features.plan_generation.jobs.recovery import release_jobs_for_shutdown
from app.models.plan_generation_call import PlanGenerationCall
from app.models.plan_generation_episode import PlanGenerationEpisode
from app.models.plan_generation_event import PlanGenerationEvent
from app.models.plan_generation_job import PlanGenerationJob
from app.models.plan_generation_request_receipt import PlanGenerationRequestReceipt
from tests.unit.test_candidate_durable_recovery import SequenceProvider, no_sleep, request, response
from tests.fixture_schema import create_tables
from tests.support import reached

JOB = "interrupted-job"
PATIENT, CLINIC, DOCTOR, OTHER_DOCTOR = 41, 11, 7, 8
STAGE = "assess_patient_context"
# Far beyond the 120 s deadline `request()` carries plus any grace; and far
# beyond the longest configured provider ceiling for a row that recorded none.
LONG_AGO = timedelta(hours=2)


@pytest.fixture(autouse=True)
def _outside_any_run():
    yield
    call_ledger._CONTEXT.set(None)


@pytest.fixture
def ledger(factory):
    """The jobs/conftest ledger plus the admission tables a new Generate writes."""
    create_tables(
        factory.kw["bind"],
        [PlanGenerationEpisode.__table__, PlanGenerationRequestReceipt.__table__],
    )
    return factory


@pytest.fixture
def operator_attribution(ledger):
    """SQLite has no settlement trigger: stamp the role the PostgreSQL trigger
    stamps, as tests/unit/test_historical_dispatch_settlement.py does. Not
    production logic; the role check itself is PostgreSQL-tested."""
    from sqlalchemy import event
    from sqlalchemy.orm import Session

    def attest(session, _context, _instances):
        for item in session.new:
            if isinstance(item, PlanGenerationEvent) and item.event_type == SETTLED_EVENT:
                item.settlement_db_role = "unit-test-operator"
                item.settlement_session_role = "unit-test-session"

    event.listen(Session, "before_flush", attest)
    yield
    event.remove(Session, "before_flush", attest)


# ---- the job and its interrupted runs -------------------------------------


def seed(factory) -> None:
    with factory() as db:
        db.add(
            PlanGenerationJob(
                id=JOB,
                doctor_id=DOCTOR,
                clinic_id=CLINIC,
                patient_id=PATIENT,
                request_payload={},
                request_hash="h",
                status="running",
                worker_id=get_worker_id(),
                attempt_count=1,
            )
        )
        db.commit()


def checkpoint() -> SqlCandidateCheckpoint:
    return SqlCandidateCheckpoint(
        subject={"job_id": JOB, "patient_id": PATIENT, "clinic_id": CLINIC, "doctor_id": DOCTOR},
        policy_hash=load_configured_policy().policy_hash(),
        worker_id=get_worker_id(),
    )


def entry(factory) -> dict:
    with factory() as db:
        doc = db.get(PlanGenerationJob, JOB).candidate_checkpoint_json
    return next(v for k, v in doc["entries"].items() if k.startswith("llm:"))


def calls(factory) -> list[PlanGenerationCall]:
    with factory() as db:
        return db.query(PlanGenerationCall).filter_by(job_id=JOB).order_by(PlanGenerationCall.id).all()


def jobs(factory) -> list[PlanGenerationJob]:
    with factory() as db:
        return db.query(PlanGenerationJob).order_by(PlanGenerationJob.created_at).all()


def job(factory, job_id: str = JOB) -> PlanGenerationJob:
    with factory() as db:
        return db.get(PlanGenerationJob, job_id)


def started(factory, ago: timedelta, **changes) -> None:
    """The physical request started `ago` before now (elapsed time, simulated)."""
    with factory() as db:
        db.query(PlanGenerationCall).filter_by(job_id=JOB).update(
            {"started_at": datetime.now(timezone.utc) - ago, **changes}
        )
        db.commit()


def fail_unresolved(factory) -> None:
    """The worker's terminal write for PendingDispatchUnresolved."""
    with factory() as db:
        db.query(PlanGenerationJob).filter_by(id=JOB).update(
            {
                "status": "failed",
                "error_code": "CANDIDATE_DISPATCH_UNRESOLVED",
                "progress_step": STAGE,
                "worker_id": None,
            }
        )
        db.commit()


class Blocking:
    """A vendor request in flight: it never answers until cancelled."""

    def __init__(self) -> None:
        self.calls = 0
        self.entered = asyncio.Event()

    async def call_with_tool(self, req):
        self.calls += 1
        self.entered.set()
        await asyncio.sleep(3600)


async def cancel_mid_call(factory) -> Blocking:
    """Doctor DELETE while the provider call is in flight (probe C1)."""
    seed(factory)
    call_ledger.begin(JOB, 1)
    leaf = Blocking()
    run = asyncio.create_task(
        CandidateRecoveryProvider(RecordingLLMProvider(leaf), checkpoint(), sleep=no_sleep)
        .call_with_tool(request())
    )
    await reached(leaf.entered, run)
    with factory() as db:
        assert await SqlJobRepo(db).cancel(job_id=JOB, doctor_id=DOCTOR, clinic_id=CLINIC)
    run.cancel()
    with pytest.raises(asyncio.CancelledError):
        await run
    call_ledger._CONTEXT.set(None)
    assert leaf.calls == 1
    return leaf


async def shutdown_mid_call(factory) -> None:
    """Deploy drain cancels the call; the next claim refuses to re-send it (probe C2)."""
    seed(factory)
    call_ledger.begin(JOB, 1)
    leaf = Blocking()
    run = asyncio.create_task(
        CandidateRecoveryProvider(RecordingLLMProvider(leaf), checkpoint(), sleep=no_sleep)
        .call_with_tool(request())
    )
    await reached(leaf.entered, run)
    run.cancel()  # app/main.py shutdown drain
    with pytest.raises(asyncio.CancelledError):
        await run
    with factory() as db:
        assert release_jobs_for_shutdown(db, worker_id=get_worker_id()) == 1
        repo = SqlJobRepo(db)
        assert await repo.mark_running(job_id=JOB, worker_id=get_worker_id())
        attempt = repo.claimed_attempt
    call_ledger.begin(JOB, attempt)
    fresh = SequenceProvider(response())
    with pytest.raises(PendingDispatchUnresolved):
        await CandidateRecoveryProvider(
            RecordingLLMProvider(fresh), checkpoint(), sleep=no_sleep
        ).call_with_tool(request())
    assert fresh.requests == [], "resume re-sent a request whose outcome is unknown"
    call_ledger._CONTEXT.set(None)
    fail_unresolved(factory)


class StopBeforeReservation:
    """The run is stopped after the checkpoint wrote `pending` and before the
    recording leaf reserves the physical call: `stop` commits in between."""

    def __init__(self, factory, inner, stop) -> None:
        self.factory, self.inner, self.stop = factory, inner, stop

    async def call_with_tool(self, req):
        with self.factory() as db:
            self.stop(db)
            db.commit()
        return await self.inner.call_with_tool(req)


def doctor_cancels(db) -> None:
    db.query(PlanGenerationJob).filter_by(id=JOB).update({"status": "cancelled"})


def deploy_releases(db) -> None:
    assert release_jobs_for_shutdown(db, worker_id=get_worker_id()) == 1


async def stop_before_reservation(factory, stop) -> SequenceProvider:
    seed(factory)
    call_ledger.begin(JOB, 1)
    leaf = SequenceProvider(response())
    with pytest.raises(ClaimNotCurrentError):
        await CandidateRecoveryProvider(
            StopBeforeReservation(factory, RecordingLLMProvider(leaf), stop),
            checkpoint(),
            sleep=no_sleep,
        ).call_with_tool(request())
    call_ledger._CONTEXT.set(None)
    assert leaf.requests == [] and calls(factory) == []
    assert entry(factory)["state"] == "pending"
    return leaf


async def claim(factory) -> int:
    with factory() as db:
        repo = SqlJobRepo(db)
        assert await repo.mark_running(job_id=JOB, worker_id=get_worker_id())
        return repo.claimed_attempt


# ---- a new Generate, as POST /jobs makes it -------------------------------

REFUSED_AS_UNRESOLVED = {"CancelledDispatchUnresolved", "DispatchUnresolved"}


async def generate(factory, *, doctor: int = DOCTOR, request_hash: str = "fresh-intent-hash",
                   key: str = "new-intent-key"):
    async def prepare_payload():
        return {"patient_id": PATIENT, "doctor_id": doctor, "clinic_id": CLINIC}, request_hash

    with factory() as db:
        try:
            return await receipts.enqueue_submission(
                db,
                doctor_id=doctor,
                clinic_id=CLINIC,
                idempotency_key=key,
                client_request_hash=request_hash + key,
                prepare_payload=prepare_payload,
            )
        except ValueError as refusal:  # every admission refusal is a ValueError
            return refusal


def refused_as_unresolved(answer) -> bool:
    return type(answer).__name__ in REFUSED_AS_UNRESOLVED


async def observed(factory, job_id: str = JOB):
    with factory() as db:
        return await SqlJobRepo(db).get(job_id=job_id, doctor_id=DOCTOR, clinic_id=CLINIC)


async def retry(factory) -> str:
    with factory() as db:
        return await SqlJobRepo(db).requeue_for_manual_retry(
            job_id=JOB, doctor_id=DOCTOR, clinic_id=CLINIC, max_manual_retries=2
        )


# ---- 1. never sent is not uncertain (R5-02, probe C3 inverted) -------------


async def test_a_pending_entry_with_no_reservation_was_never_sent_and_holds_no_patient(ledger):
    await stop_before_reservation(ledger, doctor_cancels)
    with ledger() as db:
        assert unresolved_patient_job(db, patient_id=PATIENT, clinic_id=CLINIC) is None
    assert (await observed(ledger)).dispatch_recovery["state"] == "not_dispatched"
    answer = await generate(ledger)
    assert not isinstance(answer, Exception), answer
    assert answer.created and not answer.joined and answer.job_id != JOB
    assert job(ledger).status == "cancelled"


async def test_the_next_claim_sends_a_never_sent_dispatch_exactly_once(ledger):
    await stop_before_reservation(ledger, deploy_releases)
    attempt = await claim(ledger)
    call_ledger.begin(JOB, attempt)
    vendor = SequenceProvider(response())
    answer = await CandidateRecoveryProvider(
        RecordingLLMProvider(vendor), checkpoint(), sleep=no_sleep
    ).call_with_tool(request())
    assert answer.tool_input == response().tool_input
    assert len(vendor.requests) == 1
    assert [c.outcome for c in calls(ledger)] == ["completed"]
    assert entry(ledger)["state"] == "complete"


async def test_the_dead_jobs_own_retry_dispatches_a_never_sent_call_once(ledger):
    await stop_before_reservation(ledger, deploy_releases)
    fail_unresolved(ledger)
    assert (await observed(ledger)).retry_confirmed_after_uncertainty is True
    assert await retry(ledger) == "queued"
    with ledger() as db:
        event = db.query(PlanGenerationEvent).filter_by(job_id=JOB, event_type="manual_retry").one()
        assert [r["error_type"] for r in event.meta["reset_calls"]] == ["DispatchNeverSent"]
        assert event.meta["dispatches_never_sent"] == 1
        assert event.meta["late_receipts_reconciled"] is False
    attempt = await claim(ledger)
    call_ledger.begin(JOB, attempt)
    vendor = SequenceProvider(response())
    await CandidateRecoveryProvider(
        RecordingLLMProvider(vendor), checkpoint(), sleep=no_sleep
    ).call_with_tool(request())
    assert len(vendor.requests) == 1 and len(calls(ledger)) == 1


async def test_a_dispatch_of_the_reading_claim_itself_is_never_called_unsent(ledger):
    """The proof needs a claim that can no longer reserve. Inside the claim that
    wrote `pending`, a missing row may be a reservation still being made."""
    seed(ledger)
    call_ledger.begin(JOB, 1)
    cp = checkpoint()
    record = {"state": "pending", "attempts": 1, "stage": STAGE, "prompt_sha": "p", "schema": {}}
    await cp.write("llm:" + STAGE + ":p", record)
    assert await cp.dispatched(await cp.read("llm:" + STAGE + ":p")) is True


# ---- 2. sent but unknown releases the patient after its deadline (R5-01) ---


@pytest.mark.parametrize("transport", ["cancelled", "pending", "timeout"])
async def test_an_unanswered_call_holds_the_patient_until_its_deadline_then_a_new_generate_is_admitted(
    ledger, transport
):
    await cancel_mid_call(ledger)
    # cancelled: the doctor's DELETE; pending: the process was killed mid-call;
    # timeout: the client deadline fired and the process died before `failed`.
    started(ledger, timedelta(0), outcome=transport)
    request_id = calls(ledger)[0].id

    # Before the deadline: the current refusal stays, for everyone.
    held = await generate(ledger)
    assert refused_as_unresolved(held), held
    assert isinstance(await generate(ledger, doctor=OTHER_DOCTOR, key="other"),
                      receipts.PatientGenerationInFlight)
    assert len(jobs(ledger)) == 1
    assert (await observed(ledger)).dispatch_recovery["state"] == "unresolved"

    started(ledger, LONG_AGO)  # the request can no longer be in flight

    seen = await observed(ledger)
    assert seen.dispatch_recovery["state"] == "abandoned"
    assert seen.dispatch_recovery["replay_authorized"] is False
    admitted = await generate(ledger, key="after-the-deadline")
    assert not isinstance(admitted, Exception), admitted
    assert admitted.created and not admitted.joined and admitted.job_id != JOB
    assert {j.id: j.status for j in jobs(ledger)} == {JOB: "cancelled", admitted.job_id: "queued"}

    # Recorded durably on the dead job, possibly billed, never a replay grant.
    with ledger() as db:
        record = db.query(PlanGenerationEvent).filter_by(
            job_id=JOB, event_type="dispatch_abandoned"
        ).one()
    meta = record.meta
    assert meta["disposition"] == "abandoned_possibly_billed"
    assert meta["replay_authorized"] is False
    assert meta["released_by_job_id"] == admitted.job_id
    [abandoned] = meta["calls"]
    assert abandoned["call_id"] == request_id and abandoned["outcome"] == transport
    assert abandoned["stage"] == STAGE and abandoned["deadline_s"] == 120
    # The possible cost from the request size: the reserved request's tokens
    # and its output ceiling; dollars only where the row names its model.
    assert abandoned["input_tokens_estimate"] > 0
    assert abandoned["output_tokens_cap"] == request().max_output_tokens
    assert abandoned["possible_cost_usd"] is None and meta["possible_cost_usd"] is None


async def test_a_shutdown_mid_call_never_joins_the_dead_job_and_releases_after_its_deadline(ledger):
    await shutdown_mid_call(ledger)
    assert await retry(ledger) == "not_retryable"

    # C8: a new intent and the identical request both stay off the dead job.
    for answer in (
        await generate(ledger),
        await generate(ledger, request_hash="h", key="same-content-new-key"),
    ):
        assert refused_as_unresolved(answer), answer
    assert len(jobs(ledger)) == 1

    started(ledger, LONG_AGO)
    seen = await observed(ledger)
    assert seen.dispatch_recovery["state"] == "abandoned"
    assert seen.retry_blocked_by_uncertainty is True
    admitted = await generate(ledger, key="after-the-deadline")
    assert not isinstance(admitted, Exception), admitted
    assert admitted.created and not admitted.joined and admitted.job_id != JOB

    # Codex's rule, kept: the dead job is never resumed, so its unknown request
    # is never sent again.
    assert await retry(ledger) == "not_retryable"
    assert job(ledger).status == "failed" and len(calls(ledger)) == 1


async def test_a_request_that_recorded_no_deadline_waits_for_the_routed_provider_ceiling(ledger):
    await cancel_mid_call(ledger)
    # Longer than the 120 s it would have carried, shorter than the routed leaf's
    # ceiling (LLM_TIMEOUT_OPENAI, the 180 s generation contract) plus grace.
    started(ledger, timedelta(seconds=200), deadline_s=None)
    assert refused_as_unresolved(await generate(ledger))
    # Past that ceiling no engine request can still be in flight (V2-C85): the
    # patient is released, not held for the 1080 s of a vendor the engine no
    # longer routes.
    started(ledger, timedelta(minutes=10), deadline_s=None)
    released = await generate(ledger, key="after-the-routed-ceiling")
    assert not isinstance(released, Exception) and released.created, released


async def test_a_pending_row_alone_keeps_the_poll_revalidating_the_release(ledger):
    """The release is a moment, not a write: an ended job held by a reserved row
    and nothing else must not take the fast 304 and show `unresolved` past it."""
    with ledger() as db:
        db.add(PlanGenerationJob(id=JOB, doctor_id=DOCTOR, clinic_id=CLINIC, patient_id=PATIENT,
                                 request_payload={}, request_hash="h", status="cancelled"))
        db.add(PlanGenerationCall(job_id=JOB, stage=STAGE, outcome="pending", deadline_s=120))
        db.commit()
    with ledger() as db:
        fingerprint = await SqlJobRepo(db).poll_fingerprint(
            job_id=JOB, doctor_id=DOCTOR, clinic_id=CLINIC
        )
    # (status, step, updated_at, edits, ledger, calls, episode, recovery_sensitive, liveness, media ids)
    assert fingerprint[7] is True, "recovery-sensitive: validated before any 304"
    assert (await observed(ledger)).dispatch_recovery["state"] == "unresolved"
    started(ledger, LONG_AGO)
    assert (await observed(ledger)).dispatch_recovery["state"] == "abandoned"


async def test_the_refusal_answers_409_with_its_code_and_when_to_come_back(monkeypatch):
    from types import SimpleNamespace

    from fastapi import HTTPException, Response

    from app.features.plan_generation.api import routes
    from app.features.plan_generation.api.schemas import GeneratePlanRequestDTO
    from app.features.plan_generation.infrastructure.request_receipts import DispatchUnresolved

    until = datetime.now(timezone.utc) + timedelta(seconds=90)

    async def enqueue(*args, **kwargs):
        raise DispatchUnresolved("held", job_id=JOB, in_flight_until=until)

    monkeypatch.setattr(routes, "assert_patient_access", lambda *args: None)
    monkeypatch.setattr(routes, "enqueue_submission", enqueue)
    body = GeneratePlanRequestDTO(
        patient_id=PATIENT,
        case_history_text=(
            "Right knee replacement, day 5: seventy year old man, weight bearing as tolerated, "
            "pain four of ten, walking with a frame, cleared for early mobilisation."
        ),
        output_language="en",
    )
    with pytest.raises(HTTPException) as refused:
        await routes.enqueue_plan_job(
            request=None, body=body, response=Response(), idempotency_key=None, db=object(),
            current_user=SimpleNamespace(id=DOCTOR, role="doctor"), clinic_id=CLINIC,
        )
    assert refused.value.status_code == 409
    assert refused.value.detail["code"] == "CANDIDATE_DISPATCH_UNRESOLVED"
    assert 80 <= int(refused.value.headers["Retry-After"]) <= 91


# ---- 3. single flight joins only executing work (C6, C8) -------------------


async def test_single_flight_still_joins_a_generation_that_is_executing(ledger):
    first = await generate(ledger, key="first")
    second = await generate(ledger, key="second", request_hash="changed-case")
    assert second.joined and second.job_id == first.job_id
    # A colleague joins it too (owner decision RC-6, C6).
    third = await generate(ledger, doctor=OTHER_DOCTOR, key="third")
    assert third.joined and third.job_id == first.job_id


# ---- 4. operator settlement of a cancelled or timed-out call ---------------


def settle(db, **extra):
    return inspect_or_settle(
        db, job_id=JOB, clinic_id=CLINIC, patient_id=PATIENT, doctor_id=DOCTOR,
        operator="qa-operator", **extra,
    )


REASON = "doctor cancelled mid-call; vendor outcome unknown; not replayed"


@pytest.mark.parametrize("transport", ["cancelled", "timeout"])
async def test_the_operator_settles_a_cancelled_or_timed_out_call_as_abandoned(
    ledger, operator_attribution, transport
):
    await cancel_mid_call(ledger)
    started(ledger, timedelta(0), outcome=transport)
    request_id = calls(ledger)[0].id
    before = entry(ledger)
    with ledger() as db:
        with pytest.raises(SettlementRefused, match="physical_receipt_unresolved"):
            settle(db)  # a confirmed-receipt settlement still needs a completed call
        dry = settle(db, abandon_reason=REASON)
        assert dry["proof"]["abandoned_receipt_ids"] == [request_id]
        assert dry["proof"]["replay_authorized"] is False and not dry["applied"]
        applied = settle(db, abandon_reason=REASON, apply=True, expected_proof_hash=dry["review_hash"])
        db.commit()
        assert applied["applied"] and not applied["generation_started"]
        dead = db.get(PlanGenerationJob, JOB)
        assert is_historically_settled(db, dead)
        # Released now, by the operator, without waiting for the deadline.
        assert unresolved_patient_job(db, patient_id=PATIENT, clinic_id=CLINIC) is None
        event = db.query(PlanGenerationEvent).filter_by(job_id=JOB, event_type=SETTLED_EVENT).one()
        assert event.meta["abandon_reason"] == REASON
    assert entry(ledger) == before and calls(ledger)[0].outcome == transport
    admitted = await generate(ledger, key="after-settlement")
    assert not isinstance(admitted, Exception) and admitted.created, admitted


async def test_the_operator_cannot_abandon_a_request_that_may_still_be_in_flight(
    ledger, operator_attribution
):
    await cancel_mid_call(ledger)
    started(ledger, timedelta(0), outcome="pending", ended_at=None)
    with ledger() as db:
        with pytest.raises(SettlementRefused, match="physical_receipt_in_flight"):
            settle(db, abandon_reason=REASON)
        with pytest.raises(SettlementRefused, match="abandon_reason_required"):
            settle(db, abandon_reason="x")
    started(ledger, LONG_AGO, outcome="pending", ended_at=None)
    with ledger() as db:
        assert settle(db, abandon_reason=REASON)["proof"]["abandoned_receipt_ids"] == [
            calls(ledger)[0].id
        ]
