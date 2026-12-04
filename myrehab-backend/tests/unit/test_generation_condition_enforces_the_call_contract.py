"""C2 and C10: the per-job condition states the call contract from durable rows."""

from __future__ import annotations

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.features.plan_generation.application.generation_condition import generation_condition

JOB = "c10-job-0000000000000000000000000001"
A = "assess_patient_context"
W = "author_grounded_rehabilitation_plan"
V = "verify_complete_artifact"
R = "repair_rejected_artifact_paths"
Q = "recheck_repaired_artifact_paths"


@pytest.fixture
def db():
    import app.models  # noqa: F401
    from app.db.database import Base
    from app.models.llm_usage_log import LLMUsageLog
    from app.models.plan_generation_call import PlanGenerationCall
    from app.models.plan_generation_event import PlanGenerationEvent
    from app.models.plan_generation_job import PlanGenerationJob

    engine = create_engine(
        "sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(
        engine,
        tables=[
            PlanGenerationJob.__table__,
            LLMUsageLog.__table__,
            PlanGenerationCall.__table__,
            PlanGenerationEvent.__table__,
        ],
    )
    with sessionmaker(bind=engine)() as session:
        session.add(
            PlanGenerationJob(
                id=JOB,
                doctor_id=1,
                clinic_id=1,
                request_hash="h",
                request_payload={},
                status="failed",
            )
        )
        session.commit()
        yield session
    engine.dispose()


def _calls(db, *rows, attempt_no=1):
    from app.models.llm_usage_log import LLMUsageLog

    start = db.query(LLMUsageLog).count()
    for offset, (stage, success) in enumerate(rows, start=start + 1):
        db.add(
            LLMUsageLog(
                provider="openai",
                model="gpt-5.6-terra",
                job_id=JOB,
                attempt_no=attempt_no,
                stage=stage,
                success=success,
                physical_call_id=offset,
                outcome="completed" if success else "timeout",
                estimated_cost_usd=0,
            )
        )
    db.commit()


def _violations(db):
    return generation_condition(db, JOB)["violations"]


def _linked_call(db, stage, success, *, prompt_sha, latency_ms=0):
    """A call linked to a `plan_generation_calls` row carrying `prompt_sha`,
    for the request-identity retry rule (Important, RC-11 fix round 2).

    Deliberately sets no explicit `created_at`: production writes every
    `llm_usage_logs` row at job end with no `occurred_at`
    (`worker.py::_record_generation_usage`), so every row in one job's
    ledger ties to the same instant -- exactly what this helper reproduces,
    and exactly the write shape that made the timing heuristic this rule
    replaces silently stop counting a retry at all (re-review S1-S4).
    """
    from app.models.llm_usage_log import LLMUsageLog
    from app.models.plan_generation_call import PlanGenerationCall

    call = PlanGenerationCall(job_id=JOB, stage=stage, prompt_sha=prompt_sha,
                              outcome="completed" if success else "timeout")
    db.add(call)
    db.flush()
    db.add(
        LLMUsageLog(
            provider="openai",
            model="gpt-5.6-terra",
            job_id=JOB,
            attempt_no=1,
            stage=stage,
            success=success,
            physical_call_id=call.id,
            outcome="completed" if success else "timeout",
            estimated_cost_usd=0,
            latency_ms=latency_ms,
        )
    )
    db.commit()


def test_bounded_repair_and_independent_recheck_stay_inside_three_logical_calls(db):
    _calls(db, (A, True), (W, True), (V, True), (R, True), (Q, True))
    condition = generation_condition(db, JOB)
    assert condition["violations"] == []
    assert condition["llm"]["physical_calls"] == 5
    assert condition["llm"]["by_logical_call"] == {
        "understanding": 1, "authoring": 1, "verification": 3,
    }


def test_an_incumbent_stage_is_a_hidden_semantic_layer(db):
    _calls(db, ("complexity_profile", True), (A, True), (W, True), (V, True))
    assert _violations(db) == ["hidden_semantic_layer:complexity_profile"]


def test_a_second_repair_is_unbounded(db):
    _calls(db, (A, True), (W, True), (V, True), (R, True), (R, True))
    assert "unbounded_repair:2>1" in _violations(db)


def test_one_same_stage_retry_is_named_as_a_technical_retry(db):
    _calls(db, (A, False), (A, True), (W, True), (V, True), (R, True))
    violations = _violations(db)
    assert "technical_retry:1" in violations
    assert not any(v.startswith(("retry_exceeded", "logical_call_exceeded")) for v in violations)


def test_a_second_retry_of_one_layer_exceeds_the_contract(db):
    _calls(db, (A, False), (A, False), (A, True), (W, True))
    assert "retry_exceeded:assess_patient_context=2>1" in _violations(db)


def test_a_second_assessment_that_succeeded_is_a_hidden_fourth_call(db):
    _calls(db, (A, True), (A, True), (W, True), (V, True))
    assert "logical_call_exceeded:understanding=2>1" in _violations(db)


def test_second_verification_batch_is_still_subject_to_whole_job_cap(db):
    _calls(db, (A, True), (W, True), (V, True), (V, True), (R, True), (Q, True))
    condition = generation_condition(db, JOB)
    assert condition["violations"] == []
    assert condition["llm"]["physical_calls"] == 6
    assert condition["llm"]["by_logical_call"] == {
        "understanding": 1, "authoring": 1, "verification": 4,
    }


def test_a_third_verification_batch_is_flagged(db):
    _calls(db, (A, True), (W, True), (V, True), (V, True), (V, True))
    assert "logical_call_exceeded:verification=3>2" in _violations(db)


def test_seven_physical_calls_exceed_the_hard_cap(db):
    _calls(db, (A, False), (A, True), (W, False), (W, True), (V, False), (V, True), (R, True))
    violations = _violations(db)
    assert "call_cap_exceeded:7>6" in violations
    assert "technical_retry:3" in violations


def test_a_resumed_job_is_not_a_retry(db):
    # attempt_no counts CLAIMS of the job; a checkpoint resume re-claims it.
    _calls(db, (A, True), attempt_no=1)
    _calls(db, (W, True), (V, True), attempt_no=2)
    assert _violations(db) == []


# ── RC-11 fix round 2: request identity (prompt_sha), not timing ───────────
#
# Re-review's repro (`scratchpad/sdd/repro_retry_audit.py`) writes rows
# through the REAL write paths and shows the timing heuristic from fix round
# 1 never counts a retry of ANY stage in the worker's own audit: every row a
# job writes lands at job-end write time, not completion time, so `created_at`
# ties across a job's whole ledger. `_linked_call` reproduces that tie (no
# explicit `created_at`) with each scenario's real `latency_ms`, which is
# exactly what made the old rule's `started_at = created_at - latency_ms`
# arithmetic put a call's computed start BEFORE the failure it should count
# as a retry of. These five mirror the re-review's S1-S5 table.


def test_s1_sequential_verify_timeout_then_a_normal_retry_is_a_technical_retry(db):
    _linked_call(db, V, False, prompt_sha="v0", latency_ms=60_000)  # timeout at 60s
    _linked_call(db, V, True, prompt_sha="v0", latency_ms=30_000)  # retry succeeds in 30s
    assert "technical_retry:1" in _violations(db)


def test_s2_sequential_verify_timeout_then_a_retry_using_its_extended_deadline_is_still_a_retry(
    db,
):
    _linked_call(db, V, False, prompt_sha="v0", latency_ms=60_000)  # timeout at 60s
    _linked_call(db, V, True, prompt_sha="v0", latency_ms=65_000)  # retry's 1.25x deadline
    assert "technical_retry:1" in _violations(db)


def test_s3_a_fast_failing_assessment_then_its_retry_is_a_technical_retry(db):
    _linked_call(db, A, False, prompt_sha="a", latency_ms=2_000)  # fails fast, 2s
    _linked_call(db, A, True, prompt_sha="a", latency_ms=20_000)  # normal retry, 20s
    assert "technical_retry:1" in _violations(db)


def test_s4_a_siblings_success_does_not_absorb_the_failed_batchs_own_later_retry(db):
    _linked_call(db, V, False, prompt_sha="v0", latency_ms=10_000)  # v0 fails
    _linked_call(db, V, True, prompt_sha="v1", latency_ms=40_000)  # sibling v1 succeeds
    _linked_call(db, V, True, prompt_sha="v0", latency_ms=35_000)  # v0's own retry succeeds
    assert "technical_retry:1" in _violations(db)


def test_s5_a_siblings_success_alone_is_never_a_retry(db):
    _linked_call(db, V, False, prompt_sha="v0", latency_ms=10_000)  # v0 fails
    _linked_call(db, V, True, prompt_sha="v1", latency_ms=40_000)  # sibling v1 succeeds
    violations = _violations(db)
    assert not any(v.startswith("technical_retry") for v in violations)
    assert not any(v.startswith("retry_exceeded") for v in violations)


def test_s1_through_the_real_log_llm_usage_write_path_with_nonzero_latency(db):
    """Pins the real write path (not just this file's ORM helper): S1's rows
    inserted through `log_llm_usage`, exactly as `worker.py` does, with a
    real nonzero latency on each."""
    from app.models.plan_generation_call import PlanGenerationCall
    from app.services.monitoring import log_llm_usage

    first = PlanGenerationCall(job_id=JOB, stage=V, prompt_sha="v0")
    db.add(first)
    db.flush()
    log_llm_usage(
        db=db,
        provider="openai",
        model="m",
        input_tokens=1,
        output_tokens=1,
        latency_ms=60_000,
        estimated_cost_usd=0.01,
        success=False,
        job_id=JOB,
        attempt_no=1,
        stage=V,
        outcome="timeout",
        physical_call_id=first.id,
    )
    retry = PlanGenerationCall(job_id=JOB, stage=V, prompt_sha="v0")
    db.add(retry)
    db.flush()
    log_llm_usage(
        db=db,
        provider="openai",
        model="m",
        input_tokens=1,
        output_tokens=1,
        latency_ms=30_000,
        estimated_cost_usd=0.01,
        success=True,
        job_id=JOB,
        attempt_no=1,
        stage=V,
        outcome="completed",
        physical_call_id=retry.id,
    )
    assert "technical_retry:1" in _violations(db)


# ── Episodes (C2 ruling 2026-09-12): a doctor's retry (C5) opens a new one ──


async def _manual_retry(db, error_code: str) -> None:
    """POST /jobs/{id}/retry's own write, so the boundary is the one it records."""
    from app.features.plan_generation.infrastructure.job_repo import SqlJobRepo
    from app.models.plan_generation_job import PlanGenerationJob

    db.query(PlanGenerationJob).filter_by(id=JOB).update(
        {"status": "failed", "error_code": error_code}
    )
    db.commit()
    queued = await SqlJobRepo(db).requeue_for_manual_retry(
        job_id=JOB, doctor_id=1, clinic_id=1, max_manual_retries=2
    )
    assert queued == "queued"


async def test_manual_retry_does_not_reset_the_whole_job_cap(db):
    # Episode 1: an authoring-layer failure that spent all six calls.
    for stage, success, sha in (
        (A, True, "a"),
        (W, True, "w"),
        (V, True, "v1"),
        (V, False, "v2"),
        (V, True, "v2"),
        (R, True, "r"),
    ):
        _linked_call(db, stage, success, prompt_sha=sha)
    # The six-call budget is durable across retries (0efadeed): a retry that
    # cannot complete within what is left is refused before it spends anything,
    # so the job can never run past its cap the way two episodes once did.
    from app.features.plan_generation.infrastructure.job_repo import SqlJobRepo
    from app.models.plan_generation_job import PlanGenerationJob

    db.query(PlanGenerationJob).filter_by(id=JOB).update(
        {"status": "failed", "error_code": "CANDIDATE_TECHNICAL_FAILURE:claim_unverified"}
    )
    db.commit()
    outcome = await SqlJobRepo(db).requeue_for_manual_retry(
        job_id=JOB, doctor_id=1, clinic_id=1, max_manual_retries=2
    )
    assert outcome == "exhausted"
    condition = generation_condition(db, JOB)
    assert condition["llm"]["physical_calls"] == 6
    assert not any(v.startswith("call_cap_exceeded") for v in condition["violations"])

async def test_the_fresh_dispatch_a_manual_retry_gives_the_failed_layer_is_not_a_technical_retry(
    db,
):
    _linked_call(db, A, True, prompt_sha="a")
    _linked_call(db, W, False, prompt_sha="w")
    _linked_call(db, W, False, prompt_sha="w")  # the layer's one technical retry
    await _manual_retry(db, "PROVIDER_TIMEOUT")
    _linked_call(db, W, True, prompt_sha="w")  # the reset layer's fresh dispatch
    _linked_call(db, V, True, prompt_sha="v")
    violations = _violations(db)
    assert "technical_retry:1" in violations
    assert not any(v.startswith("retry_exceeded") for v in violations)


async def test_a_retry_claimed_by_another_instance_is_not_multiple_workers(db):
    from app.models.plan_generation_event import PlanGenerationEvent

    def claimed_by(worker):
        db.add(
            PlanGenerationEvent(
                job_id=JOB,
                from_state="queued",
                to_state="running",
                event_type="claimed",
                meta={"worker_id": worker},
            )
        )
        db.commit()

    claimed_by("instance-a")
    await _manual_retry(db, "PROVIDER_TIMEOUT")
    claimed_by("instance-b")
    condition = generation_condition(db, JOB)
    assert not any(v.startswith("multiple_workers") for v in condition["violations"])
    assert condition["persistence"]["distinct_workers"] == ["instance-a", "instance-b"]
    claimed_by("instance-c")  # a second owner inside the retry's own episode
    assert "multiple_workers:instance-b,instance-c" in _violations(db)


async def test_an_episode_over_the_cap_on_its_own_still_says_so(db):
    _linked_call(db, A, True, prompt_sha="a")
    await _manual_retry(db, "PROVIDER_TIMEOUT")
    for index in range(7):
        _linked_call(db, V, True, prompt_sha=f"v{index}")
    violations = _violations(db)
    assert "call_cap_exceeded:8>6" in violations
    assert "logical_call_exceeded:verification=7>2" in violations
