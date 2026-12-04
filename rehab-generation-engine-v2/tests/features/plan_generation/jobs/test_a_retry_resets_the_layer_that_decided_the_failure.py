"""A doctor's retry dispatches fresh from the layer that produced the content
the failure was decided on, and every layer after it; replaying that content
would reproduce the same deterministic failure (program C5, P2-T5 fix round 1).

Driven end to end on SQLite: the real checkpoint, the real retry write and the
real recovery provider, which is what decides between replay and dispatch.
The `factory` fixture (jobs/conftest.py) is the shared in-memory ledger."""

from __future__ import annotations

from dataclasses import replace

import pytest

from app.features.plan_generation.application.candidate_recovery import (
    CandidateRecoveryProvider,
)
from app.features.plan_generation.infrastructure.candidate_checkpoint import (
    SqlCandidateCheckpoint,
)
from app.features.plan_generation.infrastructure.job_repo import SqlJobRepo
from app.models.plan_generation_event import PlanGenerationEvent
from app.models.plan_generation_job import PlanGenerationJob
from tests.unit.test_candidate_durable_recovery import (
    SequenceProvider,
    no_sleep,
    request,
    response,
)

JOB = "retry-rule-job"
SUBJECT = {"job_id": JOB, "patient_id": None, "clinic_id": 11, "doctor_id": 7}
A = "assess_patient_context"
W = "author_grounded_rehabilitation_plan"
V = "verify_complete_artifact"
R = "repair_rejected_artifact_paths"
# The layers a run has completed when its progress_step reads this stage.
REACHED = {A: (A,), W: (A, W), V: (A, W, V), R: (A, W, V, R)}


def checkpoint() -> SqlCandidateCheckpoint:
    return SqlCandidateCheckpoint(subject=SUBJECT, policy_hash="policy", worker_id="worker")


def stage_request(stage: str, text: str = "case"):
    return replace(request(), generation_stage=stage, user_message=text)


async def dispatches(stage: str, *answers) -> int:
    """Run one layer's call through the recovery provider; count what it bought."""
    provider = SequenceProvider(*(answers or (response(),)))
    try:
        await CandidateRecoveryProvider(provider, checkpoint(), sleep=no_sleep).call_with_tool(
            stage_request(stage)
        )
    except Exception:  # noqa: BLE001 - a failing layer is part of the setup
        pass
    return len(provider.requests)


def seed_running_job(factory) -> None:
    with factory() as db:
        db.add(
            PlanGenerationJob(
                id=JOB,
                doctor_id=7,
                clinic_id=11,
                request_payload={},
                request_hash="h",
                status="running",
                worker_id="worker",
                attempt_count=1,
            )
        )
        db.commit()


def fail(factory, *, error_code: str, progress_step: str) -> None:
    # mark_failed keeps progress_step: the only record of where it stopped.
    with factory() as db:
        db.query(PlanGenerationJob).filter_by(id=JOB).update(
            {"status": "failed", "error_code": error_code, "progress_step": progress_step}
        )
        db.commit()


async def retry_and_claim(factory) -> tuple[dict, dict]:
    """POST /jobs/{id}/retry's write, then the dispatcher's claim."""
    with factory() as db:
        repo = SqlJobRepo(db)
        assert (
            await repo.requeue_for_manual_retry(
                job_id=JOB, doctor_id=7, clinic_id=11, max_manual_retries=2
            )
            == "queued"
        )
        assert await repo.mark_running(job_id=JOB, worker_id="worker") is True
        meta = (
            db.query(PlanGenerationEvent.meta)
            .filter_by(job_id=JOB, event_type="manual_retry")
            .scalar()
        )
        return meta, dict(db.get(PlanGenerationJob, JOB).candidate_checkpoint_json["entries"])


@pytest.mark.parametrize(
    "error_code,progress_step,reset_from,fresh",
    [
        # Each decided on content whose records are all complete, so no
        # failed record marks the layer (review Important 1, probe D).
        ("CANDIDATE_TECHNICAL_FAILURE:missing_required_fields", A, "understanding", (A,)),
        ("CANDIDATE_TECHNICAL_FAILURE:missing_required_fields", W, "authoring", (W,)),
        # The delivered plan, checked after verification and repair.
        ("CANDIDATE_TECHNICAL_FAILURE:missing_required_fields", R, "authoring", (W, V, R)),
        ("CANDIDATE_TECHNICAL_FAILURE:unknown_id_referenced", W, "authoring", (W,)),
        # The author abstained for want of evidence: search again, author again.
        ("CANDIDATE_TECHNICAL_FAILURE:evidence_unavailable", W, "evidence", (W,)),
        ("CANDIDATE_TECHNICAL_FAILURE:claim_unverified", V, "authoring", (W, V)),
        ("CANDIDATE_TECHNICAL_FAILURE:registry_binding_missing", R, "authoring", (W, V, R)),
        # Verdicts on the VERIFIER's own output re-verify only: a batch's
        # envelope (the job code carries no kind) and the merged verdicts.
        ("CANDIDATE_TECHNICAL_FAILURE", V, "verification", (V,)),
        ("CANDIDATE_TECHNICAL_FAILURE:unknown_id_referenced", V, "verification", (V,)),
        # At verification this kind is also the delivered body's: re-author.
        ("CANDIDATE_TECHNICAL_FAILURE:missing_required_fields", V, "authoring", (W, V)),
    ],
)
async def test_a_retry_dispatches_fresh_from_the_layer_that_produced_the_judged_content(
    factory, error_code, progress_step, reset_from, fresh
):
    seed_running_job(factory)
    for stage in REACHED[progress_step]:
        assert await dispatches(stage) == 1
    await checkpoint().write("evidence:e1", {"articles": [], "audit": []})
    await checkpoint().write("registry:vocabulary", {"specialties": []})
    fail(factory, error_code=error_code, progress_step=progress_step)

    meta, entries = await retry_and_claim(factory)
    for stage in REACHED[progress_step]:
        bought = await dispatches(stage)
        assert bought == (1 if stage in fresh else 0), (
            f"{stage}: {'replayed the content the failure was decided on' if not bought else 'paid again for a layer it keeps'}"
        )
    assert meta["reset_from"] == reset_from
    # Evidence is searched again from the evidence reset on. The registry is
    # read as it is now on EVERY retry (OM-6): this pin used to keep the
    # snapshot unless layer 1 reset, which replayed a catalogue a correction
    # had since fixed. Completed calls still replay by prompt hash (above).
    assert ("evidence:e1" in entries) is (reset_from not in ("understanding", "evidence"))
    assert "registry:vocabulary" not in entries


async def test_a_call_level_failure_resets_only_its_failed_records(factory):
    # A verification call timed out on its one dispatch - never re-sent, though
    # the provider would have answered (three-call contract, owner 2026-10-09):
    # rule (a) decides, whatever the progress step says, and authoring is kept.
    seed_running_job(factory)
    for stage in (A, W):
        assert await dispatches(stage) == 1
    assert await dispatches(V, TimeoutError("verify"), response()) == 1
    fail(factory, error_code="LLM_TIMEOUT", progress_step=V)

    meta, entries = await retry_and_claim(factory)
    assert [reset["key"].split(":")[1] for reset in meta["reset_calls"]] == [V]
    assert meta["reset_from"] == "verification"
    assert f"retry:{V}" not in entries, "no retry claim survives the reset"
    assert [await dispatches(stage) for stage in (A, W, V)] == [0, 0, 1]


# ── Failures that judge no content (re-review N1) ──────────────────────────


def _pending(stage: str, **extra) -> tuple[str, dict]:
    from app.features.plan_generation.application.call_ledger import prompt_sha
    from tests.unit.test_candidate_durable_recovery import SCHEMA

    sha = prompt_sha(stage_request(stage))
    record = {"state": "pending", "attempts": 1, "prompt_sha": sha, "stage": stage}
    return f"llm:{stage}:{sha}", {**record, "schema": SCHEMA, **extra}


@pytest.mark.parametrize("code,redispatched", [("STALE_ABANDONED",0),("PROCESS_RESTART",1)])
async def test_a_retry_preserves_unresolved_dispatch_and_buys_nothing(factory,code,redispatched):
    seed_running_job(factory)
    for stage in (A,W):
        assert await dispatches(stage) == 1
    key, record = _pending(V,redispatched=redispatched)
    await checkpoint().write(key,record)
    fail(factory,error_code=code,progress_step=V)
    with factory() as db:
        before = db.get(PlanGenerationJob,JOB).candidate_checkpoint_json
        assert await SqlJobRepo(db).requeue_for_manual_retry(
            job_id=JOB,doctor_id=7,clinic_id=11,max_manual_retries=2) == "not_retryable"
        db.expire_all()
        row = db.get(PlanGenerationJob,JOB)
        assert row.status == "failed" and row.candidate_checkpoint_json == before
        assert row.candidate_checkpoint_json["entries"][key]["state"] == "pending"
        assert db.query(PlanGenerationEvent).filter_by(job_id=JOB,event_type="manual_retry").count() == 0


@pytest.mark.parametrize(
    "error_code", ["EVIDENCE_LEDGER_WRITE_FAILED", "JOB_TIMEOUT", " stale_abandoned "]
)
async def test_a_failure_the_runtime_wrote_after_complete_layers_re_buys_nothing(
    factory, error_code
):
    # Probe 5: the plan was finished and verified; its audit row, a watchdog or
    # the reaper failed it. No content was judged, so the retry resumes as a
    # crash resume would and pays for no layer.
    seed_running_job(factory)
    for stage in (A, W, V):
        assert await dispatches(stage) == 1
    fail(factory, error_code=error_code, progress_step=V)

    meta, _entries = await retry_and_claim(factory)
    assert (meta["reset_from"], meta["reset_calls"]) == (None, [])
    assert [await dispatches(stage) for stage in (A, W, V)] == [0, 0, 0]
