from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from types import SimpleNamespace

from app.api.endpoints import doctor_dashboard
from app.core.clinic_time import clinic_today


class _FakeQuery:
    def __init__(self, result):
        self._result = result

    def join(self, *args, **kwargs):
        return self

    def filter(self, *args, **kwargs):
        return self

    def order_by(self, *args, **kwargs):
        return self

    def all(self):
        return self._result


class _FakeDB:
    def __init__(self, query_results):
        self._query_results = query_results
        self._cursor = 0

    def query(self, *args, **kwargs):
        if self._cursor >= len(self._query_results):
            raise AssertionError("Unexpected extra query call")
        result = self._query_results[self._cursor]
        self._cursor += 1
        return _FakeQuery(result)


def _add_months(base_month_start: date, delta_months: int) -> date:
    month_index = (base_month_start.year * 12 + (base_month_start.month - 1)) + delta_months
    year = month_index // 12
    month = month_index % 12 + 1
    return date(year, month, 1)


def _month_key(value: date) -> str:
    return f"{value.year:04d}-{value.month:02d}"


def test_doctor_revenue_overview_route_registered():
    # fastapi >=0.135 wraps included routes in an opaque router object;
    # router.routes can no longer be traversed for paths. The OpenAPI
    # schema still resolves every route, so assert via it instead.
    from fastapi import FastAPI

    app = FastAPI()
    app.include_router(doctor_dashboard.router)
    assert "/revenue-overview" in app.openapi()["paths"]


def test_doctor_revenue_overview_returns_expected_metrics_and_trend():
    # Changed 2026-09-17 (backend-o4-analytics-week-starts-timezone): months are clinic
    # calendar months, so "this month" is the clinic's, not the server's UTC date.
    current_month_start = clinic_today().replace(day=1)
    previous_month_start = _add_months(current_month_start, -1)

    assigned_rows = [SimpleNamespace(patient_id=1), SimpleNamespace(patient_id=2)]
    latest_plan_rows = [
        SimpleNamespace(patient_id=1, status="active"),
        SimpleNamespace(patient_id=2, status="completed"),
    ]
    completed_task_rows = [
        SimpleNamespace(scheduled_date=current_month_start + timedelta(days=1)),
        SimpleNamespace(scheduled_date=current_month_start + timedelta(days=2)),
        SimpleNamespace(scheduled_date=current_month_start + timedelta(days=3)),
        SimpleNamespace(scheduled_date=previous_month_start + timedelta(days=1)),
    ]
    approved_plan_rows = [
        SimpleNamespace(
            approved_at=datetime(
                current_month_start.year,
                current_month_start.month,
                5,
                tzinfo=timezone.utc,
            )
        )
    ]
    # Eligible reward-ledger rows (subscription_period_start, calculated_reward_amount):
    # two in the current month (33 + 17 = 50) and one in the previous month (20).
    reward_rows = [
        (
            datetime(current_month_start.year, current_month_start.month, 3, tzinfo=timezone.utc),
            Decimal("33.00"),
        ),
        (
            datetime(current_month_start.year, current_month_start.month, 9, tzinfo=timezone.utc),
            Decimal("17.00"),
        ),
        (
            datetime(
                previous_month_start.year, previous_month_start.month, 12, tzinfo=timezone.utc
            ),
            Decimal("20.00"),
        ),
    ]
    fake_db = _FakeDB(
        [assigned_rows, latest_plan_rows, completed_task_rows, approved_plan_rows, reward_rows]
    )

    response = doctor_dashboard.get_doctor_revenue_overview(
        current_user=SimpleNamespace(id=77),
        db=fake_db,
        clinic_id=1,
        months=6,
    )

    # Revenue now reflects the eligible reward ledger, attributed by month.
    assert response["metrics"]["monthly_recurring_revenue_uzs"] == 50.0
    assert response["metrics"]["patients_count"] == 1
    assert response["metrics"]["total_revenue_uzs"] == 70.0
    # growth = (50 - 20) / 20 * 100 = 150%
    assert response["metrics"]["growth_percent"] == 150.0

    assert len(response["trend"]) == 6
    assert response["trend"][-1]["month"] == _month_key(current_month_start)
    assert response["trend"][-1]["completed_tasks"] == 3
    assert response["trend"][-1]["approved_plans"] == 1
    assert response["trend"][-1]["revenue_uzs"] == 50.0

    assert response["trend"][-2]["month"] == _month_key(previous_month_start)
    assert response["trend"][-2]["completed_tasks"] == 1
    assert response["trend"][-2]["approved_plans"] == 0
    assert response["trend"][-2]["revenue_uzs"] == 20.0

    assert response["wallet"]["monthly_change_uzs"] == 30.0
    assert response["wallet"]["balance_uzs"] == response["metrics"]["total_revenue_uzs"]


def test_doctor_revenue_overview_returns_zero_payload_when_no_assignments():
    fake_db = _FakeDB([[]])
    response = doctor_dashboard.get_doctor_revenue_overview(
        current_user=SimpleNamespace(id=77),
        db=fake_db,
        clinic_id=1,
        months=3,
    )

    assert response["metrics"] == {
        "total_revenue_uzs": 0.0,
        "monthly_recurring_revenue_uzs": 0.0,
        "patients_count": 0,
        "growth_percent": 0.0,
    }
    assert response["wallet"] == {"balance_uzs": 0.0, "monthly_change_uzs": 0.0}
    assert len(response["trend"]) == 3
    assert all(item["revenue_uzs"] == 0.0 for item in response["trend"])


def test_the_first_hours_of_a_clinic_month_belong_to_that_month():
    """The 1st at 01:00 Tashkent is the last day of the previous month at 20:00 UTC."""
    from zoneinfo import ZoneInfo

    current_month_start = clinic_today().replace(day=1)
    first_hour_local = datetime.combine(
        current_month_start, datetime.min.time(), ZoneInfo("Asia/Tashkent")
    ) + timedelta(hours=1)
    as_utc = first_hour_local.astimezone(timezone.utc)
    assert as_utc.date() < current_month_start  # what `.date()` used to bucket by

    fake_db = _FakeDB(
        [
            [SimpleNamespace(patient_id=1)],
            [SimpleNamespace(patient_id=1, status="active")],
            [],
            [SimpleNamespace(approved_at=as_utc)],
            [(as_utc, Decimal("40.00"))],
        ]
    )

    response = doctor_dashboard.get_doctor_revenue_overview(
        current_user=SimpleNamespace(id=77), db=fake_db, clinic_id=1, months=3
    )

    assert response["trend"][-1]["month"] == _month_key(current_month_start)
    assert response["trend"][-1]["approved_plans"] == 1
    assert response["trend"][-1]["revenue_uzs"] == 40.0
    assert response["trend"][-2]["approved_plans"] == 0
