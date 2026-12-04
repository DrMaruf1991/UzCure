"""A caregiver is never told a completion rate for a patient who had nothing scheduled.

GET /caregivers/patient/{id}/progress answered `recent_compliance.rate: 0` with
`completed: 0, total: 0`, and the caregiver's Progress page rendered "0% recent
completion" (measured on the local stack for the seeded patient). The response model
typed the rate as a non-nullable float, so the endpoint could not say "not measured".
Same absent-vs-zero class as the outcome summary fix.
"""

from types import SimpleNamespace
from unittest.mock import MagicMock

from app.api.endpoints import caregivers
from app.schemas.responses import CaregiverPatientProgressResponse


def _progress(tasks):
    link = SimpleNamespace(can_view_progress=True)
    db = MagicMock()
    link_query, points_query, tasks_query = MagicMock(), MagicMock(), MagicMock()
    link_query.filter.return_value.first.return_value = link
    points_query.filter.return_value.first.return_value = None
    tasks_query.filter.return_value.order_by.return_value.limit.return_value.all.return_value = (
        tasks
    )
    db.query.side_effect = [link_query, points_query, tasks_query]
    return caregivers.get_patient_progress_for_caregiver(
        patient_id=1, db=db, current_user=SimpleNamespace(id=5)
    )


def test_no_scheduled_task_is_no_rate_not_zero():
    compliance = _progress([])["recent_compliance"]
    assert (compliance["completed"], compliance["total"], compliance["rate"]) == (0, 0, None)


def test_scheduled_tasks_none_completed_is_a_real_zero():
    tasks = [SimpleNamespace(is_completed=False), SimpleNamespace(is_completed=False)]
    compliance = _progress(tasks)["recent_compliance"]
    assert (compliance["completed"], compliance["total"], compliance["rate"]) == (0, 2, 0.0)


def test_response_model_carries_a_missing_rate_as_null():
    response = CaregiverPatientProgressResponse.model_validate(
        {
            "patient_id": 1,
            "current_streak": 0,
            "total_points": 0,
            "level": 1,
            "recent_compliance": {"completed": 0, "total": 0, "rate": None},
        }
    )
    assert response.model_dump()["recent_compliance"]["rate"] is None
