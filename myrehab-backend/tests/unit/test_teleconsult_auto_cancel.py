from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

from app.api.endpoints.teleconsult import _auto_cancel_elapsed_scheduled_sessions


class _FakeDb:
    def __init__(self) -> None:
        self.commit_calls = 0

    def commit(self) -> None:
        self.commit_calls += 1


def _mk_session(
    *,
    minutes_ago: int,
    duration_minutes: int,
    status: str = "scheduled",
    started_at_offset_minutes: int | None = None,
):
    scheduled_at = datetime.now(timezone.utc) - timedelta(minutes=minutes_ago)
    started_at = (
        scheduled_at + timedelta(minutes=started_at_offset_minutes)
        if started_at_offset_minutes is not None
        else None
    )
    return SimpleNamespace(
        status=status,
        scheduled_at=scheduled_at,
        duration_minutes=duration_minutes,
        started_at=started_at,
        ended_at=None,
        actual_duration_minutes=None,
    )


def test_auto_cancel_elapsed_scheduled_sessions_cancels_elapsed_only() -> None:
    db = _FakeDb()
    elapsed = _mk_session(minutes_ago=80, duration_minutes=30, status="scheduled")
    active = _mk_session(minutes_ago=10, duration_minutes=30, status="scheduled")
    done = _mk_session(minutes_ago=80, duration_minutes=30, status="completed")

    cancelled = _auto_cancel_elapsed_scheduled_sessions(db, [elapsed, active, done])

    assert cancelled == 1
    assert elapsed.status == "cancelled"
    assert active.status == "scheduled"
    assert done.status == "completed"
    assert db.commit_calls == 1


def test_auto_cancel_elapsed_scheduled_sessions_no_changes_no_commit() -> None:
    db = _FakeDb()
    active = _mk_session(minutes_ago=5, duration_minutes=30, status="scheduled")

    cancelled = _auto_cancel_elapsed_scheduled_sessions(db, [active])

    assert cancelled == 0
    assert active.status == "scheduled"
    assert db.commit_calls == 0


def test_auto_cancel_elapsed_in_progress_becomes_completed_not_cancelled() -> None:
    """In-progress session past its window is treated as completed — the
    meeting actually happened; cancellation would mislabel it as a no-show.
    """
    db = _FakeDb()
    elapsed_in_progress = _mk_session(
        minutes_ago=90,
        duration_minutes=30,
        status="in_progress",
        started_at_offset_minutes=2,
    )

    mutated = _auto_cancel_elapsed_scheduled_sessions(db, [elapsed_in_progress])

    assert mutated == 1
    assert elapsed_in_progress.status == "completed"
    assert elapsed_in_progress.ended_at is not None
    assert elapsed_in_progress.actual_duration_minutes is not None
    assert elapsed_in_progress.actual_duration_minutes >= 0
    assert db.commit_calls == 1


def test_auto_cancel_elapsed_pending_becomes_cancelled() -> None:
    """Pending booking the doctor never decided lapses as 'cancelled' once
    its scheduled time arrives.
    """
    db = _FakeDb()
    lapsed_pending = _mk_session(minutes_ago=5, duration_minutes=30, status="pending")

    mutated = _auto_cancel_elapsed_scheduled_sessions(db, [lapsed_pending])

    assert mutated == 1
    assert lapsed_pending.status == "cancelled"
