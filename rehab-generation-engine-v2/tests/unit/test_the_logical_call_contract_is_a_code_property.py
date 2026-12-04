"""The logical-call contract is enforced by the code that reserves every request
(owner decision X-SM, ledger/decisions.md 2026-10-04).

Three logical calls -- assess, author, verify. It was a documented property:
nothing refused a recheck that followed no repair, or a repair that followed no
verification. The recording leaf now refuses both before a ledger row exists and
before anything leaves the process. EXACTLY THREE PAID CALLS (owner,
2026-10-09; was X-SM's five): the repair, the recheck and a generation-scope
presentation request are refused whatever came before them, and a fourth
request of one of the three stages is refused at the cap.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.features.plan_generation.application import call_ledger, spend_ledger
from app.features.plan_generation.application.dispatch_budget import (
    MAX_PHYSICAL_CALLS_PER_JOB,
    PhysicalCallCapReached,
)
from app.features.plan_generation.infrastructure.call_recorder import RecordingLLMProvider
from app.models.plan_generation_call import PlanGenerationCall
from tests.fixture_schema import create_tables

A = "assess_patient_context"
W = "author_grounded_rehabilitation_plan"
V = "verify_complete_artifact"
R = "repair_rejected_artifact_paths"
Q = "recheck_repaired_artifact_paths"


@pytest.fixture
def leaf(tmp_path, monkeypatch):
    engine = create_engine(
        "sqlite:///" + str(tmp_path / "contract.db"), connect_args={"check_same_thread": False}
    )
    create_tables(engine, PlanGenerationCall)
    sessions = sessionmaker(bind=engine)
    monkeypatch.setattr("app.db.database.SessionLocal", sessions)
    monkeypatch.setattr(
        "app.features.plan_generation.infrastructure.job_repo.claim_is_current",
        lambda db, **kw: True,
    )
    sent: list[str] = []

    class Provider:
        async def call_with_tool(self, req):
            sent.append(req.generation_stage)
            return SimpleNamespace(tool_input={})

    provider = RecordingLLMProvider(Provider(), record_artifacts=False)
    try:
        yield SimpleNamespace(provider=provider, sent=sent, sessions=sessions)
    finally:
        call_ledger._CONTEXT.set(None)
        engine.dispose()


async def _call(leaf, stage):
    await leaf.provider.call_with_tool(SimpleNamespace(generation_stage=stage))


def test_the_job_cap_is_three_physical_requests():
    assert MAX_PHYSICAL_CALLS_PER_JOB == 3


async def test_a_generation_never_reserves_a_presentation_request(leaf):
    """Was: presentations require clinical verification and their slots stay
    dedicated. A generation derives its presentations from its three calls; a
    presentation request belongs only to a doctor's edit (refresh_id), so inside
    a generation it is refused before and after verification alike."""
    from app.features.plan_generation.application.dispatch_budget import LogicalCallContractRefused

    call_ledger.begin("presentation-job", 1)
    spend_ledger.begin()
    translate, verify = "translate_plan_presentations", "verify_plan_presentations"
    with pytest.raises(LogicalCallContractRefused):
        await _call(leaf, translate)
    for stage in (A, W, V):
        await _call(leaf, stage)
    for stage in (translate, verify, R, Q):
        with pytest.raises(LogicalCallContractRefused):
            await _call(leaf, stage)
    with pytest.raises(PhysicalCallCapReached):
        await _call(leaf, V)
    assert leaf.sent == [A, W, V]
    with leaf.sessions() as db:
        assert [row.stage for row in db.query(PlanGenerationCall).order_by(PlanGenerationCall.id)] == [A, W, V]


async def test_a_recheck_with_no_repair_is_refused_before_the_network(leaf):
    from app.features.plan_generation.application.dispatch_budget import (
        LogicalCallContractRefused,
    )

    call_ledger.begin("contract-job", 1)
    spend_ledger.begin()
    for stage in (A, W, V):
        await _call(leaf, stage)
    with pytest.raises(LogicalCallContractRefused):
        await _call(leaf, Q)
    assert leaf.sent == [A, W, V], "a recheck that verifies no repair reached the provider"
    with leaf.sessions() as db:
        assert db.query(PlanGenerationCall).filter_by(stage=Q).count() == 0


async def test_a_repair_with_no_completed_verification_is_refused(leaf):
    from app.features.plan_generation.application.dispatch_budget import (
        LogicalCallContractRefused,
    )

    call_ledger.begin("repair-job", 1)
    spend_ledger.begin()
    await _call(leaf, A)
    await _call(leaf, W)
    with pytest.raises(LogicalCallContractRefused):
        await _call(leaf, R)
    assert leaf.sent == [A, W]


async def test_the_full_contract_fits_and_nothing_beyond_it_does(leaf):
    from app.features.plan_generation.application.dispatch_budget import LogicalCallContractRefused

    call_ledger.begin("full-job", 1)
    spend_ledger.begin()
    for stage in (A, W, V):
        await _call(leaf, stage)
    for stage in (R, Q):
        with pytest.raises(LogicalCallContractRefused):
            await _call(leaf, stage)
    with pytest.raises(PhysicalCallCapReached):
        await _call(leaf, V)
    assert leaf.sent == [A, W, V]


def test_the_refusal_is_not_a_physical_call_and_not_transient():
    from app.features.plan_generation.application.dispatch_budget import (
        LogicalCallContractRefused,
    )
    from app.services.generation_episode import FAILURE_TRANSIENT, class_for_code

    assert LogicalCallContractRefused.physical_call is False
    assert class_for_code(LogicalCallContractRefused.code) != FAILURE_TRANSIENT
