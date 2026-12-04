"""An unknown plan duration is not an error, and not eight weeks.

FOUND BY DIFFING THE RUNNING PRODUCTION IMAGE AGAINST main, not by reading.
Production (32188c53, never merged) declares

    ActivePlanDetail.duration_weeks: Optional[int] = None

main declares `duration_weeks: int = 8`. The column is nullable
(rehab_plan.py:128) and the writer sets None when the generator gives no total
(plan_writer.py: `_coerce_int(...) or None`), so NULL is reachable.

Executed in both running containers before the fix:
    myrehab-staging-api-1 (main): ValidationError, input_value=None
    myrehab-prod-api-1:           None ACCEPTED

Who notices: any patient whose delivered plan has a NULL duration cannot open
it -- GET /api/plans/my/active and /my/current answer 500. main's own web
client already expects null (patient-plan.tsx: `duration_weeks?: number | null`
and it omits the fact when null), so main's API and main's web client
contradict each other.

The `= 8` default is the second defect: a plan of unknown length is not an
eight-week plan. That is the truth invariant -- absence rendered as a plausible
number.
"""
import pytest
from pydantic import ValidationError

from app.schemas.plan import ActivePlanDetail


def test_an_unknown_duration_is_accepted():
    detail = ActivePlanDetail.model_validate({"plan_id": 1, "duration_weeks": None})
    assert detail.duration_weeks is None, "an unknown duration must stay unknown"


def test_an_absent_duration_is_not_invented_as_eight_weeks():
    detail = ActivePlanDetail.model_validate({"plan_id": 1})
    assert detail.duration_weeks is None, (
        "a plan whose length nobody recorded is not an eight-week plan"
    )


def test_a_real_duration_survives():
    assert ActivePlanDetail.model_validate({"plan_id": 1, "duration_weeks": 12}).duration_weeks == 12


def test_a_non_integer_duration_is_still_rejected():
    with pytest.raises(ValidationError):
        ActivePlanDetail.model_validate({"plan_id": 1, "duration_weeks": "twelve"})
