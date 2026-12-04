"""Identical instructions in different phases are distinct clinical questions."""
import json

import pytest

from app.features.plan_generation.application.candidate_budget import CaseSignal
from tests.unit.test_candidate_three_stage_pipeline import _pipeline
from tests.unit.test_candidate_verification_capacity import CapacityProvider


@pytest.mark.asyncio
async def test_identical_exercise_in_distinct_phases_preserves_both_verifier_questions():
    provider = CapacityProvider()
    claims = [{"claim_path": f"phases.{i}.exercises.0", "text": "Same dose and exercise",
               "server_leaf": True, "provenance": {"channel": "DERIVED_STRUCTURE"}} for i in range(2)]
    await _pipeline(provider)._verify(statements=claims, assessment={}, pack=[], target_language="en",
                                     signal=CaseSignal(claim_count=2),
                                     plan={"phases": [{"duration": "Week 1"}, {"duration": "Week 8"}]})
    submitted = json.loads(provider.requests[0].user_message)["claims"]
    assert {claim["claim_path"] for claim in submitted} == {claim["claim_path"] for claim in claims}


@pytest.mark.asyncio
async def test_different_attached_source_support_is_not_deduplicated():
    provider = CapacityProvider()
    claims = [{"claim_path": f"statements.{i}", "text": "Same wording",
               "support": [{"source_id": str(i)}], "provenance": {"channel": "DERIVED_STRUCTURE"}} for i in range(2)]
    await _pipeline(provider)._verify(statements=claims, assessment={}, pack=[], target_language="en",
                                     signal=CaseSignal(claim_count=2))
    assert len(json.loads(provider.requests[0].user_message)["claims"]) == 2


@pytest.mark.asyncio
async def test_identical_generic_prose_with_identical_support_still_shares_a_verdict():
    provider = CapacityProvider()
    claims = [{"claim_path": f"statements.{i}", "text": "Same wording",
               "support": [{"source_id": "same"}], "provenance": {"channel": "DERIVED_STRUCTURE"}} for i in range(2)]
    verdicts, _ = await _pipeline(provider)._verify(statements=claims, assessment={}, pack=[], target_language="en",
                                                    signal=CaseSignal(claim_count=2))
    assert len(json.loads(provider.requests[0].user_message)["claims"]) == 1
    assert {row["claim_path"] for row in verdicts} == {row["claim_path"] for row in claims}
