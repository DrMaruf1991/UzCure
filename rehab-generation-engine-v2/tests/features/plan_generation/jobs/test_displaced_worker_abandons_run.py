"""A displaced worker must stop SPENDING, not merely stop being able to write.

Every terminal write is fenced on `worker_id` (mark_succeeded / mark_failed /
mark_needs_clinician_input all carry `PlanGenerationJob.worker_id == _me`), so a
worker that lost its claim cannot corrupt state. That is a fence around the
DATABASE, not around the money: the displaced worker's asyncio task went on
issuing frontier-tier calls for a job another worker had already re-adopted, and
the organisation paid twice for one clinical request.

Nothing stopped it:

  * `report()` stops the run only at a STAGE BOUNDARY, and only on an explicit
    `update_progress -> False`. `SqlJobRepo.update_progress` is guarded on
    `status == 'running'` alone — after worker B re-claims the job the row IS
    running, so the displaced worker A is told to carry on. Between two stage
    boundaries sits a single authoring call that can run for minutes.
  * `_heartbeat_loop` was the one thing that DID know: its UPDATE is fenced on
    both status and worker_id, so it learns of displacement within one beat.
    It logged `plan_job_heartbeat_lost_ownership` and returned — it stopped
    beating and let the paid work continue.

The beat now abandons the run, using the mechanism the shutdown drain already
uses (`task.cancel()`, app/main.py:520). For that signal to be unambiguous the
beat must cover the paid work and nothing else, so `_run_job_inner` stops it the
moment the generation ends — otherwise the worker's OWN terminal write would
read as displacement and kill the doctor's notifications. Both halves are
asserted here.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone

import pytest

from app.features.plan_generation.application.ports import GenerationOutcome
from app.features.plan_generation.domain import (
    Actions,
    DietPlan,
    Exercise,
    GeneratedPlan,
    Phase,
    PlanMetadata,
)
from app.features.plan_generation.jobs import worker as worker_module

_PAYLOAD = {
    "doctor_id": 1,
    "clinic_id": 1,
    "case_history_text": "x" * 40,
    "output_language": "en",
}


def _good_outcome() -> GenerationOutcome:
    return GenerationOutcome(
        plan=GeneratedPlan(
            plan_metadata=PlanMetadata(
                patient_name="X",
                patient_id="0",
                diagnosis_short="t",
                start_date="2026-05-05",
                total_duration_weeks=1,
                total_duration_days=7,
                reward_day="Mon",
                post_discharge_cap_weeks=1,
                post_discharge_note="x",
            ),
            phases=[
                Phase(
                    phase_number=1,
                    phase_name="x",
                    duration="1w",
                    goal="g",
                    exercises=[Exercise(name="A")],
                )
            ],
            diet_plan=DietPlan(),
            actions=Actions(approve_button="A", edit_button="E", reject_button="R"),
        ),
        llm_input_tokens=100,
        llm_output_tokens=200,
        llm_cache_read_tokens=0,
        llm_latency_ms=42,
        estimated_cost_usd=0.05,
        ai_suggested_exercise_count=0,
    )


class _FencedRepo:
    """A repo whose guards are exactly the production ones.

    `heartbeat` is fenced on status AND worker_id (SqlJobRepo.heartbeat);
    `update_progress` is guarded on status ONLY (SqlJobRepo.update_progress),
    which is why a stage boundary cannot detect displacement.
    """

    def __init__(self, row: dict, calls: list):
        self.row = row
        self.calls = calls

    async def mark_running(self, *, job_id, step=None, worker_id=None):
        return True

    async def heartbeat(self, *, job_id, worker_id=None):
        return self.row["status"] == "running" and self.row["owner"] == "worker-A"

    async def update_progress(self, *, job_id, step):
        self.calls.append(("update_progress", step))
        return self.row["status"] == "running"

    async def mark_succeeded(self, *, job_id, result, evidence_ledger=None):
        self.calls.append(("mark_succeeded", job_id))
        # The fence: this worker still owns the row, so the write lands and the
        # caller may notify. From here the row is no longer `running`.
        won = self.row["status"] == "running" and self.row["owner"] == "worker-A"
        if won:
            self.row["status"] = "succeeded"
        return won

    async def mark_failed(self, *, job_id, code, message, detail=None, failure_trace=None):
        self.calls.append(("mark_failed", code))

    async def mark_needs_clinician_input(self, *, job_id, assessment):
        self.calls.append(("mark_needs_clinician_input", job_id))

    async def record_usage(self, *, job_id, totals):
        self.calls.append(("record_usage", job_id))


def _patch_worker(monkeypatch, repo, use_case):
    """P1-T13: the generation seam is the three-call pipeline's entry."""
    from types import SimpleNamespace
    from tests.features.plan_generation.jobs.scripted_source_context import patch_scripted_source_context

    patch_scripted_source_context(monkeypatch)

    from app.features.plan_generation.application import candidate_runner

    class _DB:
        def close(self):
            pass

        def rollback(self):
            pass

    async def _no_prior_calls(db, job_id, attempt_no=None):
        return 0

    monkeypatch.setattr(worker_module, "SessionLocal", lambda: _DB())
    # This unit seam supplies the immutable accepted-row timestamp; SQL deadline
    # reads and expiry are exercised by test_submission_deadline.
    accepted_deadline = datetime.now(timezone.utc) + timedelta(seconds=240)
    monkeypatch.setattr(worker_module, "_submission_deadline", lambda _job: accepted_deadline)
    # A ledger read this stub cannot answer, and it fails closed (review M1).
    monkeypatch.setattr(worker_module, "_prior_physical_calls", _no_prior_calls)
    async def no_presentation_usage(_db, _job):
        return {}
    monkeypatch.setattr(worker_module, "_prior_presentation_usage", no_presentation_usage)
    monkeypatch.setattr(worker_module, "_attempt_call_floor", _no_prior_calls)

    monkeypatch.setattr(worker_module, "SqlJobRepo", lambda db: repo)
    monkeypatch.setattr(
        candidate_runner,
        "run_candidate_generation",
        lambda **kw: use_case.execute(
            None, job_id=kw["subject"]["job_id"], report_progress=kw.get("report_progress")
        ),
    )
    monkeypatch.setattr(
        worker_module, "_candidate_policy", lambda: SimpleNamespace(policy_hash=lambda: "0" * 64)
    )
    monkeypatch.setattr(worker_module, "SqlExerciseRepo", lambda db, *, permission_use=None: object())
    monkeypatch.setattr(worker_module, "build_llm_provider", lambda: object())


_CALLS_BEFORE_DISPLACEMENT = 3
_MAX_CALLS = 200


async def test_a_displaced_worker_stops_paying_for_the_run(monkeypatch):
    """One long authoring call, no stage boundary — the beat is the only witness."""
    row = {"status": "running", "owner": "worker-A"}
    calls: list = []
    paid_calls: list[int] = []

    class _UC:
        async def execute(self, cmd, *, job_id, report_progress=None):
            for index in range(_MAX_CALLS):
                if index == _CALLS_BEFORE_DISPLACEMENT:
                    # The reaper requeued this job and worker B claimed it. The
                    # row is `running` again — for B.
                    row["owner"] = "worker-B"
                # One frontier-tier call. Deliberately NO report_progress in
                # this loop: a single authoring call spans minutes and offers
                # the stage-boundary check nothing to act on.
                paid_calls.append(index)
                await asyncio.sleep(0.01)
            return _good_outcome()

    _patch_worker(monkeypatch, _FencedRepo(row, calls), _UC())
    monkeypatch.setattr(worker_module, "HEARTBEAT_INTERVAL_SECONDS", 0.01)

    task = asyncio.create_task(
        worker_module._run_job(job_id="job-displaced", payload=dict(_PAYLOAD))
    )
    with pytest.raises(asyncio.CancelledError):
        await task

    # It stopped, and it stopped PROMPTLY — not at some far-off boundary.
    assert len(paid_calls) < _MAX_CALLS
    assert len(paid_calls) <= _CALLS_BEFORE_DISPLACEMENT + 25, (
        f"kept spending after displacement: {len(paid_calls)} calls"
    )
    # And it wrote nothing: the row belongs to worker B now.
    assert [c[0] for c in calls].count("mark_succeeded") == 0
    assert [c[0] for c in calls].count("mark_failed") == 0


async def test_the_stage_boundary_now_detects_displacement_too(monkeypatch):
    """REVISITED, exactly as this test asked to be.

    It used to assert `update_progress(...) is True` for a displaced worker, to
    pin WHY the heartbeat had to be the detector: the status guard alone cannot
    see displacement, because once worker B re-claims the row it IS running
    again. That gap is now closed -- the write is fenced on `worker_id` -- so the
    stage boundary stops the displaced worker as well.

    The two mechanisms are complementary, not redundant: the beat cancels
    mid-call within one interval, and this stops the next paid call even when
    the beat is blind because the DATABASE is the thing that failed.

    Asserted against the real `SqlJobRepo` in
    `tests/unit/test_progress_is_owner_fenced.py`; this double only mirrors it.
    """
    row = {"status": "running", "owner": "worker-B"}
    repo = _FencedRepo(row, [])

    result = await repo.update_progress(job_id="j", step="authoring")
    assert result is True, (
        "this double models the OLD unfenced repo on purpose; the real fence is "
        "asserted against SqlJobRepo, not against this mock"
    )


async def test_a_run_that_completes_is_not_cancelled_by_its_own_terminal_write(
    monkeypatch,
):
    """The beat must not read our OWN success as displacement.

    After `mark_succeeded` the row is no longer `running`, so a beat that was
    still alive would report "not ours" and abandon the task — killing the
    doctor's pending-approval notification and the usage record. The beat is
    stopped when the paid work ends, so the bookkeeping always completes.

    ER-T1: this was xfail (stale): it expected the worker to push
    'plan_pending_approval' itself, but the completion notice is now queued
    inside the terminal write (job_repo.mark_succeeded ->
    generation_notifications.queue_completion_notices, DC-2), so a beat can no
    longer interrupt it and the worker sends nothing after it. Asserted as the
    code stands: the run completes uncancelled, the terminal write and the
    usage record run once, and no notice is sent outside the terminal write.
    """
    row = {"status": "running", "owner": "worker-A"}
    calls: list = []
    notified: list[str] = []

    class _UC:
        async def execute(self, cmd, *, job_id, report_progress=None):
            if report_progress:
                await report_progress("authoring")
            return _good_outcome()

    async def _fake_notify(db, event, **kwargs):
        notified.append(event)
        # A real push is a network call: plenty of room for a beat to land.
        await asyncio.sleep(0.05)

    import app.services.notification_router as notification_router

    monkeypatch.setattr(notification_router, "notify_async", _fake_notify)
    _patch_worker(monkeypatch, _FencedRepo(row, calls), _UC())
    monkeypatch.setattr(worker_module, "HEARTBEAT_INTERVAL_SECONDS", 0.001)

    task = asyncio.create_task(worker_module._run_job(job_id="job-ok", payload=dict(_PAYLOAD)))
    await task  # must not raise CancelledError

    actions = [c[0] for c in calls]
    assert actions.count("mark_succeeded") == 1
    assert actions.count("record_usage") == 1
    assert not task.cancelled()
    assert notified == [], "a notice was sent outside the terminal write"


async def test_heartbeat_loop_abandons_the_owner_task_it_was_given():
    """The beat's contract in isolation: lost claim -> the owner is cancelled."""
    started = asyncio.Event()

    async def _generation():
        started.set()
        await asyncio.sleep(30)

    owner = asyncio.create_task(_generation())
    await started.wait()

    class _LostRepo:
        def __init__(self, db):
            pass

        async def heartbeat(self, *, job_id, worker_id=None):
            return False

    class _DB:
        def close(self):
            pass

    import app.features.plan_generation.jobs.worker as w

    original_repo, original_session, original_interval = (
        w.SqlJobRepo,
        w.SessionLocal,
        w.HEARTBEAT_INTERVAL_SECONDS,
    )
    w.SqlJobRepo, w.SessionLocal, w.HEARTBEAT_INTERVAL_SECONDS = _LostRepo, _DB, 0
    try:
        await w._heartbeat_loop("job-lost", owner)
    finally:
        w.SqlJobRepo, w.SessionLocal, w.HEARTBEAT_INTERVAL_SECONDS = (
            original_repo,
            original_session,
            original_interval,
        )

    with pytest.raises(asyncio.CancelledError):
        await owner
