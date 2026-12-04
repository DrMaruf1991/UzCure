"""A repeated delivery Idempotency-Key is no authority over the current clinic
or owner: every delivery goes through DeliverPlanUseCase (P2-T9)."""

from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.features.plan_generation.api import routes
from app.features.plan_generation.domain import TenancyViolation


@pytest.mark.asyncio
@pytest.mark.parametrize("second_clinic", [1, 2])
async def test_a_repeated_delivery_key_cannot_bypass_the_current_clinic_or_owner(second_clinic):
    outcome = SimpleNamespace(
        plan_id=7,
        patient_id=99,
        delivered_at=datetime(2026, 5, 21, 12, tzinfo=timezone.utc),
        visibility_max_phase=1,
        replayed=False,
    )
    execute = AsyncMock(side_effect=[outcome, TenancyViolation("Current scope denied")])
    with (
        patch.object(routes, "DeliverPlanUseCase") as use_case,
        patch.object(routes, "_after_plan_delivery") as after,
    ):
        use_case.return_value.execute = execute
        first = await routes.deliver_plan(7, "same-key", MagicMock(), SimpleNamespace(id=42), 1)
        assert first.patient_id == 99
        with pytest.raises(TenancyViolation, match="Current scope denied"):
            await routes.deliver_plan(
                7, "same-key", MagicMock(), SimpleNamespace(id=42), second_clinic
            )
    assert execute.await_count == 2
    assert execute.await_args.args[0].clinic_id == second_clinic
    after.assert_called_once()
