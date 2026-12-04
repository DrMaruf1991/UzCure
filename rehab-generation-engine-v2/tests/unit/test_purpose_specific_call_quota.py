"""Dedicated presentation quota cannot buy clinical requests or reset on restart."""
import asyncio
from dataclasses import replace
import pytest
from app.features.plan_generation.application import call_ledger, spend_ledger
from app.features.plan_generation.application.dispatch_budget import PhysicalCallCapReached
from app.features.plan_generation.infrastructure.call_recorder import RecordingLLMProvider
from tests.unit.test_g0_call_ledger import _Provider, _req, _schema  # noqa: F401
A='assess_patient_context'
W='author_grounded_rehabilitation_plan'
V='verify_complete_artifact'
T='translate_plan_presentations'
Q='verify_plan_presentations'

def test_a_generation_has_three_clinical_calls_no_presentation_quota_and_no_restart_reset():
    """THREE CALLS (owner, 2026-10-09). A generation's presentations are derived
    from Author and Verify, so it has no presentation quota to buy clinical calls
    with; a fourth clinical or a repair call is refused; a restart resets nothing."""
    from app.features.plan_generation.application.dispatch_budget import LogicalCallContractRefused

    job='separate-presentation-quota'
    spend_ledger.begin()
    call_ledger.begin(job, 1, physical_call_cap=3)
    provider=_Provider('ok')
    leaf=RecordingLLMProvider(provider)

    async def run():
        for stage in (A, W, V):
            await leaf.call_with_tool(replace(_req(), generation_stage=stage))
        assert provider.calls == 3
        for stage in (T, Q, 'repair_rejected_artifact_paths', 'recheck_repaired_artifact_paths'):
            with pytest.raises(LogicalCallContractRefused):
                await leaf.call_with_tool(replace(_req(), generation_stage=stage))
        with pytest.raises(PhysicalCallCapReached):
            await leaf.call_with_tool(replace(_req(), generation_stage=V))
        call_ledger.begin(job, 2, physical_call_cap=3)
        with pytest.raises(LogicalCallContractRefused):
            await leaf.call_with_tool(replace(_req(), generation_stage=T))
        with pytest.raises(PhysicalCallCapReached):
            await leaf.call_with_tool(replace(_req(), generation_stage=A))
        assert provider.calls == 3

    asyncio.run(asyncio.wait_for(run(), 60))


def test_presentation_resume_preflight_distinguishes_complete_pending_and_unused():
    from app.features.plan_generation.application.dispatch_budget import presentation_calls_available, presentation_operations_available
    from app.features.plan_generation.application.dispatch_budget import MAX_PRESENTATION_CALLS, PRESENTATION_STAGE_CAPS
    # One translation reserved and completed: it replays, so its slot stays available.
    call_ledger.begin('quota-resume', 2, physical_call_cap=5, prior_physical_calls=5,
        presentation_usage={'counts': {T:1}, 'completed':[T]})
    assert presentation_calls_available() == MAX_PRESENTATION_CALLS - 1
    assert presentation_operations_available() == {T: PRESENTATION_STAGE_CAPS[T], Q: PRESENTATION_STAGE_CAPS[Q]}
    # One translation reserved but not completed: its slot is spent.
    call_ledger.begin('quota-resume', 3, physical_call_cap=5, prior_physical_calls=5,
        presentation_usage={'counts': {T:1}, 'completed':[]})
    assert presentation_calls_available() == MAX_PRESENTATION_CALLS - 1
    assert presentation_operations_available() == {T: PRESENTATION_STAGE_CAPS[T] - 1, Q: PRESENTATION_STAGE_CAPS[Q]}

