"""A job waits only for something that can resume it before its submission deadline.

Measured on preview (2026-10-07), three jobs ended failed GENERATION_DEADLINE_EXPIRED
through waits that could never end in a dispatch:

- 4afc5a81: claimed with 87 s left; the assessment was refused by the deadline in
  0.2 s, then the job waited 15 s, 30 s and 60 s, each re-claim refused again, and
  expired.
- 9671242 / e4c8113: the author timed out 46 s before the deadline; the wait's
  re-claim was refused by the deadline and the job expired.

The wait rules predate the immutable submission deadline (v1188): they assumed a
new attempt brings a new clock (settings.PLAN_V2_GENERATION_DEADLINE_SECONDS text,
technical_failure "a retry continues ... under a new deadline"). Under one clock per
submission, the time a stage may use never grows while the job waits, so:

1. a deadline stop is a bound of this job and is delivered as a doctor draft
   (NEVER-FAIL), never parked;
2. an uncertain dispatch whose in-flight window ends too late for its stage to be
   bought again is abandoned now (its possible cost recorded), not waited out to
   expiry (D2: the window of a full-budget author/verify call always ends 14-56 s
   after the deadline);
3. no wait is scheduled past the last moment a resumed attempt can still act;
4. a receipt that lands during a wait makes the job due at once.
"""
from __future__ import annotations

import asyncio
import time
from datetime import datetime, timedelta, timezone

import pytest

from app.features.plan_generation.application import dispatch_budget, doctor_draft
from app.features.plan_generation.application.candidate_pipeline import CandidatePipeline
from app.features.plan_generation.jobs import ai_service_wait
from app.features.plan_generation.policy import failure_policy as fp
from app.features.plan_generation.policy.bundle import bundle_from_payload
from app.models.plan_generation_call import PlanGenerationCall
from app.models.plan_generation_event import PlanGenerationEvent
from app.models.plan_generation_job import PlanGenerationJob
from tests.bench.candidate import BENCH_POLICY_PAYLOAD
from tests.bench.candidate_hooks import HOOKS
from tests.bench.fixtures import BenchEvidence, BenchExerciseRepo, bench_pool
from tests.bench.schema_double import SchemaDrivenProvider
from tests.never_fail_support import assert_delivered_as_draft

AUTHOR = "author_grounded_rehabilitation_plan"
CASE = (
    "68-year-old woman, five days after RIGHT total knee arthroplasty. "
    "Range of motion 0-70 degrees, pain 4/10, walking with a frame. "
    "Paracetamol and enoxaparin. Allergy: penicillin, documented rash."
)


# ---- 1. the deadline stop is a job bound, delivered as a draft ----------------


def test_no_stage_regains_time_while_the_job_waits():
    """The premise: the time a stage may use only shrinks as the clock runs."""
    stages = [*dispatch_budget.STAGE_RESERVE_SECONDS, dispatch_budget.REPAIR_STAGE,
              "verify_complete_artifact", "recheck_repaired_artifact_paths"]
    for stage in stages:
        seen = [dispatch_budget.stage_seconds_available(stage, r / 2) for r in range(0, 481)]
        assert seen == sorted(seen), stage


def test_a_deadline_stop_is_not_a_wait():
    assert not ai_service_wait.is_transient("GENERATION_DEADLINE_REACHED")
    assert fp.resolution_for(fp.FailureKind.LLM_TIMEOUT, "GENERATION_DEADLINE_REACHED") == fp.DOCTOR_DRAFT
    # A provider timeout that is not the deadline still waits for the service.
    assert fp.resolution_for(fp.FailureKind.LLM_TIMEOUT, "LLM_TIMEOUT") == fp.AWAIT_SERVICE


def test_a_claim_with_87_s_left_delivers_a_job_limit_draft_at_once():
    pipeline = CandidatePipeline(
        llm=SchemaDrivenProvider(hooks=dict(HOOKS), word="alfa"),
        evidence_retriever=BenchEvidence(),
        exercise_repo=BenchExerciseRepo(pool=bench_pool(24)),
        policy=bundle_from_payload(BENCH_POLICY_PAYLOAD),
        provider_name="bench",
        generation_deadline_monotonic=time.monotonic() + 87.0,
    )
    outcome = asyncio.run(pipeline.run(case_text=CASE, target_language="en", source_ids=["src-1"]))
    assert outcome.artifact is not None, ("no draft: the stop was left to wait", outcome.technical_failure)
    assert outcome.artifact["draft"]["technical_code"] == "GENERATION_DEADLINE_REACHED"
    assert_delivered_as_draft(outcome, cause=doctor_draft.JOB_LIMIT)


# ---- 2-4. the wait itself -------------------------------------------------------


def _seed(factory, *, deadline_in: float, checkpoint=None, calls=(), status="running"):
    now = datetime.now(timezone.utc)
    with factory() as db:
        db.add(PlanGenerationJob(
            id="wait-job", doctor_id=7, clinic_id=11, request_payload={}, request_hash="wait-hash",
            status=status, worker_id="owner" if status == "running" else None, attempt_count=1,
            created_at=now - timedelta(seconds=240 - deadline_in),
            generation_deadline_at=now + timedelta(seconds=deadline_in),
            candidate_checkpoint_json=checkpoint,
        ))
        for call in calls:
            db.add(PlanGenerationCall(job_id="wait-job", attempt_no=1, **call))
        db.commit()
    return now


def _pending_author(started_ago: float, deadline_s: int):
    checkpoint = {"entries": {f"llm:{AUTHOR}:p": {
        "state": "pending", "attempts": 1, "stage": AUTHOR, "prompt_sha": "p", "dispatch_floor": 0}}}
    call = {"stage": AUTHOR, "prompt_sha": "p", "outcome": "pending", "deadline_s": deadline_s,
            "started_at": datetime.now(timezone.utc) - timedelta(seconds=started_ago)}
    return checkpoint, call


def _wait(factory, code="CANDIDATE_TECHNICAL_FAILURE:DISPATCH_UNRESOLVED"):
    with factory() as db:
        assert ai_service_wait.move_to_waiting(db, job_id="wait-job", code=code)
        row = db.get(PlanGenerationJob, "wait-job")
        events = db.query(PlanGenerationEvent).filter_by(job_id="wait-job").order_by(PlanGenerationEvent.id).all()
        deadline = row.generation_deadline_at
        deadline = deadline if deadline.tzinfo else deadline.replace(tzinfo=timezone.utc)
        # Read inside the session: the entries are rows (v1155), not the header.
        entries = dict((row.candidate_checkpoint_json or {}).get("entries") or {})
        return row, events, deadline, entries


def test_an_author_dispatch_lost_in_flight_is_abandoned_and_bought_again_inside_the_deadline(factory):
    # The gate's dur_8 shape: submitted 12 s ago, the author reserved 7 s ago with
    # the whole budget production gives it (240 - 5 - 5 - 40 = 190 s), then the
    # process died. Its window ends at submission + 256 s, after the deadline.
    checkpoint, call = _pending_author(started_ago=7, deadline_s=190)
    _seed(factory, deadline_in=228, checkpoint=checkpoint, calls=[call])
    row, events, deadline, entries = _wait(factory)
    wait = [e for e in events if e.event_type == ai_service_wait.WAIT_EVENT][-1]
    retry_at = datetime.fromisoformat(wait.meta["retry_at"])
    assert wait.meta["abandoned_dispatches"] == 1, wait.meta
    assert [e.event_type for e in events].count("dispatch_abandoned") == 1
    assert retry_at < deadline - timedelta(seconds=150), (retry_at, deadline)
    assert f"llm:{AUTHOR}:p" not in entries


def test_a_dispatch_whose_window_ends_in_time_is_still_waited_out(factory):
    # A shorter recorded deadline (a lowered leaf ceiling on a retry): the window
    # ends with time left to buy the author again, so its receipt is awaited.
    checkpoint, call = _pending_author(started_ago=1, deadline_s=20)
    _seed(factory, deadline_in=228, checkpoint=checkpoint, calls=[call])
    row, events, deadline, entries = _wait(factory)
    wait = [e for e in events if e.event_type == ai_service_wait.WAIT_EVENT][-1]
    assert wait.meta["abandoned_dispatches"] == 0
    assert "dispatch_abandoned" not in [e.event_type for e in events]
    retry_at = datetime.fromisoformat(wait.meta["retry_at"])
    assert timedelta(seconds=75) < retry_at - datetime.now(timezone.utc) < timedelta(seconds=82)
    assert f"llm:{AUTHOR}:p" in entries


def test_no_wait_is_scheduled_past_the_last_moment_a_resume_can_act(factory):
    # The author timed out with 12 s left (preview 9671242's shape, later): the
    # 15 s backoff would end after the deadline, so the job would only expire.
    _seed(factory, deadline_in=12)
    row, events, deadline, _ = _wait(factory, code="CANDIDATE_TECHNICAL_FAILURE:LLM_TIMEOUT")
    assert (row.status, row.progress_step) == ("queued", ai_service_wait.WAIT_STEP)
    retry_at = datetime.fromisoformat([e for e in events if e.event_type == ai_service_wait.WAIT_EVENT][-1]
                                      .meta["retry_at"])
    assert retry_at <= datetime.now(timezone.utc) + timedelta(seconds=1), (retry_at, deadline)


def test_a_receipt_that_lands_during_the_wait_makes_the_job_due(factory):
    checkpoint, call = _pending_author(started_ago=1, deadline_s=20)
    _seed(factory, deadline_in=228, checkpoint=checkpoint, calls=[call])
    _wait(factory)
    with factory() as db:
        assert ai_service_wait.not_yet_due(db, ["wait-job"]) == {"wait-job"}
        # The request's own holder finalises its receipt after the reclaim
        # (call_recorder._finalise, reservation token): the answer exists now.
        row = db.query(PlanGenerationCall).filter_by(job_id="wait-job").one()
        row.outcome, row.ended_at = "completed", datetime.now(timezone.utc) + timedelta(seconds=1)
        db.commit()
        assert ai_service_wait.not_yet_due(db, ["wait-job"]) == set()
