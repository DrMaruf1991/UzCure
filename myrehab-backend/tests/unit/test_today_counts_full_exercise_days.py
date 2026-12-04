"""GET /dashboard/today `streak` is the patient's full exercise days in a row.

The Today tile is labelled "Full exercise days in a row"; the number used to be the
schema default 0 because the slicer never computed it. Real SQLite, same rules as the
progress page (`adherence.current_streak`).
"""

from types import SimpleNamespace

import pytest

from app.api.endpoints import patient_dashboard
from app.services.plan_slicer import PlanSlicer
from tests.api.test_results_screen import _world, setup_function  # noqa: F401


@pytest.fixture(autouse=True)
def _slicer_without_streak(monkeypatch):
    monkeypatch.setattr(
        PlanSlicer, "get_patient_today", lambda self, pid: {"tasks": [], "completed": 0, "total": 0}
    )


def _streak(world) -> int:
    out = patient_dashboard.get_today(
        token_data=SimpleNamespace(sub=str(world.user.id), user_id=world.user.id),
        db=world.db,
        clinic_id=world.clinic.id,
    )
    return out["streak"] if isinstance(out, dict) else out.streak


@pytest.fixture(autouse=True)
def _patient_id(monkeypatch):
    monkeypatch.setattr(patient_dashboard, "get_user_id_as_int", lambda t: t.user_id)


def test_today_streak_counts_consecutive_full_days():
    world = _world()
    world.day(1, tasks=2, done=2)
    world.day(2, tasks=2, done=2)
    assert _streak(world) == 2


def test_a_partial_day_ends_the_streak():
    world = _world()
    world.day(1, tasks=2, done=1)
    assert _streak(world) == 0


def test_today_in_progress_does_not_break_it():
    world = _world()
    world.day(0, tasks=2, done=0)
    world.day(1, tasks=2, done=2)
    assert _streak(world) == 1
