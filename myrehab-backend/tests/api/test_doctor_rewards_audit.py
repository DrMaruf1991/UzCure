"""Tests for GET /api/doctor/rewards/audit (audit finding C-4).

Mirrors the dependency-free fake-DB pattern used by
test_doctor_revenue_overview.py: call the route function directly with a fake
DB, assert on the returned aggregate. No live database required.
"""

from datetime import datetime, timezone
from types import SimpleNamespace

from app.api.endpoints import doctor_dashboard


class _FakeQuery:
    def __init__(self, result):
        self._result = result

    def options(self, *args, **kwargs):
        return self

    def filter(self, *args, **kwargs):
        return self

    def order_by(self, *args, **kwargs):
        return self

    def all(self):
        return self._result


class _FakeDB:
    def __init__(self, rows):
        self._rows = rows

    def query(self, *args, **kwargs):
        return _FakeQuery(self._rows)


def test_doctor_rewards_audit_route_registered():
    # fastapi >=0.135 wraps included routes in an opaque router object;
    # router.routes can no longer be traversed for paths. The OpenAPI
    # schema still resolves every route, so assert via it instead.
    from fastapi import FastAPI

    app = FastAPI()
    app.include_router(doctor_dashboard.router)
    assert "/rewards/audit" in app.openapi()["paths"]


def test_doctor_rewards_audit_returns_zero_aggregate_when_no_rows():
    fake_db = _FakeDB([])
    response = doctor_dashboard.get_doctor_rewards_audit(
        current_user=SimpleNamespace(id=77),
        db=fake_db,
        clinic_id=1,
    )
    # Every field the frontend reads must be present (no undefined → "—").
    for key in (
        "current_period_points",
        "quality_score",
        "active_assigned_subscriptions",
        "eligible_subscription_contribution",
        "currency",
        "estimated_payout",
        "payout_status",
        "last_calculated",
        "audit_status",
    ):
        assert key in response, f"missing field: {key}"
    assert response["current_period_points"] == 0
    assert response["active_assigned_subscriptions"] == 0
    assert response["payout_status"] == "no_data"
    assert response["audit_status"] == "no_data"
    assert response["ledger_rows"] == []


def test_doctor_rewards_audit_aggregates_eligible_rows():
    # Complete fake ledger row: every attribute the service reads (22 fields).
    rows = [
        SimpleNamespace(
            id=1,
            patient_id=5,
            points_awarded=10,
            calculated_reward_amount="100.00",
            eligibility_status="eligible",
            payout_status="pending",
            currency="UZS",
            subscription_reference="SUB-1",
            subscription_id=1,
            subscription_member_id=None,
            subscription_period_start=None,
            subscription_period_end=None,
            event_type="plan_approved",
            calculation_basis=None,
            calculation_reason=None,
            compliance_status=None,
            allocated_patient_revenue=None,
            gross_subscription_amount=None,
            net_eligible_subscription_revenue=None,
            reward_rate=None,
            plan_type=None,
            excluded_reason=None,
            updated_at=datetime(2026, 6, 1, tzinfo=timezone.utc),
        ),
    ]
    fake_db = _FakeDB(rows)
    response = doctor_dashboard.get_doctor_rewards_audit(
        current_user=SimpleNamespace(id=77),
        db=fake_db,
        clinic_id=1,
    )
    assert response["current_period_points"] == 10
    assert response["active_assigned_subscriptions"] == 1
    assert response["currency"] == "UZS"
    assert isinstance(response["ledger_rows"], list)
    assert len(response["ledger_rows"]) == 1
