"""C7-9/C7-12: a repeated /deliver is answered from the delivered row, whatever came after.

Root: approval_use_case.DeliverPlanUseCase replayed a repeated delivery only while
`status == "delivered"`. Once the patient's plan moved on (active, paused,
completed, expired) a client retry of the same /deliver - a lost response, a
double click - answered 409 "only 'approved' plans can be delivered" although
the plan HAD been delivered, and the screen showed a failure for a success.
A delivered plan is any status reached through delivery with its persisted
`delivered_at`; it replays with `replayed=True` (no duplicate notifications).
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone

import pytest

from app.features.plan_generation.application.approval_use_case import DeliverPlanUseCase
from app.features.plan_generation.domain.approval import DeliveryRequest

WHEN = datetime(2026, 10, 1, 9, 0, tzinfo=timezone.utc)


class _Writer:
    def __init__(self, status: str, delivered_at=WHEN):
        self.ownership = (7, status, 42, delivered_at)
        self.delivered = False

    async def get_plan_ownership(self, *, plan_id, clinic_id):
        return self.ownership

    async def mark_delivered(self, **kw):
        self.delivered = True
        raise AssertionError("a delivered plan is never published twice")


@pytest.mark.parametrize("status", ["delivered", "active", "paused", "completed", "expired"])
def test_a_repeated_delivery_replays_after_the_plan_moved_on(status):
    writer = _Writer(status)
    out = asyncio.run(DeliverPlanUseCase(writer).execute(DeliveryRequest(plan_id=5, doctor_id=7, clinic_id=1)))
    assert out.replayed is True and out.delivered_at == WHEN and out.patient_id == 42
    assert writer.delivered is False


@pytest.mark.parametrize("status", ["draft", "rejected", "archived"])
def test_a_plan_never_delivered_is_still_refused(status):
    from app.features.plan_generation.domain.errors import PlanNotDeliverable

    with pytest.raises(PlanNotDeliverable):
        asyncio.run(
            DeliverPlanUseCase(_Writer(status, None)).execute(DeliveryRequest(plan_id=5, doctor_id=7, clinic_id=1))
        )
