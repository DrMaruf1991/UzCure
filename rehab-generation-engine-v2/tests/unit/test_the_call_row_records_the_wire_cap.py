"""The call ledger records the output cap that went on the wire, and a bounded facts list.

The insert wrote `max_output_tokens` from the request's VISIBLE need; the
OpenAI adapter then sized a reasoning-inclusive ceiling from it and sent that.
An LLM_TRUNCATED row therefore showed a cap the provider never applied
(staging: 12,845 recorded, 18,350 sent), and its partial text was dropped, so
the runaway could only be sized from the retry. Now the observation carries
the wire cap, the finalise writes it to the column (the need stays in
request_json), a truncation keeps its partial text in the encrypted row, and
the assess schema bounds `facts` at 150 (largest completed real count 107).
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, replace
from typing import Any

import pytest

from app.features.plan_generation.application import call_ledger, spend_ledger
from app.features.plan_generation.application.assessment_source_contract import assessment_schema
from app.features.plan_generation.domain.errors import ToolCallMissingError
from app.features.plan_generation.infrastructure.call_recorder import RecordingLLMProvider
from app.features.plan_generation.infrastructure.openai_provider import (
    OpenAILLMProvider,
    _to_openai_strict_schema,
)
from app.features.plan_generation.infrastructure.provider_observation import (
    VERSION,
    sanitize_observation,
)
from tests.features.plan_generation.infrastructure.test_openai_responses_structured import (
    _Client,
    _incomplete_response,
    _request,
    _response,
)
from tests._reference_rows import ledgers_open_for_claimed_jobs
from tests.fixture_schema import create_tables


@dataclass(frozen=True)
class _Req:
    system: list
    user_message: str
    tool_schema: dict
    tool_name: str
    max_output_tokens: int = 12845
    thinking_effort: str | None = "low"
    routing_tier: str | None = "economy"
    deadline_s: float | None = 120.0
    generation_stage: str | None = "assess_patient_context"
    complexity_class: str | None = "complex"


class _Resp:
    tool_input = {"ok": True}
    input_tokens = 1000
    output_tokens = 200
    cache_read_tokens = 0
    reasoning_tokens = 50
    latency_ms = 10
    estimated_cost_usd = 0.01
    model = "gpt-5.6-luna"
    provider = "openai"
    provider_observation = {
        "version": VERSION,
        "sdk_status": "returned",
        "wire_max_output_tokens": 18350,
    }


class _Provider:
    async def call_with_tool(self, request: Any) -> Any:
        return _Resp()


@pytest.fixture(autouse=True)
def _schema(monkeypatch):
    from app.db.database import engine
    from app.features.plan_generation.infrastructure import job_repo
    from app.models.plan_generation_call import PlanGenerationCall

    create_tables(engine, [PlanGenerationCall.__table__])
    monkeypatch.setattr(job_repo, "claim_is_current", lambda db, **kw: True)
    with ledgers_open_for_claimed_jobs(monkeypatch):
        yield
    call_ledger._CONTEXT.set(None)


def _row(job_id: str):
    from app.db.database import SessionLocal
    from app.models.plan_generation_call import PlanGenerationCall

    db = SessionLocal()
    try:
        return db.query(PlanGenerationCall).filter(PlanGenerationCall.job_id == job_id).one()
    finally:
        db.close()


def test_the_column_records_the_wire_cap_and_the_request_keeps_the_visible_need():
    job_id = "wire-cap-000000000000000000000001"
    spend_ledger.begin()
    call_ledger.begin(job_id, 1)
    req = _Req(system=[], user_message="CASE", tool_schema={"type": "object"}, tool_name="t")
    asyncio.run(RecordingLLMProvider(_Provider()).call_with_tool(req))
    row = _row(job_id)
    assert row.outcome == "completed"
    assert row.max_output_tokens == 18350, "the cap the provider applied"
    assert row.request_json["max_output_tokens"] == 12845, "the need the request stated"
    assert row.provider_observation_json["wire_max_output_tokens"] == 18350


def test_the_observation_carries_the_cap_only_when_it_is_a_positive_int():
    assert sanitize_observation({"version": VERSION, "wire_max_output_tokens": 18350})[
        "wire_max_output_tokens"
    ] == 18350
    assert sanitize_observation({"version": VERSION, "wire_max_output_tokens": "big"})[
        "wire_max_output_tokens"
    ] is None
    assert sanitize_observation({"version": VERSION})["wire_max_output_tokens"] is None


@pytest.mark.asyncio
async def test_the_openai_adapter_reports_the_cap_it_sent():
    client = _Client(_response({"required_value": "ok"}))
    request = replace(_request(), max_output_tokens=8192)
    result = await OpenAILLMProvider(client=client, api_key="test").call_with_tool(request)
    sent = client.responses.kwargs["max_output_tokens"]
    assert result.provider_observation["wire_max_output_tokens"] == sent
    assert sent > request.max_output_tokens, "the wire cap is reasoning-inclusive"


def test_a_truncated_answer_keeps_its_partial_text_in_the_ledger_row():
    response = _incomplete_response()
    response.output_text = '{"facts": [{"category": "medication", "value": "metf'
    provider = RecordingLLMProvider(OpenAILLMProvider(client=_Client(response), api_key="test"))
    job_id = "wire-cap-000000000000000000000002"
    spend_ledger.begin()
    call_ledger.begin(job_id, 1)
    # One of the three generation calls: the recorder refuses any other stage
    # (the shared fixture's legacy "clinical_interpretation") before the wire.
    with pytest.raises(ToolCallMissingError) as exc:
        asyncio.run(provider.call_with_tool(replace(_request(), generation_stage="assess_patient_context")))
    assert exc.value.response_artifact["truncated"] is True
    assert exc.value.response_artifact["partial_output_text"] == response.output_text
    row = _row(job_id)
    assert row.outcome == "truncated"
    assert row.response_json["partial_output_text"] == response.output_text
    assert row.max_output_tokens == row.provider_observation_json["wire_max_output_tokens"]


def test_the_facts_list_is_bounded_on_the_wire():
    schema = assessment_schema(["case_history"])
    assert schema["properties"]["facts"]["maxItems"] == 150
    strict = _to_openai_strict_schema(schema)
    assert strict["properties"]["facts"]["maxItems"] == 150
