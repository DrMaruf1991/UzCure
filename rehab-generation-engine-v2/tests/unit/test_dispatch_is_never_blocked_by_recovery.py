"""The dispatcher must claim work before it repairs anything.

Observed live on production 2026-09-02: three jobs -- including a trivial
English control case with `attempt_count = 0`, never claimed at all -- sat
`queued / worker_id NULL / liveness "stuck"` while the logs showed
"[OK] Plan job dispatcher started" and no sweep ever completed.

Two facts combined to stop the entire pipeline:

  * `_LAST_STUCK_SWEEP` was initialised to 0.0, so `monotonic() - 0.0 >= 60` is
    true on the FIRST iteration -- a freshly started dispatcher always ran the
    recovery sweep before it had ever polled the queue.
  * the sweep does table scans plus the approval repair, taking minutes, and the
    queue poll sits after it in the same iteration.

Containers were recycling roughly every 30 seconds, so the poll was never
reached in the life of any process. Nothing was ever claimed.

Recovery is a background repair. Dispatch is why the loop exists.
"""

from __future__ import annotations

import inspect

from tests.support import code_only

from app.features.plan_generation.jobs import worker


def _loop_src() -> str:
    # Comments here necessarily quote both call names; strip them or the order
    # check reads the explanation instead of the code.
    return code_only(inspect.getsource(worker._dispatcher_loop))


def _sweep_src() -> str:
    return code_only(inspect.getsource(worker._sweep_loop))


def test_the_sweep_is_not_in_the_dispatch_loop_at_all():
    assert "_sweep_stuck_jobs" not in _loop_src(), (
        "a slow sweep inside the dispatch loop delays every claim"
    )
    assert "_sweep_stuck_jobs" in _sweep_src()


def test_a_fresh_sweep_loop_waits_one_interval_before_its_first_sweep():
    src = _sweep_src()
    assert src.index("asyncio.sleep(_STUCK_SWEEP_INTERVAL_SECONDS)") < src.index(
        "_sweep_stuck_jobs"
    )


def test_the_sweep_is_bounded_so_it_cannot_run_forever():
    src = _sweep_src()
    assert "asyncio.wait_for" in src
    assert "_STUCK_SWEEP_TIMEOUT_SECONDS" in src
    assert worker._STUCK_SWEEP_TIMEOUT_SECONDS <= 60.0


def test_a_timed_out_sweep_is_reported_and_the_loop_continues():
    src = _sweep_src()
    assert "TimeoutError" in src
    i = src.index("TimeoutError")
    assert "raise" not in src[i : i + 300], "a timed-out sweep must not end the loop"


def test_the_poll_itself_has_no_extra_filters():
    """Anything queued and unowned must be claimable, whatever its progress_step.

    A job the reaper marked `requeued_after_interruption` is excluded from
    future reaps (job_repo.py:791); if the poll also excluded it, nothing could
    ever pick it up again.
    """
    src = code_only(inspect.getsource(worker._queued_jobs))
    assert 'status == "queued"' in src
    assert "worker_id.is_(None)" in src
    assert "progress_step" not in src, (
        "filtering the poll on progress_step would strand requeued jobs forever"
    )
