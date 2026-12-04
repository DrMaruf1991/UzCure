"""Three logical stages share at most six requests across every job attempt."""

import asyncio
from types import SimpleNamespace
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from app.features.plan_generation.application import call_ledger, spend_ledger
from app.features.plan_generation.application.dispatch_budget import (
    PhysicalCallCapReached,
    MAX_PHYSICAL_CALLS_PER_JOB,
)
from app.features.plan_generation.infrastructure.call_recorder import RecordingLLMProvider
from app.models.plan_generation_call import PlanGenerationCall


@pytest.mark.asyncio
async def test_durable_leaf_blocks_seventh_after_context_reset_and_unknown_stage(
    tmp_path, monkeypatch
):
    engine = create_engine(
        "sqlite:///" + str(tmp_path / "budget.db"), connect_args={"check_same_thread": False}
    )
    PlanGenerationCall.__table__.create(engine)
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
        for attempt, stage in enumerate(
            ["unattributed", "assess_patient_context", "author_grounded_rehabilitation_plan",
             "verify_complete_artifact", "repair_rejected_artifact_paths",
             "recheck_repaired_artifact_paths"], 1
        ):
            call_ledger.begin("one-job", attempt, physical_call_cap=99)
            spend_ledger.begin()
            await leaf.call_with_tool(SimpleNamespace(generation_stage=stage))
        call_ledger.begin("one-job", 7, physical_call_cap=99)
        with pytest.raises(PhysicalCallCapReached):
            await leaf.call_with_tool(SimpleNamespace(generation_stage="verify_complete_artifact"))
        assert len(sent) == MAX_PHYSICAL_CALLS_PER_JOB == 6
        with sessions() as db:
            assert db.query(PlanGenerationCall).count() == 6
        assert sum(locks) >= 7  # each reservation requested an exclusive claim fence
        call_ledger.begin("new-job", 1)
        await leaf.call_with_tool(SimpleNamespace(generation_stage="assess_patient_context"))
        assert len(sent) == 7  # a separately identified generation has its own budget
    finally:
        call_ledger._CONTEXT.set(None)
        engine.dispose()


def test_pending_timeout_and_manual_retry_reservations_all_count(tmp_path, monkeypatch):
    from app.features.plan_generation.jobs.worker import _prior_physical_calls

    engine = create_engine(
        "sqlite:///" + str(tmp_path / "prior.db"), connect_args={"check_same_thread": False}
    )
    PlanGenerationCall.__table__.create(engine)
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
