"""A worker that dies is replaced while its job can still be delivered.

The submission deadline is immutable (v1188, 240 s). Orphan recovery found a
dead worker only after HEARTBEAT_STALE_SECONDS (180) plus up to one beat (30)
and one sweep (60): a process killed 60 s into a job left it `running` past its
deadline, and expiry failed it - in production; the process gates replace these
constants with 1/5/2 s (audit 2026-10-07, Fable/Codex/Opus).
"""
from app.features.plan_generation.application.dispatch_budget import GENERATION_DEADLINE_SECONDS
from app.features.plan_generation.jobs import identity, worker

# A requeued job is claimed at once (the queue poll, and draft-only admission
# past its last useful resume), so what remains of the deadline after this
# detection is the time to resume from the checkpoint or deliver the draft.
DETECTION_BUDGET_SECONDS = 60


def test_a_dead_worker_is_found_within_a_quarter_of_the_deadline():
    worst = (identity.HEARTBEAT_STALE_SECONDS + identity.HEARTBEAT_INTERVAL_SECONDS
             + worker._STUCK_SWEEP_INTERVAL_SECONDS)
    assert worst <= DETECTION_BUDGET_SECONDS <= GENERATION_DEADLINE_SECONDS / 4, worst


def test_a_slow_beat_is_still_not_a_dead_worker():
    assert identity.HEARTBEAT_STALE_SECONDS >= 4 * identity.HEARTBEAT_INTERVAL_SECONDS
