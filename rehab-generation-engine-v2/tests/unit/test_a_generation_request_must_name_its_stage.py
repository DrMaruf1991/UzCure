"""Inside a generation every dispatched request names one of the three calls.

The contract check read `if stage and stage not in GENERATION_STAGES`: a request
naming NO stage skipped it and was limited only by the total physical cap, so a
future call site that forgot its stage would have dispatched outside the
ASSESS / AUTHOR / VERIFY contract unnoticed. (Measured 2026-10-09: no live call
site does this today; this closes the hole by construction.)
"""

import pytest

from app.features.plan_generation.application import call_ledger
from app.features.plan_generation.application.dispatch_budget import (
    GENERATION_STAGES, LogicalCallContractRefused, _assert_physical_call_cap,
)


@pytest.fixture
def generation_ledger():
    call_ledger.begin("stage-contract-job", 1)
    ctx = call_ledger.current()
    ctx["physical_call_cap"] = len(GENERATION_STAGES)
    yield ctx
    call_ledger._CONTEXT.set(None)


@pytest.mark.parametrize("stage", [None, "", "clinical_interpretation", "repair_rejected_artifact_paths"])
def test_a_request_outside_the_three_calls_is_refused(generation_ledger, stage):
    with pytest.raises(LogicalCallContractRefused):
        _assert_physical_call_cap(stage)


@pytest.mark.parametrize("stage", GENERATION_STAGES)
def test_each_of_the_three_calls_is_admitted(generation_ledger, stage):
    _assert_physical_call_cap(stage)


def test_a_presentation_refresh_is_not_a_generation(generation_ledger):
    generation_ledger["refresh_id"] = "refresh-1"
    _assert_physical_call_cap("translate_plan_presentations")
