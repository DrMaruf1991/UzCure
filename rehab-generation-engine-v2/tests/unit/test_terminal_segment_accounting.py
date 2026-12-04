"""Regression for completed timings lost on early terminal returns.

Live staging job269b28fb omitted assessment53.325s, author108.711s and
repair5.891s: completion accounting only ran at the successful return.
These deterministic lifecycle checks supplement the retained live failure.
"""
import asyncio

import pytest

from app.features.plan_generation.application import spend_ledger
from app.features.plan_generation.application.candidate_pipeline import CandidatePipeline, StageCall
from app.features.plan_generation.policy.bundle import bundle_from_payload
from tests.bench.candidate import BENCH_POLICY_PAYLOAD
from tests.never_fail_support import no_authored_content


@pytest.mark.parametrize("disposition", ["TECHNICAL_FAILURE", "HOLD", "PROCEED"])
def test_completed_segments_survive_every_terminal_return(disposition):
    class TerminalPipeline(CandidatePipeline):
        async def _run(self, outcome, *args, generation_strategy=None):
            outcome.disposition = disposition
            outcome.wall_seconds = 20.0
            outcome.segment_seconds = {
                "registry_retrieval": 1.0, "llm:verify_complete_artifact": 3.0
            }
            for index, (stage, ms) in enumerate([
                ("assess_patient_context", 2000),
                ("author_grounded_rehabilitation_plan", 4000),
                ("verify_complete_artifact", 5000),
                ("repair_rejected_artifact_paths", 1000),
            ]):
                outcome.calls.append(StageCall(stage, stage, index + 1, 1, 1, 0, ms))
            return outcome

    spend_ledger.begin()
    pipeline = TerminalPipeline(
        llm=None, evidence_retriever=None, exercise_repo=None,
        policy=bundle_from_payload(BENCH_POLICY_PAYLOAD),
    )
    outcome = asyncio.run(pipeline.run(case_text="synthetic lifecycle", target_language="en"))
    assert outcome.segment_seconds["llm:assess_patient_context"] == 2
    assert outcome.segment_seconds["llm:author_grounded_rehabilitation_plan"] == 4
    assert outcome.segment_seconds["llm:repair_rejected_artifact_paths"] == 1
    # Keep verification's concurrent wall timer rather than summing its calls.
    assert outcome.segment_seconds["llm:verify_complete_artifact"] == 3
    assert outcome.segment_seconds["unattributed"] == 9
    assert sum(outcome.segment_seconds.values()) == outcome.wall_seconds
    assert no_authored_content(outcome.artifact)
