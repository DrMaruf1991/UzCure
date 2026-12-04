"""Three logical stages share at most three requests across every job attempt.

EXACTLY THREE PAID CALLS (owner, 2026-10-09; was six, then five): a request
naming no stage ("unattributed") or a retired one is refused before the wire,
and neither a fresh ledger context nor a configured cap above three gives a job
a fourth request."""

import asyncio
from types import SimpleNamespace
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from app.features.plan_generation.application import call_ledger, spend_ledger
from app.features.plan_generation.application.dispatch_budget import (
    LogicalCallContractRefused,
    PhysicalCallCapReached,
    MAX_PHYSICAL_CALLS_PER_JOB,
)
from app.features.plan_generation.infrastructure.call_recorder import RecordingLLMProvider
from app.models.plan_generation_call import PlanGenerationCall
from tests.fixture_schema import create_tables


@pytest.mark.asyncio
async def test_durable_leaf_blocks_the_sixth_after_context_reset_and_unknown_stage(
    tmp_path, monkeypatch
):
    engine = create_engine(
        "sqlite:///" + str(tmp_path / "budget.db"), connect_args={"check_same_thread": False}
    )
    create_tables(engine, PlanGenerationCall)
    sessions = sessionmaker(bind=engine)
    monkeypatch.setattr("app.db.database.SessionLocal", sessions)
    locks = []

    def owns(db, **kw):
        locks.append(kw.get("exclusive", False))
        return True

    monkeypatch.setattr(
        "app.features.plan_generation.infrastructure.job_repo.claim_is_current", owns
    )
    sent = []

    class Provider:
        async def call_with_tool(self, req):
            sent.append(req.generation_stage)
            return SimpleNamespace(tool_input={})

    leaf = RecordingLLMProvider(Provider(), record_artifacts=False)
    try:
        # The three calls, each under a fresh context; an unknown stage label and
        # a retired stage are refused, and none of it resets the durable count.
        for attempt, stage in enumerate(
            ["unattributed", "assess_patient_context", "author_grounded_rehabilitation_plan",
             "verify_complete_artifact", "repair_rejected_artifact_paths"], 1
        ):
            call_ledger.begin("one-job", attempt, physical_call_cap=99)
            spend_ledger.begin()
            if stage in ("unattributed", "repair_rejected_artifact_paths"):
                with pytest.raises(LogicalCallContractRefused):
                    await leaf.call_with_tool(SimpleNamespace(generation_stage=stage))
            else:
                await leaf.call_with_tool(SimpleNamespace(generation_stage=stage))
        call_ledger.begin("one-job", 7, physical_call_cap=99)
        with pytest.raises(PhysicalCallCapReached):
            await leaf.call_with_tool(SimpleNamespace(generation_stage="verify_complete_artifact"))
        assert len(sent) == MAX_PHYSICAL_CALLS_PER_JOB == 3
        with sessions() as db:
            assert db.query(PlanGenerationCall).count() == 3
        assert sum(locks) >= 4  # each reservation requested an exclusive claim fence
        call_ledger.begin("new-job", 1)
        await leaf.call_with_tool(SimpleNamespace(generation_stage="assess_patient_context"))
        assert len(sent) == 4  # a separately identified generation has its own budget
    finally:
        call_ledger._CONTEXT.set(None)
        engine.dispose()


def test_pending_timeout_and_manual_retry_reservations_all_count(tmp_path, monkeypatch):
    from app.features.plan_generation.jobs.worker import _prior_physical_calls

    engine = create_engine(
        "sqlite:///" + str(tmp_path / "prior.db"), connect_args={"check_same_thread": False}
    )
    from app.models.plan_generation_event import PlanGenerationEvent

    create_tables(engine, PlanGenerationCall)
    # The count starts at the job's latest wait for the AI service (none here).
    create_tables(engine, PlanGenerationEvent)
    Session = sessionmaker(bind=engine)
    with Session() as db:
        for i, state in enumerate(["pending", "timeout", "completed"]):
            db.add(
                PlanGenerationCall(
                    job_id="job", attempt_no=i + 1, stage="unattributed", outcome=state
                )
            )
        db.commit()
        assert asyncio.run(_prior_physical_calls(db, "job")) == 3
    engine.dispose()
