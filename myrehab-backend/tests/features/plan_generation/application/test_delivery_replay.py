from datetime import datetime, timezone

import pytest

from app.features.plan_generation.application.approval_use_case import DeliverPlanUseCase
from app.features.plan_generation.domain.approval import DeliveryRequest
from app.features.plan_generation.domain.errors import PlanNotDeliverable


class AlreadyDeliveredWriter:
    marks = 0

    async def get_plan_ownership(self, **_kwargs):
        return (7, "delivered", 42, datetime(2026, 8, 14, tzinfo=timezone.utc))

    async def mark_delivered(self, **_kwargs):
        self.marks += 1
        raise AssertionError("an already-delivered plan must not be published twice")

    async def block_drug_titles(self, **_kwargs):
        raise AssertionError("a replay must not repeat delivery notifications")


@pytest.mark.asyncio
async def test_same_doctor_delivery_retry_returns_persisted_outcome_without_republication():
    writer = AlreadyDeliveredWriter()
    outcome = await DeliverPlanUseCase(writer).execute(
        DeliveryRequest(plan_id=9, doctor_id=7, clinic_id=3)
    )

    assert outcome.plan_id == 9
    assert outcome.patient_id == 42
    assert outcome.replayed is True
    assert writer.marks == 0


@pytest.mark.asyncio
async def test_delivered_plan_without_persisted_timestamp_fails_closed():
    writer = AlreadyDeliveredWriter()

    async def missing_timestamp(**_kwargs):
        return (7, "delivered", 42, None)

    writer.get_plan_ownership = missing_timestamp
    with pytest.raises(PlanNotDeliverable, match="persisted delivery timestamp"):
        await DeliverPlanUseCase(writer).execute(
            DeliveryRequest(plan_id=9, doctor_id=7, clinic_id=3)
        )
