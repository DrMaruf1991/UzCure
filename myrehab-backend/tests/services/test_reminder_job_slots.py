"""The slot scanner behind the settings screen's reminder toggles.

`exercise_reminder_job` now emits two kinds of nudge from one 15-minute pass.
Both are suppressed by a "did we already do this today" guard, and the check-in
one is additionally suppressed once the patient has logged. What these lock in:

* A check-in nudge fires for a patient with NOTHING left to do today. The
  exercise branch short-circuits on `remaining == 0`, so if the check-in were
  emitted after it, every patient who finished their exercises would silently
  stop being asked for their self-report — the failure would look like the
  feature working for some people.
* It never fires once today's check-in is submitted. A push telling the patient to
  check in, on a day the app already shows as checked in, is the reminder
  contradicting the screen.
* NULL `checkin_reminder_time` is off. That column IS the toggle.
"""

import asyncio
from datetime import date, datetime, time
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest

from app.services import exercise_reminder_job as job
from app.models.daily_log import DailyLog
from app.models.notification import NotificationPreference
from app.models.patient import Patient

TODAY = date(2026, 9, 5)
TZ = ZoneInfo("Asia/Tashkent")


class _Result:
    def __init__(self, rows):
        self._rows = rows

    def filter(self, *a, **k):
        return self

    def all(self):
        return self._rows

    def first(self):
        return self._rows[0] if self._rows else None

    def scalar(self):
        return self._rows[0] if self._rows else 0


class _FakeDB:
    """Dispatches on the queried entity; `func.count(...)` is the odd one out."""

    def __init__(self, prefs, patient, *, remaining=0, checked_in=False, already_sent=()):
        self._rows = {
            NotificationPreference: [prefs],
            Patient: [patient],
            DailyLog: [object()] if checked_in else [],
        }
        self._remaining = remaining
        self._already_sent = set(already_sent)
        self.committed = False
        self.closed = False

    def query(self, *entities):
        entity = entities[0]
        if not isinstance(entity, type):  # func.count(DailyTask.id)
            return _Result([self._remaining])
        from app.models.notification import Notification

        if entity is Notification:
            # `_sent_today` filters by reference_type, which the fake cannot
            # see — so the test names which slots are already spent and this
            # answers "yes" only while that set is non-empty. Each test uses a
            # single slot, keeping the mapping unambiguous.
            return _Result([object()] if self._already_sent else [])
        return _Result(self._rows.get(entity, []))

    def commit(self):
        self.committed = True

    def rollback(self):
        pass

    def close(self):
        self.closed = True


@pytest.fixture
def emitted(monkeypatch):
    """Capture what the job hands the notification router."""
    calls = []

    async def _notify_async(db, event_type, **kwargs):
        calls.append((event_type, kwargs))
        return {}

    from app.services import notification_router

    monkeypatch.setattr(notification_router, "notify_async", _notify_async)
    return calls


def _run(monkeypatch, db, *, now=time(7, 30)):
    class _FrozenDatetime(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime.combine(TODAY, now, tzinfo=TZ)

    monkeypatch.setattr(job, "datetime", _FrozenDatetime)
    monkeypatch.setattr(job, "SessionLocal", lambda: db)
    asyncio.run(job.exercise_reminder_job())


def _prefs(**overrides):
    prefs = SimpleNamespace(
        user_id=10,
        exercise_reminder_time_1=None,
        exercise_reminder_time_2=None,
        checkin_reminder_time=None,
    )
    for field, value in overrides.items():
        setattr(prefs, field, value)
    return prefs


PATIENT = SimpleNamespace(id=7, user_id=10)


class TestCheckinSlot:
    def test_fires_once_the_slot_time_has_passed(self, monkeypatch, emitted):
        db = _FakeDB(_prefs(checkin_reminder_time=time(7, 0)), PATIENT)
        _run(monkeypatch, db, now=time(7, 30))

        assert [event for event, _ in emitted] == ["checkin_reminder"]
        assert emitted[0][1]["template_key"] == "checkin_reminder"
        assert emitted[0][1]["patient_id"] == 7
        assert db.committed is True

    def test_fires_for_a_patient_with_no_exercises_left(self, monkeypatch, emitted):
        # The regression this ordering exists to prevent: the exercise branch
        # `continue`s on remaining == 0, which would swallow the check-in.
        db = _FakeDB(_prefs(checkin_reminder_time=time(7, 0)), PATIENT, remaining=0)
        _run(monkeypatch, db, now=time(9, 0))

        assert [event for event, _ in emitted] == ["checkin_reminder"]

    def test_silent_before_the_slot_time(self, monkeypatch, emitted):
        db = _FakeDB(_prefs(checkin_reminder_time=time(7, 0)), PATIENT)
        _run(monkeypatch, db, now=time(6, 45))
        assert emitted == []

    def test_silent_once_the_patient_has_logged_today(self, monkeypatch, emitted):
        db = _FakeDB(_prefs(checkin_reminder_time=time(7, 0)), PATIENT, checked_in=True)
        _run(monkeypatch, db, now=time(7, 30))
        assert emitted == []

    def test_silent_on_the_second_pass_of_the_day(self, monkeypatch, emitted):
        # The job runs every 15 minutes; only the cadence's latency is meant to
        # change, not how many pushes a patient gets.
        db = _FakeDB(
            _prefs(checkin_reminder_time=time(7, 0)),
            PATIENT,
            already_sent=("checkin_reminder",),
        )
        _run(monkeypatch, db, now=time(7, 30))
        assert emitted == []

    def test_null_time_is_off(self, monkeypatch, emitted):
        db = _FakeDB(_prefs(checkin_reminder_time=None), PATIENT)
        _run(monkeypatch, db, now=time(23, 0))
        assert emitted == []


class TestExerciseSlotsStillWork:
    def test_a_slot_emits_the_grouped_count(self, monkeypatch, emitted):
        db = _FakeDB(_prefs(exercise_reminder_time_1=time(9, 0)), PATIENT, remaining=3)
        _run(monkeypatch, db, now=time(9, 30))

        assert [event for event, _ in emitted] == ["task_reminder"]
        assert emitted[0][1]["template_params"] == {"count": 3}
        assert emitted[0][1]["reference_type"] == "exercise_reminder_slot1"

    def test_nothing_unfinished_means_no_exercise_nudge(self, monkeypatch, emitted):
        db = _FakeDB(_prefs(exercise_reminder_time_1=time(9, 0)), PATIENT, remaining=0)
        _run(monkeypatch, db, now=time(9, 30))
        assert emitted == []

    def test_both_kinds_can_fire_in_one_pass(self, monkeypatch, emitted):
        db = _FakeDB(
            _prefs(checkin_reminder_time=time(7, 0), exercise_reminder_time_1=time(9, 0)),
            PATIENT,
            remaining=2,
        )
        _run(monkeypatch, db, now=time(9, 30))

        assert [event for event, _ in emitted] == ["checkin_reminder", "task_reminder"]
