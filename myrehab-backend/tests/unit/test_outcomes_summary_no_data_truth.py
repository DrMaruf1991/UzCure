"""GET /outcomes/my/summary never states a finding it has no data for.

Measured on staging (backend 100e871b, same outcomes.py as 32188c5) for the
seeded patient with no pain assessments and no scheduled tasks, the response
was ``trends.pain = "stable"`` with both weekly averages null, and
``compliance.rate = 0`` with ``completed = 0, total = 0``. The patient's
Progress page rendered "Pain trend: Stable" and "Adherence 0%": a clinical
reassurance and a failure score, both invented.

These tests drive the real handler with the database stubbed at the query
boundary, so they exercise the handler's own decisions, not a copy of them.
"""

from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from app.api.endpoints import outcomes


def _db(pain_this_week, pain_last_week, tasks):
    """A session whose queries return: no latest assessments, the given tasks,
    then the two weekly pain averages, in the order the handler asks."""
    db = MagicMock()
    query = db.query.return_value
    query.filter.return_value.order_by.return_value.first.return_value = None
    query.filter.return_value.all.return_value = tasks
    query.filter.return_value.scalar.side_effect = [pain_this_week, pain_last_week]
    return db


def _summary(monkeypatch, *, pain_this_week=None, pain_last_week=None, tasks=()):
    monkeypatch.setattr(
        outcomes,
        "get_active_patient_enrollment",
        lambda db, user_id, clinic_id: SimpleNamespace(id=7),
    )
    return outcomes.get_my_outcome_summary(
        db=_db(pain_this_week, pain_last_week, list(tasks)),
        clinic_id=1,
        current_user=SimpleNamespace(id=4, role="patient"),
    )


def test_no_pain_assessments_is_no_trend_not_stable(monkeypatch):
    summary = _summary(monkeypatch)
    assert summary["trends"]["pain"] is None
    assert summary["trends"]["avg_pain_this_week"] is None
    assert summary["trends"]["avg_pain_last_week"] is None


@pytest.mark.parametrize(("this_week", "last_week"), [(5.0, None), (None, 5.0)])
def test_one_week_of_pain_data_is_not_a_trend(monkeypatch, this_week, last_week):
    assert (
        _summary(monkeypatch, pain_this_week=this_week, pain_last_week=last_week)["trends"]["pain"]
        is None
    )


def test_a_real_average_of_zero_is_data_not_absence(monkeypatch):
    # `if this_week_pain and last_week_pain` treated a measured 0/10 as missing.
    assert (
        _summary(monkeypatch, pain_this_week=0.0, pain_last_week=0.0)["trends"]["pain"] == "stable"
    )
    assert (
        _summary(monkeypatch, pain_this_week=0.0, pain_last_week=3.0)["trends"]["pain"]
        == "improving"
    )


@pytest.mark.parametrize(
    ("this_week", "last_week", "expected"),
    [(4.0, 7.0, "improving"), (6.0, 3.0, "worsening"), (5.0, 5.5, "stable")],
)
def test_trend_is_computed_when_both_weeks_have_data(monkeypatch, this_week, last_week, expected):
    assert (
        _summary(monkeypatch, pain_this_week=this_week, pain_last_week=last_week)["trends"]["pain"]
        == expected
    )


def test_no_scheduled_tasks_is_no_adherence_rate_not_zero(monkeypatch):
    compliance = _summary(monkeypatch)["compliance"]
    assert compliance["total"] == 0
    assert compliance["rate"] is None


def test_scheduled_tasks_none_completed_is_a_real_zero(monkeypatch):
    tasks = [SimpleNamespace(status="pending"), SimpleNamespace(status="skipped")]
    compliance = _summary(monkeypatch, tasks=tasks)["compliance"]
    assert (compliance["completed"], compliance["total"], compliance["rate"]) == (0, 2, 0.0)
