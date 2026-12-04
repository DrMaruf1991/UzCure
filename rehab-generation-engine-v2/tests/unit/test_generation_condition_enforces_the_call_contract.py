"""C2 and C10: the per-job condition states the call contract from durable rows.

EXACTLY THREE PAID CALLS (owner, 2026-10-09): ASSESS, AUTHOR and VERIFY, each
once in the job's whole life, whatever its outcome. A repair, a recheck, a
second verification batch and a retry are no longer bounded allowances: every
one of them is a named violation of the contract (three_call_contract:*,
call_cap_exceeded:N>3). Rows of those retired stages are still READ (a job
recorded before the contract), and owned by the logical call they served.
"""

from __future__ import annotations

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.features.plan_generation.application.generation_condition import generation_condition
from tests.fixture_schema import create_tables

JOB = "c10-job-0000000000000000000000000001"
A = "assess_patient_context"
W = "author_grounded_rehabilitation_plan"
V = "verify_complete_artifact"
R = "repair_rejected_artifact_paths"
Q = "recheck_repaired_artifact_paths"


@pytest.fixture
def db():
    import app.models  # noqa: F401
    from app.models.llm_usage_log import LLMUsageLog
    from app.models.plan_generation_call import PlanGenerationCall
    from app.models.plan_generation_event import PlanGenerationEvent
    from app.models.plan_generation_job import PlanGenerationJob

    engine = create_engine(
        "sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    create_tables(
        engine,
        [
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


def test_the_three_calls_once_each_are_clean(db):
    _calls(db, (A, True), (W, True), (V, True))
    condition = generation_condition(db, JOB)
    assert condition["violations"] == []
    assert condition["llm"]["physical_calls"] == 3
    assert condition["llm"]["by_logical_call"] == {
        "understanding": 1, "authoring": 1, "verification": 1,
    }


def test_a_repair_and_its_recheck_are_calls_outside_the_contract(db):
    """Was: a bounded repair and its recheck stay inside the three logical calls.
    No repair or recheck is ever bought now; a recorded one is named, with the
    whole-job cap it breaks, and still read as logical call 3's."""
    _calls(db, (A, True), (W, True), (V, True), (R, True), (Q, True))
    condition = generation_condition(db, JOB)
    violations = condition["violations"]
    assert f"three_call_contract:stage_outside_contract:{R}=1" in violations
    assert f"three_call_contract:stage_outside_contract:{Q}=1" in violations
    assert "three_call_contract:physical_calls=5>3" in violations
    assert "call_cap_exceeded:5>3" in violations
    assert condition["llm"]["physical_calls"] == 5
    assert condition["llm"]["by_logical_call"] == {
        "understanding": 1, "authoring": 1, "verification": 3,
    }


def test_an_incumbent_stage_is_a_hidden_semantic_layer(db):
    _calls(db, ("complexity_profile", True), (A, True), (W, True), (V, True))
    violations = _violations(db)
    assert "hidden_semantic_layer:complexity_profile" in violations
    assert "three_call_contract:stage_outside_contract:complexity_profile=1" in violations
    assert "call_cap_exceeded:4>3" in violations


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


def test_a_second_verification_batch_is_a_repeated_call(db):
    """Was: a second batch is still subject to the whole-job cap of five. VERIFY
    is one request now; a second is a repeat and the job is over its cap."""
    _calls(db, (A, True), (W, True), (V, True), (V, True))
    violations = _violations(db)
    assert f"three_call_contract:repeated:{V}=2" in violations
    assert "call_cap_exceeded:4>3" in violations


def test_two_batches_with_a_repair_and_recheck_exceed_the_cap(db):
    _calls(db, (A, True), (W, True), (V, True), (V, True), (R, True), (Q, True))
    violations = _violations(db)
    assert "call_cap_exceeded:6>3" in violations
    assert f"three_call_contract:repeated:{V}=2" in violations


def test_a_third_verification_batch_is_flagged(db):
    _calls(db, (A, True), (W, True), (V, True), (V, True), (V, True))
    violations = _violations(db)
    assert f"three_call_contract:repeated:{V}=3" in violations
    assert "logical_call_exceeded:verification=3>1" in violations


def test_seven_physical_calls_exceed_the_hard_cap(db):
    _calls(db, (A, False), (A, True), (W, False), (W, True), (V, False), (V, True), (R, True))
    violations = _violations(db)
    assert "call_cap_exceeded:7>3" in violations
    assert "three_call_contract:physical_calls=7>3" in violations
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
    # Episode 1: the three calls, the last one failed: every slot is spent.
    for stage, success, sha in (
        (A, True, "a"),
        (W, True, "w"),
        (V, False, "v"),
    ):
        _linked_call(db, stage, success, prompt_sha=sha)
    # The three-call budget is durable across retries (0efadeed): a retry that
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
    assert condition["llm"]["physical_calls"] == 3
    assert not any(v.startswith(("call_cap_exceeded", "three_call_contract")) for v in condition["violations"])

async def test_a_failed_paid_layer_gets_no_manual_retry_that_would_repeat_it(db):
    """Was: the fresh dispatch a manual retry gives the failed layer is not a
    technical retry. A failed call is its stage's one call: no retry of any kind
    re-sends it. Assess completed and the author's one call failed, so a retry
    needs author and verify (2) where one slot is left: it is refused before
    anything is spent, and the record states the two calls, nothing repeated."""
    from app.features.plan_generation.infrastructure.job_repo import SqlJobRepo
    from app.models.plan_generation_job import PlanGenerationJob

    _linked_call(db, A, True, prompt_sha="a")
    _linked_call(db, W, False, prompt_sha="w")
    db.query(PlanGenerationJob).filter_by(id=JOB).update(
        {"status": "failed", "error_code": "PROVIDER_TIMEOUT"}
    )
    db.commit()
    outcome = await SqlJobRepo(db).requeue_for_manual_retry(
        job_id=JOB, doctor_id=1, clinic_id=1, max_manual_retries=2
    )
    assert outcome == "exhausted"
    violations = _violations(db)
    assert not any(v.startswith(("technical_retry", "three_call_contract", "call_cap_exceeded"))
                   for v in violations)
    assert "failed_paid_calls:1:$0.0000" in violations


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
    from app.models.plan_generation_event import PlanGenerationEvent

    _linked_call(db, A, True, prompt_sha="a")
    # The boundary a doctor's retry records (the requeue itself now refuses a
    # retry this job could not finish, so the event is written as it would be).
    db.add(PlanGenerationEvent(job_id=JOB, event_type="manual_retry", from_state="failed",
                               to_state="queued", meta={"call_floor": 1}))
    db.commit()
    for index in range(7):
        _linked_call(db, V, True, prompt_sha=f"v{index}")
    violations = _violations(db)
    assert "call_cap_exceeded:8>3" in violations
    assert "logical_call_exceeded:verification=7>1" in violations
    assert f"three_call_contract:repeated:{V}=7" in violations


T = "translate_plan_presentations"
P = "verify_plan_presentations"


def test_a_presentation_request_inside_a_generation_is_outside_the_contract(db):
    """Was: dedicated presentations do not violate the clinical cap. A generation
    now derives its four presentations from its three calls; a presentation
    request belongs only to a doctor's edit (refresh_id, its own quota). One
    recorded inside a generation is named, and still read as presentation spend,
    never as clinical calls."""
    _calls(db, (A, True), (W, True), (V, True), (T, True), (P, True))
    condition = generation_condition(db, JOB)
    violations = condition["violations"]
    assert f"three_call_contract:stage_outside_contract:{T}=1" in violations
    assert f"three_call_contract:stage_outside_contract:{P}=1" in violations
    assert not any(v.startswith("call_cap_exceeded") for v in violations)
    assert condition["llm"]["by_purpose"] == {"clinical": 3, "presentation": 2, "presentation_refresh": 0}
    assert condition["llm"]["physical_calls"] == 5
    assert not any(w.startswith("physical_calls_beyond_three") for w in condition["waste"])


def test_presentation_allowance_cannot_buy_a_fourth_clinical_call(db):
    _calls(db, (A, True), (W, True), (V, True), (V, True), (T, True), (P, True))
    violations = _violations(db)
    assert "call_cap_exceeded:4>3" in violations
    assert f"three_call_contract:repeated:{V}=2" in violations


def test_failed_presentation_also_consumes_its_stage_reservation(db):
    from app.features.plan_generation.application.dispatch_budget import PRESENTATION_STAGE_CAPS
    cap = PRESENTATION_STAGE_CAPS[T]
    # A failed translation still holds its reservation: cap failures + one success exceed the cap.
    _calls(db, (A, True), (W, True), (V, True), *([(T, False)] * cap), (T, True), (P, True))
    assert f"presentation_stage_cap_exceeded:translate_plan_presentations={cap + 1}>{cap}" in _violations(db)



def _refresh_call(db, refresh_id, stage, *, outcome="completed", cost=0.25):
    from app.models.plan_generation_call import PlanGenerationCall
    db.add(PlanGenerationCall(job_id=JOB, refresh_id=refresh_id, stage=stage,
        prompt_sha="refresh-fixture", outcome=outcome, estimated_cost_usd=cost, latency_ms=1000))
    db.commit()


def test_refresh_calls_have_separate_quota_and_remain_in_parent_spend(db):
    _calls(db, (A,True),(W,True),(V,True))
    # Distinct ledger identities beyond the usage-only historical fixture IDs.
    from app.models.plan_generation_call import PlanGenerationCall
    db.add(PlanGenerationCall(id=100,job_id=JOB,stage="placeholder",outcome="budget_refused"))
    db.commit()
    for refresh_id in ("refresh-1","refresh-2"):
        _refresh_call(db,refresh_id,T)
        _refresh_call(db,refresh_id,P)
    condition=generation_condition(db,JOB)
    assert condition["violations"] == []
    assert condition["llm"]["physical_calls"] == 7
    assert condition["llm"]["cost_usd"] == 1.0
    assert condition["timing"]["generation_llm_seconds"] == 0.0
    assert condition["timing"]["refresh_llm_seconds"] == 4.0
    assert condition["llm"]["by_purpose"] == {"clinical":3,"presentation":0,"presentation_refresh":4}
    assert condition["llm"]["by_logical_call"]["verification"] == 1


def test_refresh_stage_beyond_its_cap_is_flagged_even_after_failure(db):
    from app.features.plan_generation.application.dispatch_budget import MAX_PRESENTATION_CALLS, PRESENTATION_STAGE_CAPS
    translate_cap, verify_cap = PRESENTATION_STAGE_CAPS[T], PRESENTATION_STAGE_CAPS[P]
    for _ in range(translate_cap):
        _refresh_call(db,"refresh-1",T,outcome="timeout")
    _refresh_call(db,"refresh-1",T)
    for _ in range(verify_cap + 1):
        _refresh_call(db,"refresh-1",P)
    total = translate_cap + 1 + verify_cap + 1
    violations=_violations(db)
    assert f"refresh_stage_cap_exceeded:refresh-1:translate_plan_presentations={translate_cap + 1}>{translate_cap}" in violations
    assert f"refresh_stage_cap_exceeded:refresh-1:verify_plan_presentations={verify_cap + 1}>{verify_cap}" in violations
    assert f"refresh_call_cap_exceeded:refresh-1={total}>{MAX_PRESENTATION_CALLS}" in violations


def test_wait_floor_cannot_hide_whole_job_clinical_cap_excess(db):
    from app.models.plan_generation_event import PlanGenerationEvent
    _calls(db,(A,True),(W,True),(V,True))
    db.add(PlanGenerationEvent(job_id=JOB,event_type="waiting_for_ai_service",from_state="running",to_state="waiting",meta={"call_floor":3}))
    db.commit()
    _calls(db,(A,True),(W,True),(V,True))
    violations = _violations(db)
    assert "call_cap_exceeded:6>3" in violations
    assert f"three_call_contract:repeated:{A}=2" in violations
