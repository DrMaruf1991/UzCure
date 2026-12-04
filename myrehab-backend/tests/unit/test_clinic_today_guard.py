"""Clinic day-boundary guard — the ``date.today()`` bug class cannot recur.

The app serves Asia/Tashkent (GMT+5) but runs in UTC containers, so a bare
``date.today()`` / ``datetime.today()`` resolves to the UTC calendar date and
rolls the clinic day over at 05:00 local instead of midnight. In the daily-task
subsystem that is a correctness bug: a patient opening the app between 00:00 and
05:00 Tashkent sees YESTERDAY's tasks, task generation runs for the wrong day,
and streaks/progress attribute to the wrong date (see ``app/core/clinic_time.py``).
``clinic_today()`` is the single source of truth; every "today" in this subsystem
must come from it.

This guard freezes that invariant structurally. It scans the daily-task /
patient-facing modules — where EVERY "today" is a clinic day boundary — and fails
if any bare ``.today()`` call reappears. It runs in the fast (SQLite) job, so a
regression is caught on every push, not only when the timezone-sensitive tests
happen to run after the 05:00-Tashkent boundary (the flake that first surfaced
this class twice).

Scope note: modules with MIXED time semantics are deliberately excluded rather
than force-fit. ``notification_jobs.py`` compares ``func.date(created_at)`` (a
UTC-stored timestamp) to "today" for dedup — that comparison is correctly
UTC-to-UTC and must NOT become ``clinic_today()``. Its clock-day comparisons
against ``scheduled_date`` were converted; its content-rotation seeds and UTC
dedup were intentionally left. Guarding it would demand line-level allowlists and
give false confidence, so it is out of this guard's clean set.
"""

from __future__ import annotations

import pathlib
import re

import pytest

# Backend root (…/backend), derived from this file's location (tests/unit/…).
_BACKEND_ROOT = pathlib.Path(__file__).resolve().parents[2]
_APP = _BACKEND_ROOT / "app"

# The daily-task / patient-facing subsystem: modules where any "today" IS a
# clinic calendar day and therefore MUST come from clinic_today(). Every file
# here was verified to contain zero bare ``.today()`` calls when the guard landed.
_GUARDED_RELPATHS = (
    "api/endpoints/patient_home.py",
    "api/endpoints/patient_upcoming.py",
    "api/endpoints/patient_exercises.py",
    "api/endpoints/patient_plan_detail.py",
    "api/endpoints/patient_progress_tracking.py",
    "api/endpoints/patient_results.py",
    "api/endpoints/patient_progress.py",
    "api/endpoints/patient_vitals.py",
    "api/endpoints/patient_symptoms.py",
    "api/endpoints/tasks.py",
    "api/endpoints/today_tasks.py",
    "api/endpoints/scheduler.py",
    "api/endpoints/triage.py",
    "api/endpoints/checkin.py",
    "services/adherence.py",
    "services/task_scheduler.py",
    "services/task_service.py",
    "services/background_scheduler.py",
)

# Matches ``date.today()``, ``datetime.today()``, ``_date.today()``,
# ``date_type.today()`` — any naive-local "today". ``clinic_today()`` is NOT
# matched (it has ``_today``, not ``.today``), which is exactly the allowed call.
_BARE_TODAY_RE = re.compile(r"\.today\s*\(\s*\)")


def _guarded_files() -> list[pathlib.Path]:
    paths = [_APP / rel for rel in _GUARDED_RELPATHS]
    missing = [str(p.relative_to(_BACKEND_ROOT)) for p in paths if not p.exists()]
    # A guarded module being renamed/removed must be a conscious change to this
    # list, not a silent hole in the guard.
    assert not missing, (
        f"Guarded daily-task modules no longer exist: {missing}. Update "
        "_GUARDED_RELPATHS in this guard if a module was intentionally moved."
    )
    return paths


@pytest.mark.parametrize("path", _guarded_files(), ids=lambda p: p.name)
def test_no_bare_today_in_daily_task_subsystem(path: pathlib.Path) -> None:
    """No bare ``.today()`` in a clinic day-boundary module — use clinic_today().

    If this fails, a ``date.today()`` (or ``datetime.today()``) crept back into
    the daily-task subsystem. Replace it with ``clinic_today()`` from
    ``app.core.clinic_time`` so the clinic day boundary stays at Tashkent
    midnight regardless of the server's UTC clock.
    """
    offenders = [
        f"{path.relative_to(_BACKEND_ROOT)}:{i}: {line.strip()}"
        for i, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1)
        if _BARE_TODAY_RE.search(line)
    ]
    assert not offenders, (
        "Bare .today() (UTC/naive calendar day) in a clinic day-boundary module — "
        "use clinic_today() from app.core.clinic_time instead:\n" + "\n".join(offenders)
    )


def test_guard_regex_matches_the_bug_and_spares_clinic_today() -> None:
    """Self-check: the guard catches the wrong call and allows the right one."""
    assert _BARE_TODAY_RE.search("today = date.today()")
    assert _BARE_TODAY_RE.search("cutoff = _date.today() - timedelta(days=7)")
    assert _BARE_TODAY_RE.search("datetime.today()")
    # clinic_today() is the sanctioned call and must never be flagged.
    assert not _BARE_TODAY_RE.search("today = clinic_today()")
