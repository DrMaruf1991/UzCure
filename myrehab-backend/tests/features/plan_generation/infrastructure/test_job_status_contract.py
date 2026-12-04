"""Every API/worker status must fit the persisted plan-job status column."""

from typing import get_args

from app.features.plan_generation.api.schemas import JobStatusResponse
from app.models.plan_generation_job import PlanGenerationJob


def test_longest_terminal_status_fits_database_column():
    values = set(get_args(JobStatusResponse.model_fields["status"].annotation))
    longest = max(values, key=len)
    width = PlanGenerationJob.__table__.c.status.type.length

    assert longest == "needs_clinician_input"
    assert width >= len(longest), (
        f"status {longest!r} requires {len(longest)} chars, database model allows {width}"
    )
