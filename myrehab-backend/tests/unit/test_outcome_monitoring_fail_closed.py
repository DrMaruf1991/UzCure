from unittest.mock import AsyncMock, patch

import pytest

from app.services.notification_jobs import doctor_outcome_monitoring_job


@pytest.mark.asyncio
async def test_outcome_monitoring_requires_patient_specific_clinician_policy():
    with (
        patch("app.services.notification_jobs.SessionLocal") as session_local,
        patch("app.services.notification_jobs.notify_async", new_callable=AsyncMock) as notify,
    ):
        result = await doctor_outcome_monitoring_job()

    assert result is None
    session_local.assert_not_called()
    notify.assert_not_awaited()
