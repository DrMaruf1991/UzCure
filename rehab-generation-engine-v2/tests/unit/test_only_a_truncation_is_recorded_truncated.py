"""C4-5, A10: only an answer cut at its output ceiling is recorded `truncated`.

The OpenAI adapter raises ToolCallMissingError for five different faults
(openai_provider.py): the reasoning-inclusive output ceiling was exhausted
(code LLM_TRUNCATED), the response ended incomplete for another reason, the text
was not JSON, it was not an object, or no tool call came back. The call ledger
classified EVERY ToolCallMissingError as `truncated` (call_ledger._classify_exception),
so a malformed answer read as a truncation in the ledger, in the usage rows, and
in replay: ScriptedLLMProvider replays a `truncated` row as LLM_TRUNCATED, which
the owner decision OM-4 answers with a retry at a raised output ceiling, a
remedy for a different fault.

Real RecordingLLMProvider over the test database, then the replay provider over
the row it wrote.
"""

from __future__ import annotations

import asyncio

import pytest

from app.features.plan_generation.application import call_ledger, spend_ledger
from app.features.plan_generation.domain.errors import DegenerateOutputError, ToolCallMissingError
from app.features.plan_generation.infrastructure.call_recorder import RecordingLLMProvider
from app.features.plan_generation.infrastructure.replay_provider import ScriptedLLMProvider
from tests.unit.test_g0_call_ledger import _req, _rows, _schema  # noqa: F401 (autouse table)

_USAGE = {
    "input_tokens": 900,
    "output_tokens": 120,
    "estimated_cost_usd": 0.01,
    "model": "gpt-5.6-terra",
    "provider": "openai",
}


class _Raises:
    def __init__(self, error: BaseException):
        self.error = error

    async def call_with_tool(self, request):
        self.error.usage = dict(_USAGE)
        raise self.error


FAULTS = {
    "not_json": lambda: ToolCallMissingError("strict structured output was not valid JSON"),
    "not_object": lambda: ToolCallMissingError("strict structured output was not an object"),
    "incomplete_other": lambda: ToolCallMissingError("did not return completed structured output"),
    "no_tool_call": lambda: ToolCallMissingError("response did not contain expected tool_call"),
}


def _record(job_id: str, error: BaseException) -> dict:
    spend_ledger.begin()
    call_ledger.begin(job_id, 1)
    with pytest.raises(type(error)):
        asyncio.run(RecordingLLMProvider(_Raises(error)).call_with_tool(_req()))
    (row,) = _rows(job_id)
    return row


@pytest.mark.parametrize("fault", sorted(FAULTS))
def test_a_malformed_answer_is_not_a_truncation(fault):
    row = _record(f"malformed-{fault}", FAULTS[fault]())
    assert row["outcome"] != "truncated", row["outcome"]
    assert row["outcome"] == "invalid_output"
    assert row["input_tokens"] == 900, "the billed usage travels with the row"


@pytest.mark.parametrize("fault", sorted(FAULTS))
def test_its_replay_is_not_a_truncation_either(fault):
    row = _record(f"malformed-replay-{fault}", FAULTS[fault]())
    replay = ScriptedLLMProvider([{**row, "stage": "assess_patient_context"}])
    with pytest.raises(ToolCallMissingError) as caught:
        asyncio.run(replay.call_with_tool(_req()))
    assert getattr(caught.value, "code", "") == "TOOL_CALL_MISSING"
    assert not isinstance(caught.value, DegenerateOutputError)


def test_a_ceiling_exhaustion_stays_truncated_and_replays_as_one():
    row = _record("truncated-ceiling", ToolCallMissingError("ceiling", code="LLM_TRUNCATED"))
    assert row["outcome"] == "truncated"
    replay = ScriptedLLMProvider([{**row, "stage": "assess_patient_context"}])
    with pytest.raises(ToolCallMissingError) as caught:
        asyncio.run(replay.call_with_tool(_req()))
    assert caught.value.code == "LLM_TRUNCATED"


def test_a_degenerate_stream_stays_degenerate():
    row = _record("degenerate-stream", DegenerateOutputError("whitespace run"))
    assert row["outcome"] == "degenerate"


def test_the_outcome_fits_its_column():
    from app.models.plan_generation_call import PlanGenerationCall

    assert len("invalid_output") <= PlanGenerationCall.__table__.c.outcome.type.length
