"""Orphan recovery must never rewrite a job its true owner already finished.

`recover_orphaned_jobs` SELECTed its candidates and then wrote them with
`row.status = ...`, which SQLAlchemy emits as `UPDATE ... WHERE id = ?` -- no
status guard, no worker guard. Anything the true owner committed between the
sweep's SELECT and its COMMIT was clobbered.

PROVEN BY PROBE before the fix:
  * a committed `succeeded` row was rewritten to `queued` with `result_json`
    still populated, and re-scheduled -- a SECOND full paid generation for one
    clinical request;
  * on the attempt-exhausted branch, the same row became `failed` /
    PROCESS_RESTART with its result intact -- the doctor is told a finished plan
    failed.

It needs no exotic timing. `_heartbeat_loop` swallows DB errors and continues
without beating, so a lapsed heartbeat is not evidence that the worker died.

Each transition is now a conditional UPDATE that re-asserts the orphan status at
write time -- the shape `reap_if_stale` already used -- and the event and result
list are recorded only if it applied.
"""

from __future__ import annotations

import inspect

from app.features.plan_generation.jobs import recovery
from tests.support import code_only


def _loop_source() -> str:
    """CODE only. The comment recording this defect necessarily quotes the old
    expression, and a naive substring search matches the explanation."""
    src = code_only(recovery.recover_orphaned_jobs)
    return src[src.index("for row in candidates:") :]


def test_neither_transition_writes_by_primary_key_alone():
    body = _loop_source()
    assert "row.status = " not in body, (
        "an unguarded attribute write races the true owner's terminal commit"
    )


def test_both_transitions_re_assert_the_orphan_status_at_write_time():
    # The re-queue keeps its own guard; the exhausted branch no longer fails the
    # job but hands it to the wait for the AI service (NEVER-FAIL-TRANSIENT),
    # whose conditional write re-asserts the same statuses and observation.
    body = _loop_source()
    assert body.count("PlanGenerationJob.status.in_(_ORPHAN_STATUSES)") == 1, (
        "the re-queue must carry its own guard"
    )
    assert "from_statuses=_ORPHAN_STATUSES" in body
    for observed in ("worker_id == row.worker_id", "heartbeat_at == row.heartbeat_at",
                     "attempt_count == row.attempt_count"):
        assert body.count(observed) == 2, observed


def test_the_guard_excludes_every_terminal_state():
    """A job that finished is not an orphan, whatever its heartbeat says."""
    assert set(recovery._ORPHAN_STATUSES) == {"queued", "running"}
    for terminal in ("succeeded", "failed", "needs_clinician_input", "cancelled"):
        assert terminal not in recovery._ORPHAN_STATUSES


def test_a_skipped_row_is_not_reported_as_recovered():
    """Recording an event for a write that did not happen falsifies the ledger,
    and v1.1 §2 makes that ledger the business truth."""
    body = _loop_source()
    assert "if applied:" in body
    assert body.count("result.left_alive.append(row.id)") >= 2, (
        "a row that finished under the sweep must be reported as left alone"
    )


def test_the_event_is_only_written_when_the_update_applied():
    from app.features.plan_generation.jobs import ai_service_wait

    body = _loop_source()
    requeue = body[body.index("applied = (") :]
    assert requeue.index("if applied:") < requeue.index("_recovery_event")
    # The exhausted branch's wait writes its event only for a row its guarded
    # read found (ai_service_wait.move_to_waiting).
    wait = code_only(ai_service_wait.move_to_waiting)
    assert wait.index("if row is None:") < wait.index("PlanGenerationEvent(")
    assert "if moved:" in body
