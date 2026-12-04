"""The MDT dashboard must report reminder readiness it actually measured.

AUD-016. The dashboard returned a fixed literal:

    "notification_status": "not_configured",
    "notification_note": "Reminders (24h/1h/10m) require scheduler wiring — see audit TODO."

It was wrong in both directions at once. It understated — the 10-minute and
1-hour reminders were registered and running on 5-minute intervals — and it
overstated, naming a 24-hour reminder that had no job at all.

The defect is not either of those. It is that the string is a literal: it would
report exactly the same thing whether the scheduler had three jobs or zero. A
readiness field that never looks cannot be evidence of readiness, which is what
operations and QA were being asked to treat it as.

These tests drive the readiness reader against a scheduler whose registered jobs
they control, so the reported status is checked against a known truth rather than
against whatever this machine happens to be running.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from app.api.endpoints.mdt_coordination import _mdt_reminder_readiness
from app.services.notification_jobs import MDT_REMINDER_JOBS


class _FakeScheduler:
    def __init__(self, job_ids):
        self._jobs = [SimpleNamespace(id=j) for j in job_ids]

    def get_jobs(self):
        return self._jobs


@pytest.fixture
def with_jobs(monkeypatch):
    def _set(job_ids):
        import app.services.background_scheduler as sched

        monkeypatch.setattr(sched, "scheduler", _FakeScheduler(job_ids))

    return _set


def test_every_expected_lead_has_a_job_that_is_actually_registered():
    """The registry and the scheduler must agree.

    This is the drift the literal string hid: the contract named three reminders
    and the scheduler ran two, and nothing compared them.
    """
    import app.services.background_scheduler as sched

    source = __import__("inspect").getsource(sched)
    for minutes, job_id in MDT_REMINDER_JOBS.items():
        assert f'id="{job_id}"' in source, (
            f"lead {minutes}m maps to job id {job_id!r}, which the scheduler never registers"
        )


def test_reports_configured_only_when_all_leads_are_registered(with_jobs):
    with_jobs(list(MDT_REMINDER_JOBS.values()))
    out = _mdt_reminder_readiness()
    assert out["notification_status"] == "configured"
    assert set(out["notification_leads"].values()) == {"configured"}
    assert "24h" in out["notification_leads"]


def test_reports_partial_and_names_the_missing_lead(with_jobs):
    """The regression. This is the state production was actually in — 10m and
    60m running, 24h absent — and the old code called it 'not_configured' with a
    note saying all three needed wiring."""
    running = [MDT_REMINDER_JOBS[10], MDT_REMINDER_JOBS[60]]
    with_jobs(running)
    out = _mdt_reminder_readiness()
    assert out["notification_status"] == "partial"
    assert out["notification_leads"]["10m"] == "configured"
    assert out["notification_leads"]["60m"] == "configured"
    assert out["notification_leads"]["24h"] == "missing"
    assert "24h" in out["notification_note"]


def test_reports_unknown_rather_than_ready_when_nothing_is_registered(with_jobs):
    """A process that runs no scheduler (e.g. a web worker) must not be able to
    claim readiness, and must not claim breakage either."""
    with_jobs([])
    out = _mdt_reminder_readiness()
    assert out["notification_status"] == "unknown"


def test_status_is_not_a_constant(with_jobs):
    """The heart of the finding: the field has to change when the world changes."""
    with_jobs(list(MDT_REMINDER_JOBS.values()))
    all_on = _mdt_reminder_readiness()["notification_status"]
    with_jobs([MDT_REMINDER_JOBS[10]])
    partial = _mdt_reminder_readiness()["notification_status"]
    with_jobs([])
    none = _mdt_reminder_readiness()["notification_status"]
    assert len({all_on, partial, none}) == 3, (
        f"readiness did not vary with the scheduler: {all_on}, {partial}, {none}"
    )


def test_the_24h_reminder_uses_the_same_parameterised_helper():
    """It must not be a second implementation of reminder logic.

    The helper takes the lead in minutes and embeds it in the dedup key, so the
    24-hour path is the 60-minute path with a different number. A hand-rolled
    copy would be able to drift in dedup behaviour and fire twice.
    """
    import inspect

    from app.services import notification_jobs as nj

    src = inspect.getsource(nj.mdt_meeting_24h_reminder_job)
    assert "_mdt_meeting_reminder_for_lead(1440)" in src
    assert nj._LEAD_LABEL_TOKEN[1440] == "24h", "lead token missing -> dedup key would collide"


def test_the_dashboard_actually_uses_the_measured_readiness():
    """The gap a first pass of these tests left open.

    Every test above drives _mdt_reminder_readiness() directly. Reverting the
    dashboard to its old constant string therefore passed all of them — the
    reader was correct and simply unused, which is the exact defect this file
    exists to prevent.

    Pinned on the source of mdt_dashboard rather than through the endpoint,
    because reaching it behaviourally needs a full clinical fixture graph and
    the thing at risk is one line of wiring.
    """
    import inspect

    from app.api.endpoints.mdt_coordination import mdt_dashboard

    src = inspect.getsource(mdt_dashboard)
    assert "_mdt_reminder_readiness(db)" in src, (
        "the dashboard no longer reports measured readiness"
    )
    assert "\"notification_status\":" not in src, (
        "the dashboard hardcodes a notification_status again"
    )


def test_a_worker_without_the_scheduler_defers_to_the_cluster(with_jobs):
    """Readiness is a CLUSTER fact and must not be read from one process.

    Production runs four workers behind a Postgres advisory lock, so exactly one
    starts the scheduler and three legitimately hold no jobs. Reading only this
    process turned the field into a 1-in-4 coin flip: measured on production,
    four consecutive polls returned "unknown" immediately after a deploy that had
    previously returned "configured".

    A worker with no jobs therefore asks the lock the scheduler itself uses to
    elect its leader. If some session holds it, the scheduler is alive in a
    sibling worker running this same build, which registers this same job set.
    """
    with_jobs([])

    class _Session:
        def execute(self, *_a, **_k):
            class _R:
                @staticmethod
                def scalar():
                    return True  # the leader lock IS held somewhere

            return _R()

    out = _mdt_reminder_readiness(_Session())
    assert out["notification_status"] == "configured"
    assert set(out["notification_leads"].values()) == {"configured"}


def test_no_scheduler_anywhere_is_still_unknown_not_ready(with_jobs):
    """The safe direction must survive the cluster-aware path: if no worker holds
    the leader lock, nothing may claim readiness."""
    with_jobs([])

    class _Session:
        def execute(self, *_a, **_k):
            class _R:
                @staticmethod
                def scalar():
                    return False  # nobody holds the lock

            return _R()

    assert _mdt_reminder_readiness(_Session())["notification_status"] == "unknown"


def test_a_failing_lock_probe_never_claims_readiness(with_jobs):
    """A database that cannot answer must not be read as 'ready'."""
    with_jobs([])

    class _Session:
        def execute(self, *_a, **_k):
            raise RuntimeError("database unavailable")

    assert _mdt_reminder_readiness(_Session())["notification_status"] == "unknown"
