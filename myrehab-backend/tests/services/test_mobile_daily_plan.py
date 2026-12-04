"""Mobile-only daily plan visibility at clinic-local time boundaries."""

from datetime import date, datetime
from types import SimpleNamespace

import pytest

from app.core.clinic_time import CLINIC_TZ
from app.services.plan_slicer import PlanSlicer


class DailyPlanHarness(PlanSlicer):
    """Keep PlanSlicer's real policy while replacing only database reads."""

    def __init__(self) -> None:
        self.plan = SimpleNamespace(id=77, status="active", pause_reason=None)
        self.tasks_by_date = {
            date(2026, 9, 3): [SimpleNamespace(name="yesterday", status="missed")],
            date(2026, 9, 4): [SimpleNamespace(name="today", status="pending")],
            date(2026, 9, 5): [SimpleNamespace(name="tomorrow", status="pending")],
            date(2026, 9, 6): [SimpleNamespace(name="later", status="pending")],
        }

    def _get_active_plan_and_rules(self, patient_id: int):
        return self.plan, None

    def _get_tasks_for_date(self, patient_id: int, plan_id: int, target_date: date) -> list:
        return self.tasks_by_date.get(target_date, [])

    def _serialize_task(self, task) -> dict:
        return {"name": task.name}

    def get_execution_hold(self, patient_id: int, plan) -> dict:
        return {"hold": False, "alerts": []}


@pytest.mark.parametrize(
    ("now", "expected_dates", "expected_names"),
    [
        (
            datetime(2026, 9, 4, 19, 59, tzinfo=CLINIC_TZ),
            ["2026-09-04"],
            ["today"],
        ),
        (
            datetime(2026, 9, 4, 20, 0, tzinfo=CLINIC_TZ),
            ["2026-09-04", "2026-09-05"],
            ["today", "tomorrow"],
        ),
        (
            datetime(2026, 9, 4, 23, 58, 59, tzinfo=CLINIC_TZ),
            ["2026-09-04", "2026-09-05"],
            ["today", "tomorrow"],
        ),
        (
            datetime(2026, 9, 4, 23, 59, tzinfo=CLINIC_TZ),
            ["2026-09-05"],
            ["tomorrow"],
        ),
        (
            datetime(2026, 9, 5, 0, 0, tzinfo=CLINIC_TZ),
            ["2026-09-05"],
            ["tomorrow"],
        ),
    ],
)
def test_mobile_daily_plan_uses_the_approved_time_window(
    now: datetime,
    expected_dates: list[str],
    expected_names: list[str],
) -> None:
    """A wrong reveal/removal boundary or backlog recall changes these literal days."""
    payload = DailyPlanHarness().get_mobile_daily_plan(patient_id=12, now=now)

    assert [day["date"] for day in payload["days"]] == expected_dates
    assert [task["name"] for day in payload["days"] for task in day["tasks"]] == expected_names
    assert payload["timezone"] == "Asia/Tashkent"
    assert payload["server_local_time"] == now.isoformat()


def test_mobile_daily_plan_never_recalls_an_unfinished_previous_day() -> None:
    """The mobile daily view must not inherit the legacy window's missed-day recall."""
    payload = DailyPlanHarness().get_mobile_daily_plan(
        patient_id=12,
        now=datetime(2026, 9, 4, 9, 0, tzinfo=CLINIC_TZ),
    )

    assert [task["name"] for day in payload["days"] for task in day["tasks"]] == ["today"]
    assert all(day["is_overdue"] is False for day in payload["days"])
