"""The in-memory dispatch precheck admits the stages of THIS job's strategy, no other.

Staging 2026-10-16, four single_llm jobs (1f81d41c, a9e657b4, b2cd2ad4, b1f8690a):
every one stopped in under 4 s with LOGICAL_CALL_CONTRACT_REFUSED and 0 physical
calls. The durable recording leaf (call_recorder._assert_three_call_contract)
reads the job's strategy; the in-memory precheck (dispatch_budget
_assert_physical_call_cap) was a second copy of the same invariant that still
named the three-stage tuple, so the one request of the experiment arm was refused
before the leaf was ever asked. The ledger now carries the job's stage contract
and the precheck reads it; a ledger opened without one is the production contract.
"""

import pytest

from app.features.plan_generation.application import call_ledger
from app.features.plan_generation.application.dispatch_budget import (
    GENERATION_STAGES, LogicalCallContractRefused, _assert_physical_call_cap,
)
from app.features.plan_generation.application.generation_strategy import (
    SINGLE_LLM, SINGLE_REQUEST_STAGE, THREE_STAGE, VERIFY_STAGE, contract_for, stages_for,
)


@pytest.fixture
def ledger():
    def _open(strategy):
        contract = contract_for(strategy)
        call_ledger.begin("strategy-precheck-job", 1, physical_call_cap=contract.physical_call_cap,
                          generation_stages=contract.stages)
        return call_ledger.current()
    yield _open
    call_ledger._CONTEXT.set(None)


def test_a_single_llm_ledger_admits_its_one_request_and_the_shared_verification(ledger):
    ledger(SINGLE_LLM)
    _assert_physical_call_cap(SINGLE_REQUEST_STAGE)
    _assert_physical_call_cap(VERIFY_STAGE)


@pytest.mark.parametrize("stage", ["assess_patient_context", "author_grounded_rehabilitation_plan", "", None])
def test_a_single_llm_ledger_refuses_the_three_stage_requests(ledger, stage):
    ledger(SINGLE_LLM)
    with pytest.raises(LogicalCallContractRefused):
        _assert_physical_call_cap(stage)


@pytest.mark.parametrize("stage", GENERATION_STAGES)
def test_a_three_stage_ledger_is_unchanged(ledger, stage):
    ledger(THREE_STAGE)
    _assert_physical_call_cap(stage)


def test_a_three_stage_ledger_refuses_the_single_request(ledger):
    ledger(THREE_STAGE)
    with pytest.raises(LogicalCallContractRefused):
        _assert_physical_call_cap(SINGLE_REQUEST_STAGE)


def test_a_ledger_opened_without_a_contract_is_the_production_contract():
    call_ledger.begin("legacy-ledger-job", 1, physical_call_cap=len(GENERATION_STAGES))
    try:
        for stage in GENERATION_STAGES:
            _assert_physical_call_cap(stage)
        with pytest.raises(LogicalCallContractRefused):
            _assert_physical_call_cap(SINGLE_REQUEST_STAGE)
    finally:
        call_ledger._CONTEXT.set(None)


def test_the_precheck_and_the_leaf_name_the_same_stages():
    assert stages_for(THREE_STAGE) == GENERATION_STAGES
    assert stages_for(SINGLE_LLM) == (SINGLE_REQUEST_STAGE, VERIFY_STAGE)
