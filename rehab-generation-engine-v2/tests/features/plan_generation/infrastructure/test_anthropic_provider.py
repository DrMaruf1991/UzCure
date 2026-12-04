"""The Claude adapter honours the same LLMProvider contract as the OpenAI one.

Owner decision 2026-10-12: a registered, tier-aware Claude adapter, ASSESS and
VERIFY on claude-sonnet-5-5, AUTHOR on claude-opus-5-5, strict structured
output, primary only. Every test here runs against a stubbed client
(anthropic_stream_fakes); nothing touches the network.
"""

from __future__ import annotations

import asyncio
import json

import pytest

from app.features.plan_generation.application import context_estimator as _ce
from app.features.plan_generation.application.ports import LLMRequest
from app.features.plan_generation.domain.errors import DegenerateOutputError, ToolCallMissingError
from app.features.plan_generation.infrastructure import anthropic_provider as ap
from app.features.plan_generation.infrastructure.anthropic_provider import AnthropicLLMProvider
from tests.features.plan_generation.infrastructure.anthropic_stream_fakes import (
    FakeAnthropicClient,
    FakeMessageStream,
    message_events,
    status_error,
)

SCHEMA = {
    "type": "object",
    "properties": {
        "summary": {"type": "string", "minLength": 1, "maxLength": 400},
        "items": {"type": "array", "items": {"type": "string"}, "minItems": 1, "maxItems": 3},
        "note": {"type": "string", "default": ""},
    },
    "required": ["summary", "items"],
}


def _request(stage="assess_patient_context", tier="economy", effort="low", **extra) -> LLMRequest:
    return LLMRequest(
        system=[
            {"type": "text", "text": "invariant instructions"},
            {"type": "text", "text": "invariant policy"},
            {"type": "text", "text": "per-case pool", "static": False},
        ],
        user_message="complete case",
        tool_schema=SCHEMA,
        tool_name=stage,
        max_output_tokens=4096,
        thinking_effort=effort,
        routing_tier=tier,
        deadline_s=100.0,
        generation_stage=stage,
        complexity_class="moderate",
        **extra,
    )


def _provider(client) -> AnthropicLLMProvider:
    return AnthropicLLMProvider(client=client, api_key="fixture-key", timeout_seconds=200)


ANSWER = {"summary": "ok", "items": ["a"]}


def test_assess_maps_to_sonnet_with_strict_json_schema_effort_and_cache_breakpoint():
    client = FakeAnthropicClient(
        message_events(json.dumps(ANSWER), input_tokens=3000, output_tokens=900,
                       cache_read=1000, cache_write=500, thinking_tokens=120)
    )
    result = asyncio.run(_provider(client).call_with_tool(_request()))

    sent = client.messages.calls[0]
    assert sent["model"] == "claude-sonnet-5-5"
    assert sent["thinking"] == {"type": "adaptive"}
    assert sent["output_config"]["effort"] == "low"
    fmt = sent["output_config"]["format"]
    assert fmt["type"] == "json_schema"
    wire = fmt["schema"]
    assert wire["additionalProperties"] is False
    # The optional string is sent required-with-null (null = omitted, removed by the decode).
    assert wire["required"] == ["summary", "items", "note"]
    assert wire["properties"]["note"]["type"] == ["string", "null"]
    for keyword in ("minLength", "maxLength"):
        assert keyword not in wire["properties"]["summary"], keyword
    assert "maxItems" not in wire["properties"]["items"]
    assert wire["properties"]["items"]["minItems"] == 1, "minItems 1 is enforced by the grammar"
    assert "default" not in wire["properties"]["note"]
    assert "maxLength=400" in wire["properties"]["summary"]["description"]
    # One breakpoint, on the last block of the leading static run.
    assert sent["system"] == [
        {"type": "text", "text": "invariant instructions"},
        {"type": "text", "text": "invariant policy", "cache_control": {"type": "ephemeral"}},
        {"type": "text", "text": "per-case pool"},
    ]
    assert sent["messages"] == [{"role": "user", "content": "complete case"}]
    assert sent["timeout"] == 100.0
    assert sent["max_tokens"] == _ce.output_ceiling_for(
        4096, "assess_patient_context", "claude-sonnet-5-5",
        wire_cap=_ce.limits_for("claude-sonnet-5-5").max_output, reasoning_effort="low",
    )
    assert "tools" not in sent and "tool_choice" not in sent

    assert result.tool_input == ANSWER
    assert result.provider == "anthropic"
    assert result.model == "claude-sonnet-5-5"
    # Ledger convention (as OpenAI): input is the whole prompt, cache included.
    assert result.input_tokens == 3000 + 1000 + 500
    assert result.cache_read_tokens == 1000
    assert result.cache_creation_tokens == 500
    assert result.output_tokens == 900
    assert result.reasoning_tokens == 120
    expected = (3000 * 2.0 + 1000 * 0.10 + 500 * 2.50 + 900 * 10.0) / 1_000_000
    assert result.estimated_cost_usd == pytest.approx(expected)
    obs = result.provider_observation
    assert obs["wire_max_output_tokens"] == sent["max_tokens"]
    assert obs["cache_write_tokens"] == 500
    assert obs["provider_request_id"] == "req_fixture_1"
    assert obs["stream_end"] == "completed"
    assert client.messages.streams[0].closed


@pytest.mark.parametrize("tier", ["economy", "balanced", "frontier", None])
def test_author_runs_on_opus_whatever_its_tier(tier):
    client = FakeAnthropicClient(message_events(json.dumps(ANSWER), model="claude-opus-5-5"))
    result = asyncio.run(
        _provider(client).call_with_tool(
            _request("author_grounded_rehabilitation_plan", tier=tier, effort="high")
        )
    )
    assert client.messages.calls[0]["model"] == "claude-opus-5-5"
    assert client.messages.calls[0]["output_config"]["effort"] == "high"
    assert result.model == "claude-opus-5-5"


def test_verify_runs_on_sonnet_and_its_compact_verdict_wire_is_decoded():
    schema = {
        "type": "object",
        "properties": {
            "verdicts": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {"claim_path": {"type": "string"}, "verdict": {"type": "string"}},
                    "required": ["claim_path", "verdict"],
                    "additionalProperties": False,
                },
            }
        },
        "required": ["verdicts"],
        "additionalProperties": False,
    }
    req = LLMRequest(
        system=[{"type": "text", "text": "verify"}], user_message="claims", tool_schema=schema,
        tool_name="verify_complete_artifact", max_output_tokens=2048, thinking_effort="medium",
        routing_tier="balanced", deadline_s=60.0, generation_stage="verify_complete_artifact",
    )
    client = FakeAnthropicClient(message_events(json.dumps({"verdicts": [{"p": "plan.x", "v": "SUPPORTED"}]})))
    result = asyncio.run(_provider(client).call_with_tool(req))
    sent = client.messages.calls[0]
    assert sent["model"] == "claude-sonnet-5-5"
    item = sent["output_config"]["format"]["schema"]["properties"]["verdicts"]["items"]
    assert set(item["properties"]) == {"p", "v"}
    assert result.tool_input == {"verdicts": [{"claim_path": "plan.x", "verdict": "SUPPORTED"}]}


def test_max_tokens_is_a_typed_truncation_with_its_bill_and_no_restart():
    client = FakeAnthropicClient(
        message_events('{"summary": "par', stop_reason="max_tokens", output_tokens=8000)
    )
    with pytest.raises(ToolCallMissingError) as caught:
        asyncio.run(_provider(client).call_with_tool(_request()))
    err = caught.value
    assert err.code == "LLM_TRUNCATED"
    assert "exhausted" in str(err) and "ceiling" in str(err)
    assert err.usage["output_tokens"] == 8000 and err.usage["provider"] == "anthropic"
    assert err.output_ceiling == client.messages.calls[0]["max_tokens"]
    assert err.model_output_limit == 128_000
    assert len(client.messages.calls) == 1


def test_a_refusal_is_a_typed_missing_answer_carrying_its_category_and_bill():
    client = FakeAnthropicClient(
        message_events("", stop_reason="refusal", refusal_category="cyber", output_tokens=12)
    )
    with pytest.raises(ToolCallMissingError, match="refusal") as caught:
        asyncio.run(_provider(client).call_with_tool(_request()))
    assert "cyber" in str(caught.value)
    assert caught.value.code == "TOOL_CALL_MISSING"
    assert caught.value.usage["output_tokens"] == 12


def test_a_whitespace_runaway_is_aborted_and_the_stream_closed():
    client = FakeAnthropicClient(message_events("{" + " " * 5000, chunk=256))
    with pytest.raises(DegenerateOutputError):
        asyncio.run(_provider(client).call_with_tool(_request()))
    assert client.messages.streams[0].closed


def test_a_stream_without_message_stop_is_a_connection_error():
    import anthropic

    client = FakeAnthropicClient(message_events(json.dumps(ANSWER), stop=False))
    with pytest.raises(anthropic.APIConnectionError):
        asyncio.run(_provider(client).call_with_tool(_request()))
    assert client.messages.streams[0].closed


def test_the_request_deadline_is_honoured_and_raised_as_timeout_error():
    class Stalled(FakeMessageStream):
        async def __anext__(self):
            await asyncio.sleep(5)

    client = FakeAnthropicClient(Stalled([]))
    provider = AnthropicLLMProvider(client=client, api_key="fixture-key", timeout_seconds=0.2)
    with pytest.raises(TimeoutError) as caught:
        asyncio.run(provider.call_with_tool(_request()))
    assert caught.value.effective_deadline_s == pytest.approx(0.2)
    assert caught.value.deadline_ceiling_reached is True


def test_an_unknown_effort_is_refused_before_any_dispatch():
    client = FakeAnthropicClient(message_events(json.dumps(ANSWER)))
    with pytest.raises(ValueError):
        asyncio.run(_provider(client).call_with_tool(_request(effort="extreme")))
    assert client.messages.calls == []


@pytest.mark.parametrize(
    "error, kind, code",
    [
        (lambda: status_error("AuthenticationError", 401, "invalid x-api-key"),
         "ACCOUNT_UNAVAILABLE", "PROVIDER_AUTH_FAILURE"),
        (lambda: status_error("PermissionDeniedError", 403, "permission denied"),
         "ACCOUNT_UNAVAILABLE", "PROVIDER_AUTH_FAILURE"),
        (lambda: status_error("BadRequestError", 400, "Your credit balance is too low to access the API"),
         "ACCOUNT_UNAVAILABLE", "PROVIDER_QUOTA_EXHAUSTED"),
        (lambda: status_error("NotFoundError", 404, "model: claude-sonnet-5-5 not found"),
         "CAPABILITY_UNAVAILABLE", None),
        (lambda: status_error("RateLimitError", 429, "rate_limit_error", headers={"retry-after": "17", "request-id": "req_429"}),
         "TRANSIENT_UNAVAILABLE", "PROVIDER_RATE_LIMIT"),
        (lambda: status_error("OverloadedError", 529, "overloaded_error"),
         "TRANSIENT_UNAVAILABLE", "PROVIDER_5XX"),
    ],
)
def test_sdk_errors_reach_the_worker_as_the_same_typed_failures(error, kind, code):
    """The adapter lets the SDK's typed errors through, as the OpenAI adapter
    does; the shared classifier and the worker map them to the same codes."""
    from app.features.plan_generation.jobs.worker import _classify_provider_cause
    from app.services.llm_error_classifier import classify_provider_failure

    exc = error()
    client = FakeAnthropicClient(exc)
    with pytest.raises(type(exc)) as caught:
        asyncio.run(_provider(client).call_with_tool(_request()))
    assert classify_provider_failure(caught.value).kind.name == kind
    if code is not None:
        assert _classify_provider_cause(caught.value)[0] == code
    assert caught.value.provider_observation["sdk_status"] == "raised"
    if exc.status_code == 429:
        from app.features.plan_generation.infrastructure.rate_limit_retry_provider import (
            retry_after_seconds,
        )

        assert retry_after_seconds(caught.value) == 17.0
        assert caught.value.provider_observation["provider_request_id"] == "req_429"


@pytest.fixture
def contracts_that_fit(monkeypatch):
    """The model checks below are about the key and the models; the stage-contract fit check that
    runs first is pinned separately (test_preflight_refuses_the_real_contracts_that_do_not_fit)."""
    monkeypatch.setattr(ap, "stage_contract_problems", lambda: {})


def test_preflight_checks_every_routed_model_and_buys_nothing(contracts_that_fit):
    client = FakeAnthropicClient()
    result = asyncio.run(_provider(client).preflight())
    assert result["ok"] is True, result
    assert set(client.models.retrieved) == {"claude-sonnet-5-5", "claude-opus-5-5"}
    assert client.messages.calls == []


def test_preflight_names_the_real_contracts_served_schema_guided():
    """MEASURED 2026-10-12 and again 2026-10-16 (req_011Cg64R3FKfbe1PBRRKidBy): Claude refuses the
    ASSESS and AUTHOR grammars. Since the schema-guided mode they are served without the grammar
    and the preflight states so; it no longer fails the vendor closed."""
    client = FakeAnthropicClient()
    result = asyncio.run(_provider(client).preflight())
    assert result["ok"] is True, result
    assert result["schema_guided_json_stages"] == ["assess_patient_context", "author_grounded_rehabilitation_plan", "verify_complete_artifact", "verify_complete_artifact:numeric"],         "verify's union discriminator cannot ride the grammar (2026-10-17): both verify shapes are stated schema-guided at boot"
    assert "schema_guided_json" in result["message"]
    assert set(client.models.retrieved) == {"claude-sonnet-5-5", "claude-opus-5-5"}
    assert client.messages.calls == []


def _guided(monkeypatch):
    monkeypatch.setattr(ap, "claude_wire_problems", lambda wire: ["grammar_properties=108>=80"])


def test_a_contract_the_grammar_cannot_take_is_sent_schema_guided_and_graded(monkeypatch):
    _guided(monkeypatch)
    client = FakeAnthropicClient(message_events(json.dumps(ANSWER)))
    result = asyncio.run(_provider(client).call_with_tool(_request()))
    sent = client.messages.calls[0]
    assert "format" not in sent["output_config"], "no grammar on the wire"
    assert sent["output_config"]["effort"] == "low"
    assert sent["thinking"] == {"type": "adaptive"}
    texts = [block["text"] for block in sent["system"]]
    guidance = [t for t in texts if t.startswith("OUTPUT CONTRACT.")]
    assert len(guidance) == 1 and json.dumps(SCHEMA, sort_keys=True, separators=(",", ":")) in guidance[0]
    # The contract sits after the static run and before the per-case pool, and carries the breakpoint.
    assert texts.index(guidance[0]) == 2 and texts[3] == "per-case pool"
    assert sent["system"][2].get("cache_control") == {"type": "ephemeral"}
    assert sum("cache_control" in block for block in sent["system"]) == 1
    assert result.tool_input == ANSWER
    assert result.provider_observation["output_mode"] == "schema_guided_json"
    assert result.provider_observation["contract_grade"] == "conforming"


def test_a_schema_guided_answer_in_a_code_fence_is_still_graded(monkeypatch):
    _guided(monkeypatch)
    client = FakeAnthropicClient(message_events("```json\n" + json.dumps(ANSWER) + "\n```"))
    result = asyncio.run(_provider(client).call_with_tool(_request()))
    assert result.tool_input == ANSWER


def test_a_schema_guided_answer_that_breaks_the_contract_is_a_technical_stop_with_its_bill(monkeypatch):
    _guided(monkeypatch)
    client = FakeAnthropicClient(message_events(json.dumps({"summary": "ok", "items": [], "extra": 1}), output_tokens=77))
    with pytest.raises(ToolCallMissingError) as raised:
        asyncio.run(_provider(client).call_with_tool(_request()))
    assert raised.value.code == "LLM_CONTRACT_VIOLATION"
    assert raised.value.usage["output_tokens"] == 77
    violations = raised.value.response_artifact["contract_violations"]
    assert any("items" in v for v in violations) and any("extra" in v for v in violations)
    assert len(client.messages.calls) == 1, "never retried by the adapter"


def test_a_contract_the_grammar_takes_keeps_the_grammar():
    client = FakeAnthropicClient(message_events(json.dumps(ANSWER)))
    result = asyncio.run(_provider(client).call_with_tool(_request()))
    assert client.messages.calls[0]["output_config"]["format"]["type"] == "json_schema"
    assert result.provider_observation["output_mode"] == "strict_grammar"


@pytest.mark.parametrize(
    "error, error_type",
    [
        (lambda: status_error("NotFoundError", 404, "not found"), "model_not_found"),
        (lambda: status_error("AuthenticationError", 401, "invalid x-api-key"), "auth"),
    ],
)
def test_a_deterministic_preflight_failure_blocks_boot(error, error_type, contracts_that_fit):
    client = FakeAnthropicClient(model_errors={"claude-opus-5-5": error()})
    result = asyncio.run(_provider(client).preflight())
    assert result["ok"] is False and result["transient"] is False
    assert result["error_type"] == error_type


def test_every_routed_model_has_an_explicit_pricing_row():
    provider = _provider(FakeAnthropicClient())
    coverage = ap.pricing_coverage(provider.routed_models())
    assert coverage == {"claude-sonnet-5-5": True, "claude-opus-5-5": True}
    contract = provider.provider_contract()
    assert all(contract["pricing_covers"].values())
    assert contract["routing_models"] == {
        "economy": "claude-sonnet-5-5", "balanced": "claude-sonnet-5-5", "frontier": "claude-opus-5-5",
    }
    assert contract["stage_models"] == {"author_grounded_rehabilitation_plan": "claude-opus-5-5"}


def test_opus_cost_uses_its_own_rates():
    # 10k fresh, 2k cache read, 1k cache write, 5k output on Opus 5.5.
    cost = ap._estimate_cost("claude-opus-5-5", 13_000, 5_000, 2_000, cache_write_tokens=1_000)
    assert cost == pytest.approx((10_000 * 4.0 + 2_000 * 0.20 + 1_000 * 5.0 + 5_000 * 20.0) / 1_000_000)


def test_the_key_is_required_and_never_inferred(monkeypatch):
    from app.core.config import get_settings

    monkeypatch.setattr(get_settings(), "ANTHROPIC_API_KEY", "")
    with pytest.raises(RuntimeError, match="ANTHROPIC_API_KEY"):
        AnthropicLLMProvider(client=None, api_key="", timeout_seconds=10)


def test_the_strict_translation_reports_every_rule_it_cannot_send():
    schema = {
        "type": "object",
        "properties": {
            "free": {"type": "object"},
            "mapped": {"type": "object", "additionalProperties": {"type": "string"}},
            "either": {"oneOf": [{"type": "string"}, {"type": "integer"}]},
            "when": {"type": "string", "format": "date"},
            "code": {"type": "string", "format": "iso-3166"},
            "id": {"type": "string", "pattern": "^[A-Z]{2}$"},
            "two": {"type": "array", "items": {"type": "string"}, "minItems": 2, "uniqueItems": True},
            "dose": {"type": "number", "exclusiveMinimum": 0, "multipleOf": 0.5},
        },
        "required": ["free"],
    }
    wire = ap._to_anthropic_strict_schema(schema)
    reported = {(rule.path, rule.keyword) for rule in wire.unenforced}
    assert reported == {
        ("/properties/free", "additionalProperties"),
        ("/properties/mapped", "additionalProperties"),
        ("/properties/either", "oneOf"),
        ("/properties/code", "format"),
        ("/properties/id", "pattern"),
        ("/properties/two", "minItems"),
        ("/properties/two", "uniqueItems"),
        ("/properties/dose", "exclusiveMinimum"),
        ("/properties/dose", "multipleOf"),
    }
    props = wire.schema["properties"]
    # Optional, so null joins: it is "omitted" and the decode removes it.
    assert props["either"]["anyOf"] == [{"type": "string"}, {"type": "integer"}, {"type": "null"}]
    assert props["when"]["format"] == "date", "a supported format is enforced, not removed"
    assert "pattern" not in props["id"], "no regex on the wire (refused live 2026-10-17, Schema is too complex)"
    assert 'pattern="^[A-Z]{2}$"' in props["id"]["description"], "the model still reads the rule the server grades"
    assert all(props[name]["additionalProperties"] is False for name in ("free", "mapped"))
    # Only the optional object and array, whose null would be a union of their own, stay optional.
    assert set(wire.schema["required"]) == {"free", "either", "when", "code", "id", "dose"}
    assert wire.optional_parameters == 2 and wire.union_parameters == 4, "id's regex no longer counts as a union-cost property"


def test_enum_never_sits_under_a_type_array():
    """Live 2026-10-12: {"type": ["string", "null"], "enum": [...]} is a 400; the enum alone is
    accepted and admits exactly the same values."""
    schema = {
        "type": "object",
        "properties": {
            "basis": {"type": ["string", "null"], "enum": ["a", "b", None]},
            "kind": {"type": "string", "enum": ["x", "y"]},
        },
        "required": ["basis", "kind"],
    }
    wire = ap._to_anthropic_strict_schema(schema)
    assert wire.schema["properties"]["basis"] == {"enum": ["a", "b", None]}
    assert wire.schema["properties"]["kind"] == {"type": "string", "enum": ["x", "y"]}
    assert ap.claude_wire_problems(wire) == []


def test_an_optional_scalar_becomes_required_with_null_and_the_decode_restores_its_omission():
    schema = {
        "type": "object",
        "properties": {
            "flag": {"type": "boolean"},
            "level": {"type": "string", "enum": ["low", "high"]},
            "count": {"type": "integer"},
            "known": {"type": ["integer", "null"]},
            "rows": {"type": "array", "items": {"type": "string"}},
        },
        "required": [],
    }
    wire = ap._to_anthropic_strict_schema(schema)
    props = wire.schema["properties"]
    assert props["flag"] == {"enum": [True, False, None]}
    assert props["level"] == {"enum": ["low", "high", None]}
    shared = wire.schema["$defs"]
    assert props["count"] == props["known"], "one shared fragment"
    assert shared[props["count"]["$ref"].split("/")[-1]] == {"type": ["integer", "null"]}
    assert wire.schema["required"] == ["flag", "level", "count", "known"]
    assert wire.optional_parameters == 1, "only the array stays optional"
    answer = {"flag": None, "level": None, "count": None, "known": None}
    req = LLMRequest(
        system=[{"type": "text", "text": "x"}], user_message="y", tool_schema=schema, tool_name="t",
        max_output_tokens=1024, routing_tier="economy", generation_stage="assess_patient_context",
    )
    client = FakeAnthropicClient(message_events(json.dumps(answer)))
    result = asyncio.run(_provider(client).call_with_tool(req))
    # Omissions come back as omissions; a null the original admits stays null.
    assert result.tool_input == {"known": None}


def test_a_repeated_union_fragment_is_sent_once_and_counted_once():
    text = {"anyOf": [{"type": "object", "properties": {"en": {"type": "string"}}, "required": ["en"]},
                      {"type": "null"}]}
    schema = {
        "type": "object",
        "properties": {f"t{i}": {**text, "description": f"site {i}"} for i in range(20)},
        "required": [f"t{i}" for i in range(20)],
    }
    wire = ap._to_anthropic_strict_schema(schema)
    props = wire.schema["properties"]
    refs = {props[f"t{i}"]["$ref"] for i in range(20)}
    assert len(refs) == 1 and props["t3"]["description"] == "site 3", "each site keeps its description"
    assert wire.union_parameters == 1 and ap.claude_wire_problems(wire) == []
    assert ap._to_anthropic_strict_schema(schema).schema == wire.schema, "deterministic bytes"
