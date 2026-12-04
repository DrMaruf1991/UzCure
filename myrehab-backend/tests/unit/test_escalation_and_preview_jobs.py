"""The two new cron jobs actually run — §18.9 sweeper and §6 evening preview.

Both jobs follow this repository's rule that a notification job NEVER raises:
everything is wrapped in try/except and logged. That rule is right, and it is
also exactly why these tests exist — a job that crashed on its first line
would look identical, from the outside, to a job with nothing to do. Silence
is the designed failure mode, so silence cannot be the only thing we check.

So each test drives the job with a realistic row and asserts on the OBSERVABLE
effect: what was emitted, and what was written back to the notification.
"""

from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.services.notification_jobs import (
    critical_escalation_sweeper_job,
    patient_tomorrow_preview_job,
)


# Every age below is measured from the test's own instant, the `now_utc` fixture (tests/conftest.py),
# read once when the test starts and passed to the factories. A module-level datetime.now() was read
# when pytest imported this module, minutes to hours before the test ran in the complete suite.


def _overdue_notification(now, **kw):
    n = MagicMock()
    n.id = 101
    n.user_id = 7
    n.patient_id = 3
    n.notification_type = "patient_emergency"
    n.escalation_deadline_at = now - timedelta(minutes=20)
    n.escalated_at = None
    n.escalated_to_user_id = None
    n.escalation_level = 0
    n.acknowledged_at = None
    n.is_resolved = False
    n.sent_at = now - timedelta(minutes=35)
    n.created_at = now - timedelta(minutes=35)
    for k, v in kw.items():
        setattr(n, k, v)
    return n


def _db_returning(rows):
    db = MagicMock()
    chain = db.query.return_value.filter.return_value
    chain.order_by.return_value.limit.return_value.all.return_value = rows
    # patient lookup used for the template's {patient_name}
    chain.first.return_value = None
    return db


class TestEscalationSweeper:
    @pytest.mark.asyncio
    async def test_overdue_alert_is_escalated_to_the_second_recipient(self, now_utc):
        notif = _overdue_notification(now_utc)
        db = _db_returning([notif])

        with (
            patch("app.services.notification_jobs.SessionLocal", return_value=db),
            patch("app.services.notification_jobs.notify_async", new_callable=AsyncMock) as notify,
            patch("app.services.escalation_policy.next_recipient", return_value=42),
        ):
            await critical_escalation_sweeper_job()

        notify.assert_awaited_once()
        assert notify.await_args.args[1] == "escalation_unacknowledged"
        assert notify.await_args.kwargs["doctor_user_id"] == 42
        # Points back at the ORIGINAL alert, not a contextless copy.
        assert notify.await_args.kwargs["reference_type"] == "notification"
        assert notify.await_args.kwargs["reference_id"] == 101

        assert notif.escalated_to_user_id == 42
        assert notif.escalation_level == 1
        assert notif.escalated_at is not None

    @pytest.mark.asyncio
    async def test_exhausted_ladder_is_recorded_not_retried_forever(self, now_utc):
        """A patient with one clinician and no admin has a coverage gap. The
        row must be marked so it stops being re-swept AND stays queryable."""
        notif = _overdue_notification(now_utc)
        db = _db_returning([notif])

        with (
            patch("app.services.notification_jobs.SessionLocal", return_value=db),
            patch("app.services.notification_jobs.notify_async", new_callable=AsyncMock) as notify,
            patch("app.services.escalation_policy.next_recipient", return_value=None),
        ):
            await critical_escalation_sweeper_job()

        notify.assert_not_awaited()
        assert notif.escalated_at is not None  # will not be swept again
        assert notif.escalation_level == -1  # distinguishable from a real escalation

    @pytest.mark.asyncio
    async def test_stale_alert_expires_instead_of_paging_anyone(self, now_utc):
        """Past the horizon, the situation was almost certainly handled off
        platform. Paging now would be noise about stale information — and on
        first deploy, would page the whole clinic about weeks of history."""
        notif = _overdue_notification(
            now_utc,
            escalation_deadline_at=now_utc - timedelta(days=30),
            sent_at=now_utc - timedelta(days=30),
            created_at=now_utc - timedelta(days=30),
        )
        db = _db_returning([notif])

        with (
            patch("app.services.notification_jobs.SessionLocal", return_value=db),
            patch("app.services.notification_jobs.notify_async", new_callable=AsyncMock) as notify,
            patch("app.services.escalation_policy.next_recipient", return_value=42),
        ):
            await critical_escalation_sweeper_job()

        notify.assert_not_awaited()
        assert notif.escalation_level == -1

    @pytest.mark.asyncio
    async def test_nothing_due_emits_nothing(self):
        db = _db_returning([])
        with (
            patch("app.services.notification_jobs.SessionLocal", return_value=db),
            patch("app.services.notification_jobs.notify_async", new_callable=AsyncMock) as notify,
        ):
            await critical_escalation_sweeper_job()
        notify.assert_not_awaited()


class TestTomorrowPreview:
    def _patient(self, pid=3, user_id=9):
        p = MagicMock()
        p.id = pid
        p.user_id = user_id
        return p

    def _db(self, patients, tasks, appointments=None):
        db = MagicMock()

        def query(model):
            q = MagicMock()
            name = getattr(model, "__name__", str(model))
            if name == "Patient":
                q.filter.return_value.limit.return_value.all.return_value = patients
            elif name == "DailyTask":
                q.filter.return_value.all.return_value = tasks
            else:  # TeleconsultSession
                q.filter.return_value.order_by.return_value.all.return_value = appointments or []
            return q

        db.query.side_effect = query
        return db

    def _task(self, precautions=None):
        t = MagicMock()
        t.precautions = precautions
        return t

    @pytest.mark.asyncio
    async def test_empty_day_sends_nothing(self, now_utc):
        """§8/§18.6: "you have nothing tomorrow" is the definition of a
        low-value push, and sending it is how a companion becomes a nuisance.
        """
        db = self._db([self._patient()], tasks=[])
        with (
            patch("app.services.notification_jobs.SessionLocal", return_value=db),
            patch("app.services.notification_jobs.notify_async", new_callable=AsyncMock) as notify,
            patch("app.services.time_policy.user_zone", return_value=timezone.utc),
            patch("app.services.notification_jobs.datetime") as dt,
        ):
            dt.now.return_value = now_utc.replace(hour=20, minute=0)
            dt.combine = datetime.combine
            await patient_tomorrow_preview_job()

        notify.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_outside_the_evening_window_sends_nothing(self, now_utc):
        """The job runs hourly and gates on each patient's LOCAL clock, so one
        UTC tick serves every timezone without firing at 3am for anyone."""
        db = self._db([self._patient()], tasks=[self._task()])
        with (
            patch("app.services.notification_jobs.SessionLocal", return_value=db),
            patch("app.services.notification_jobs.notify_async", new_callable=AsyncMock) as notify,
            patch("app.services.time_policy.user_zone", return_value=timezone.utc),
            patch("app.services.notification_jobs.datetime") as dt,
        ):
            dt.now.return_value = now_utc.replace(hour=11, minute=0)
            dt.combine = datetime.combine
            await patient_tomorrow_preview_job()

        notify.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_evening_with_tasks_sends_a_preview(self, caplog, now_utc):
        """The positive case, and the one the two tests above cannot give.

        Both of those assert that NOTHING was sent — which is precisely what a
        job crashing on its first line also looks like, because every job here
        swallows its exceptions by design. This test proves the path actually
        executes, and the caplog assertion proves it did not merely reach the
        end via the except branch.
        """
        db = self._db(
            [self._patient()],
            tasks=[self._task(), self._task(precautions="No overhead lifting")],
        )
        with (
            patch("app.services.notification_jobs.SessionLocal", return_value=db),
            patch("app.services.notification_jobs.notify_async", new_callable=AsyncMock) as notify,
            patch("app.services.time_policy.user_zone", return_value=timezone.utc),
            patch("app.services.notification_jobs.datetime") as dt,
        ):
            dt.now.return_value = now_utc.replace(hour=20, minute=30)
            dt.combine = datetime.combine
            with caplog.at_level("ERROR"):
                await patient_tomorrow_preview_job()

        notify.assert_awaited_once()
        assert notify.await_args.args[1] == "tomorrow_preview"
        params = notify.await_args.kwargs["template_params"]
        assert params["task_count"] == 2
        # §6 asks for "unusual restrictions"; the note carries one when the
        # plan has one, and stays empty rather than inventing filler when not.
        assert params["note"] == "No overhead lifting"
        assert not [r for r in caplog.records if r.levelname == "ERROR"]
