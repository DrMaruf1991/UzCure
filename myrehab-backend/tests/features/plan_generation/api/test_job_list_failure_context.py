from types import SimpleNamespace
from unittest.mock import patch

import pytest

from app.features.plan_generation.api import routes
from app.features.plan_generation.application.ports import JobListItem


@pytest.mark.asyncio
async def test_failed_job_list_preserves_actionable_failure_context() -> None:
    class FakeRepo:
        async def list_for_doctor(self, **_: object):
            return (
                [
                    JobListItem(
                        job_id="safetyblockedjob01",
                        patient_id=172,
                        status="failed",
                        created_at="2026-08-28T12:00:24+00:00",
                        verdict=None,
                        escalation_level=None,
                        plan_id=None,
                        progress_step="safety_interpretation",
                        error_code=(
                            "SAFETY_INTERPRETATION_BLOCKED:"
                            "immediate_clinical_review_required"
                        ),
                        error_message=(
                            "Clinical safety review is required before "
                            "rehabilitation generation."
                        ),
                    )
                ],
                1,
                None,
            )

    with patch.object(routes, "SqlJobRepo", return_value=FakeRepo()):
        response = await routes.list_plan_jobs(
            status_filter=None,
            patient_id=172,
            verdict=None,
            limit=24,
            cursor=None,
            offset=0,
            db=SimpleNamespace(),
            current_user=SimpleNamespace(id=9),
            clinic_id=3,
        )

    item = response.items[0]
    assert item.progress_step == "safety_interpretation"
    assert item.error_code == (
        "SAFETY_INTERPRETATION_BLOCKED:immediate_clinical_review_required"
    )
    assert item.error_message == (
        "Clinical safety review is required before rehabilitation generation."
    )
