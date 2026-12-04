"""Conformance: what Claude's strict structured output enforces of the THREE calls' schemas.

Owner requirement (OWNER-REQUIREMENTS.md section 1): the Claude adapter uses strict structured
output, "proven by the conformance tests before use". This file is that proof and the report.

The schemas are captured from the real pipeline (ASSESS -> AUTHOR -> VERIFY, the four-language
master contract) and translated exactly as the adapter translates them (verdict_wire.compact_request,
then anthropic_provider._to_anthropic_strict_schema). Sources of what Claude enforces:

  [D] https://platform.claude.com/docs/en/build-with-claude/structured-outputs ("JSON Schema
      limitations", "Schema complexity limits"), fetched 2026-10-12.
  [S] anthropic SDK 0.117.0 (requirements.txt pin), lib/_parse/_transform.py `transform_schema`.

What is asserted:
  * no keyword outside Claude's grammar reaches the wire (the API answers one with a 400);
  * every keyword removed from the wire is reported with its JSON pointer - never silently dropped;
  * the set of UNENFORCED keywords per call is pinned below: that table is the lead's blocker list,
    and any new rule a schema change adds fails here until it is reviewed;
  * every pattern stays inside the documented regex subset;
  * an answer that breaks an unenforced rule passes Claude's wire grammar and is still refused by
    the server, which grades the ORIGINAL schema (candidate_recovery -> answer_schema_violations);
  * the documented per-request complexity limits (24 optional parameters, 16 union parameters) and
    the API's enum/type validity, counted by an oracle written here from [D] and the live probes
    (every fragment once, inline or in $defs), hold for all three calls;
  * a call whose schema does not fit is refused before any paid request (typed, nothing sent);
  * the measured compiled-grammar ceiling (anthropic_provider.GRAMMAR_PROPERTY_CEILING): ASSESS and
    AUTHOR are above it (strict xfail, the open blocker; only reducing the contract can clear it).
"""

from __future__ import annotations

import asyncio
import json
import re
from collections import Counter
from typing import Any

import pytest
from jsonschema import Draft202012Validator

from app.features.plan_generation.application.candidate_pipeline import CandidatePipeline
from app.features.plan_generation.application.candidate_recovery import CandidateRecoveryProvider
from app.features.plan_generation.application.ports import LLMRequest
from app.features.plan_generation.domain.errors import ToolCallMissingError
from app.features.plan_generation.infrastructure import anthropic_provider as ap
from app.features.plan_generation.infrastructure.verdict_wire import compact_request
from app.features.plan_generation.policy.bundle import bundle_from_payload
from tests.bench import candidate_hooks
from tests.bench.candidate import BENCH_POLICY_PAYLOAD
from tests.bench.fixtures import BenchEvidence, BenchExerciseRepo
from tests.bench.schema_double import SchemaDrivenProvider
from tests.features.plan_generation.infrastructure.anthropic_stream_fakes import (
    FakeAnthropicClient,
    message_events,
)

STAGES = ("assess_patient_context", "author_grounded_rehabilitation_plan", "verify_complete_artifact")

# THE BLOCKER LIST (measured 2026-10-12 on ed6c99a + this adapter): JSON Schema keywords the three
# calls send that Claude's strict grammar does NOT enforce. Each is removed from the wire, written
# into the field's description for the model, and graded by the server on the original schema.
# Occurrences measured: ASSESS maxItems 12, maxLength 10, minLength 46; AUTHOR maxItems 10,
# maxLength 4, maximum 11, minLength 14, minimum 14; VERIFY maxItems 1, maxLength 1, minLength 4.
# Every minItems the three calls send is 0 or 1 (enforced). No pattern is sent since
# 2026-10-17 (ASSESS 9, AUTHOR 206 occurrences): the dispatched VERIFY wire's one regex was
# refused live, 400 "Schema is too complex." (anthropic_provider MEASURED 2026-10-17; the
# fixture pipeline's verify request carries no coverage rows, so none here).
UNENFORCED_BY_STAGE = {
    "assess_patient_context": {"maxItems", "maxLength", "minLength", "pattern"},
    "author_grounded_rehabilitation_plan": {"maxItems", "maxLength", "maximum", "minLength", "minimum", "pattern"},
    "verify_complete_artifact": {"maxItems", "maxLength", "minLength"},
}

# Keywords the wire may carry: what [D] lists as supported and [S] keeps.
_WIRE_KEYWORDS = {
    "type", "properties", "required", "items", "anyOf", "allOf", "$ref", "$defs", "definitions",
    "enum", "const", "description", "title", "additionalProperties", "format", "minItems",
}


class _Capture:
    def __init__(self, inner):
        self.inner, self.requests = inner, []

    async def call_with_tool(self, request):
        self.requests.append(request)
        return await self.inner.call_with_tool(request)

    def __getattr__(self, name):
        return getattr(self.inner, name)


def _captured_requests(requested: str = "uz-cyrl") -> dict[str, LLMRequest]:
    provider = _Capture(SchemaDrivenProvider(hooks=dict(candidate_hooks.HOOKS)))

    async def no_sleep(_):
        pass

    pipe = CandidatePipeline(
        llm=CandidateRecoveryProvider(provider, sleep=no_sleep),
        evidence_retriever=BenchEvidence(),
        exercise_repo=BenchExerciseRepo(),
        policy=bundle_from_payload(BENCH_POLICY_PAYLOAD),
        # The bench policy's privacy row is named "bench"; the vendor name only selects the
        # policy row the dispatch gate reads, never the schemas.
        provider_name="bench",
    )
    outcome = asyncio.run(
        pipe.run(
            case_text="Adult after right knee surgery. Walking with a frame and clinically stable. No pain at rest.",
            target_language=requested,
            source_ids=["case_history"],
            presentation_contract_version="clinical_master/1",
        )
    )
    assert outcome.artifact is not None, (outcome.disposition, outcome.failure)
    return {req.generation_stage: req for req in provider.requests}


@pytest.fixture(scope="module")
def wires() -> dict[str, tuple[dict[str, Any], ap.StrictWire]]:
    requests = _captured_requests()
    assert tuple(requests) == STAGES, list(requests)
    out = {}
    for stage, req in requests.items():
        sent, _ = compact_request(req)
        out[stage] = (sent.tool_schema, ap._to_anthropic_strict_schema(sent.tool_schema))
    return out


def _inline(schema: Any, defs: dict | None = None) -> Any:
    """`schema` with every `#/$defs/<name>` reference replaced by its fragment (the site's own
    description/title kept): the same admitted set, in the original's tree shape."""
    if defs is None:
        defs = (schema.get("$defs") or {}) if isinstance(schema, dict) else {}
    if isinstance(schema, list):
        return [_inline(item, defs) for item in schema]
    if not isinstance(schema, dict):
        return schema
    node = schema
    while "$ref" in node:
        node = {**defs[node["$ref"].split("/")[-1]], **{k: v for k, v in node.items() if k != "$ref"}}
    return {k: _inline(v, defs) for k, v in node.items() if k != "$defs"}


def _walk(node: Any, path: str = ""):
    """(path, schema-node) for every schema node, skipping property-name maps."""
    if isinstance(node, list):
        for i, item in enumerate(node):
            yield from _walk(item, f"{path}/{i}")
        return
    if not isinstance(node, dict):
        return
    yield path or "/", node
    for key, value in node.items():
        if key in ("properties", "$defs", "definitions") and isinstance(value, dict):
            for name, child in value.items():
                yield from _walk(child, f"{path}/{key}/{name}")
        elif key in ("items", "anyOf", "allOf", "oneOf"):
            yield from _walk(value, f"{path}/{key}")


def test_the_adapter_sends_exactly_this_translation():
    """The conformance tables below are about the schema the adapter really sends."""
    req = _captured_requests()["verify_complete_artifact"]
    sent, _ = compact_request(req)
    client = FakeAnthropicClient(message_events("{}"))
    provider = ap.AnthropicLLMProvider(client=client, api_key="fixture-key", timeout_seconds=60)
    with pytest.raises(Exception):  # "{}" is no verdict answer; only the request is under test
        asyncio.run(provider.call_with_tool(req))
    assert client.messages.calls[0]["output_config"]["format"]["schema"] == ap._to_anthropic_strict_schema(
        sent.tool_schema
    ).schema


def test_no_keyword_outside_claudes_grammar_reaches_the_wire(wires):
    for stage, (_, wire) in wires.items():
        for path, node in _walk(wire.schema):
            extra = set(node) - _WIRE_KEYWORDS
            assert not extra, f"{stage} {path}: {sorted(extra)} would be a 400 [D]"
            if "minItems" in node:
                assert node["minItems"] in (0, 1), f"{stage} {path}: minItems {node['minItems']} [D]"
            if "additionalProperties" in node:
                assert node["additionalProperties"] is False, f"{stage} {path}"
            if node.get("type") == "object" or "properties" in node:
                assert node.get("additionalProperties") is False, f"{stage} {path}: objects need false [D]"


def test_every_rule_removed_from_the_wire_is_reported_never_silently_dropped(wires):
    for stage, (original, wire) in wires.items():
        reported = {(rule.path, rule.keyword) for rule in wire.unenforced}
        wire_nodes = dict(_walk(_inline(wire.schema)))
        for path, node in _walk(original):
            sent = wire_nodes.get(path.replace("/oneOf", "/anyOf"))
            assert sent is not None, f"{stage}: {path} vanished from the wire"
            for keyword in set(node) - set(sent):
                if keyword in ap._ANNOTATIONS or keyword == "oneOf":
                    continue
                if keyword in ("type", "const") and "enum" in sent:
                    # Re-encoded as the enum of the values the type admits (plus null where the
                    # property is optional): the admitted set is proven equal by the
                    # wire-admits => server-accepts harness run on this compiled schema.
                    continue
                assert (path, keyword) in reported, f"{stage} {path}: {keyword} dropped unreported"


def test_the_unenforced_rules_of_the_three_calls_are_the_reviewed_blocker_list(wires):
    measured = {stage: {rule.keyword for rule in wire.unenforced} for stage, (_, wire) in wires.items()}
    counts = {stage: dict(sorted(Counter(r.keyword for r in wire.unenforced).items()))
              for stage, (_, wire) in wires.items()}
    print("\nCLAUDE STRICT MODE - UNENFORCED RULES PER CALL (keyword: occurrences)")
    for stage, table in counts.items():
        print(f"  {stage}: {table}")
    assert measured == UNENFORCED_BY_STAGE, (
        "The set of rules Claude's grammar does not enforce changed. Review it (it is a blocker "
        f"list for the lead) and update UNENFORCED_BY_STAGE. Measured: {counts}"
    )


_UNSUPPORTED_REGEX = re.compile(r"\\[1-9]|\(\?[=!<]|\\[bB]")
_QUANTIFIER = re.compile(r"\{(\d+)(?:,(\d*))?\}")


def test_no_regex_reaches_the_wire_and_every_one_is_reported(wires):
    """Staging 2026-10-17: the dispatched VERIFY wire's one `pattern` was refused live, 400 "Schema
    is too complex." (req_011Cg7kU4FLy9QDntZo6M7MA); without it the same wire is accepted; even a
    trivial regex on a top-level string is refused. A regex is an unenforced rule the server grades."""
    for stage, (original, wire) in wires.items():
        assert not [path for path, node in _walk(wire.schema) if "pattern" in node], stage
        reported = {rule.path for rule in wire.unenforced if rule.keyword == "pattern"}
        for path, node in _walk(original):
            if "pattern" in node:
                assert path.replace("/oneOf", "/anyOf") in reported, f"{stage} {path}: pattern dropped unreported"


@pytest.mark.parametrize(
    "keyword, constraint, violating",
    [
        ("minLength", {"type": "string", "minLength": 2}, "x"),
        ("maxLength", {"type": "string", "maxLength": 3}, "toolong"),
        ("maxItems", {"type": "array", "items": {"type": "string"}, "maxItems": 1}, ["a", "b"]),
        ("minItems", {"type": "array", "items": {"type": "string"}, "minItems": 2}, ["a"]),
        ("minimum", {"type": "integer", "minimum": 1}, 0),
        ("maximum", {"type": "integer", "maximum": 5}, 6),
    ],
)
def test_an_unenforced_rule_the_model_breaks_is_refused_by_the_server(keyword, constraint, violating):
    """End to end through the real adapter and the real recovery layer: Claude's wire grammar
    accepts the answer, the server grades the original schema and refuses it (a technical stop)."""
    schema = {"type": "object", "properties": {"v": constraint}, "required": ["v"], "additionalProperties": False}
    answer = {"v": violating}
    wire = ap._to_anthropic_strict_schema(schema)
    assert [rule.keyword for rule in wire.unenforced] == [keyword]
    assert Draft202012Validator(wire.schema).is_valid(answer), "the wire grammar would allow it"

    client = FakeAnthropicClient(message_events(json.dumps(answer)), message_events(json.dumps(answer)))
    provider = ap.AnthropicLLMProvider(client=client, api_key="fixture-key", timeout_seconds=60)

    async def no_sleep(_):
        pass

    request = LLMRequest(
        system=[{"type": "text", "text": "x"}], user_message="y", tool_schema=schema, tool_name="t",
        max_output_tokens=1024, routing_tier="economy", generation_stage="assess_patient_context",
        technical_attempt_limit=1,
    )
    with pytest.raises(ToolCallMissingError, match="did not satisfy its required schema"):
        asyncio.run(CandidateRecoveryProvider(provider, sleep=no_sleep).call_with_tool(request))
    assert len(client.messages.calls) == 1, "one paid call; the refusal buys nothing more"


def _oracle_counts(schema: dict) -> tuple[int, int, list[str]]:
    """(optional parameters, union parameters, invalid nodes) by Anthropic's rules, written here
    independently of the adapter: [D] "Schema complexity limits" (a parameter not in `required`
    is optional; `anyOf` or a type array is a union) and the live probes of 2026-10-12 (a $defs
    fragment is compiled, so counted, once; an enum under a type array is a 400)."""
    optional = unions = 0
    invalid: list[str] = []
    for path, node in _walk(schema):
        if isinstance(node.get("properties"), dict):
            optional += sum(1 for name in node["properties"] if name not in (node.get("required") or []))
        if "anyOf" in node or isinstance(node.get("type"), list):
            unions += 1
        if "enum" in node and isinstance(node.get("type"), list):
            invalid.append(f"{path}: enum under type {node['type']}")
    return optional, unions, invalid


def test_every_call_is_inside_the_documented_limits_and_valid(wires):
    """FAILED on 061e346 (live: ASSESS 400 "too many optional parameters (25)", AUTHOR 400 "Enum
    value 'registry_as_written' does not match declared type"). The oracle above, not the
    adapter's own counter, decides."""
    print("\nCLAUDE STRICT MODE - DOCUMENTED COMPLEXITY LIMITS PER REQUEST [D] (oracle)")
    failures = {}
    for stage, (_, wire) in wires.items():
        optional, unions, invalid = _oracle_counts(wire.schema)
        print(f"  {stage}: optional_parameters={optional} (limit 24), union_parameters={unions} (limit 16)")
        if optional > 24 or unions > 16 or invalid:
            failures[stage] = (optional, unions, invalid[:3])
    assert not failures, failures
    for stage, (_, wire) in wires.items():
        assert _oracle_counts(wire.schema)[:2] == (wire.optional_parameters, wire.union_parameters), stage


def test_a_call_that_does_not_fit_the_grammar_is_sent_schema_guided_and_graded(monkeypatch):
    """R1a (2026-10-16): a contract the grammar cannot take rides in the prompt, with no
    output_config.format; the answer is graded against the ORIGINAL contract; a broken rule
    is a technical stop with its bill, never a retry. Nothing changes vendor."""
    req = _captured_requests()["verify_complete_artifact"]
    monkeypatch.setattr(ap, "GRAMMAR_PROPERTY_CEILING", 1)
    client = FakeAnthropicClient(message_events("{}"), message_events("{}"))
    provider = ap.AnthropicLLMProvider(client=client, api_key="fixture-key", timeout_seconds=60)
    with pytest.raises(ToolCallMissingError) as raised:
        asyncio.run(provider.call_with_tool(req))
    assert raised.value.code == "LLM_CONTRACT_VIOLATION"
    sent = client.messages.calls[0]
    assert "format" not in sent["output_config"]
    assert any(block["text"].startswith("OUTPUT CONTRACT.") for block in sent["system"])
    assert len(client.messages.calls) == 1

    async def no_sleep(_):
        pass

    with pytest.raises(ToolCallMissingError):
        asyncio.run(CandidateRecoveryProvider(provider, sleep=no_sleep).call_with_tool(req))
    assert len(client.messages.calls) == 2, "the recovery wrapper sent its own one request, no adapter retry"


def test_a_grammar_refusal_is_served_once_schema_guided_and_graded(monkeypatch):
    """Live 2026-10-17: the compiler refused dispatched VERIFY shapes the local oracle admitted
    (400 "The compiled grammar is too large", req_011Cg7pUr9p3qztMRLPvy4QE; with a regex,
    "Schema is too complex.", req_011Cg7kU4FLy9QDntZo6M7MA). The 400 is unbilled: the one
    logical call is served once schema-guided and graded; a second 400 is raised, never retried."""
    import anthropic
    from tests.features.plan_generation.infrastructure.anthropic_stream_fakes import status_error

    req = _captured_requests()["verify_complete_artifact"]
    monkeypatch.setattr(ap, "GRAMMAR_PROPERTY_CEILING", 10_000)  # the oracle admits it
    refused = status_error("BadRequestError", 400, "The compiled grammar is too large, which would cause performance issues.")
    client = FakeAnthropicClient(refused, message_events("{}"))
    provider = ap.AnthropicLLMProvider(client=client, api_key="fixture-key", timeout_seconds=60)
    with pytest.raises(ToolCallMissingError) as raised:
        asyncio.run(provider.call_with_tool(req))
    assert raised.value.code == "LLM_CONTRACT_VIOLATION", "graded against the original contract"
    first, second = client.messages.calls
    assert "format" in first["output_config"] and "format" not in second["output_config"]
    assert any(block["text"].startswith("OUTPUT CONTRACT.") for block in second["system"])
    observation = raised.value.provider_observation
    assert observation["output_mode"] == "schema_guided_json"
    assert observation["grammar_refused_request_id"] == refused.request_id
    assert observation["provider_error"] is None, "the call ended in an answer, not an error"
    # a second 400 (schema-guided) is the call's failure; a 429 or a 500 is never converted
    client = FakeAnthropicClient(refused, status_error("BadRequestError", 400, "still refused"))
    with pytest.raises(anthropic.BadRequestError):
        asyncio.run(ap.AnthropicLLMProvider(client=client, api_key="fixture-key", timeout_seconds=60).call_with_tool(req))
    assert len(client.messages.calls) == 2
    client = FakeAnthropicClient(status_error("RateLimitError", 429, "slow down"))
    with pytest.raises(anthropic.RateLimitError):
        asyncio.run(ap.AnthropicLLMProvider(client=client, api_key="fixture-key", timeout_seconds=60).call_with_tool(req))
    assert len(client.messages.calls) == 1


def test_preflight_names_the_stages_served_schema_guided(monkeypatch):
    """Boot: the same check over the three stage contracts states the mode; it does not fail the vendor."""
    monkeypatch.setattr(ap, "stage_contract_problems", lambda: {"assess_patient_context": ["grammar_properties=108>=80"]})
    client = FakeAnthropicClient()
    result = asyncio.run(ap.AnthropicLLMProvider(client=client, api_key="fixture-key", timeout_seconds=60).preflight())
    assert result["ok"] is True, result
    assert result["schema_guided_json_stages"] == ["assess_patient_context"]
    assert "assess_patient_context" in result["message"]


class GrammarCeilingExceeded(AssertionError):
    """A call's schema is at or above the measured compiled-grammar ceiling."""


@pytest.mark.xfail(
    strict=True,
    raises=GrammarCeilingExceeded,
    reason=(
        "BLOCKER (open): the ASSESS and AUTHOR contracts are above Claude's compiled-grammar ceiling "
        "(live 2026-10-12: 400 'The compiled grammar is too large' for both after every documented "
        "limit holds; one object of 80 required strings is refused, 70 accepted). No lossless "
        "encoding removes a distinct property; only reducing the stage contract (both vendors) can. "
        "Turns XPASS (and fails) once both fit."
    ),
)
def test_every_call_fits_the_measured_grammar_ceiling(wires):
    print(f"\nCLAUDE GRAMMAR PROPERTIES (ceiling {ap.GRAMMAR_PROPERTY_CEILING}): "
          + ", ".join(f"{stage}={ap._grammar_properties(wire.schema)}" for stage, (_, wire) in wires.items()))
    over = {}
    for stage, (_, wire) in wires.items():
        problems = [p for p in ap.claude_wire_problems(wire) if p.startswith("grammar_properties=")]
        if problems:
            over[stage] = problems
    if over:
        raise GrammarCeilingExceeded(over)


@pytest.mark.skipif(not __import__("os").environ.get("CLAUDE_PROBE_OUT"), reason="live-probe export only")
def test_export_the_three_wire_requests_for_the_live_probe(wires):
    """Writes the exact Messages bodies the adapter sends for the three calls (synthetic bench
    case, no patient data), with max_tokens 64, for the lead's schema-acceptance probe:
    CLAUDE_PROBE_OUT=<dir> pytest tests/unit/test_claude_strict_schema_conformance.py -k export
    A 400 is the API refusing the schema (unbilled); a 200 ending in max_tokens is acceptance."""
    import os
    from pathlib import Path

    out = Path(os.environ["CLAUDE_PROBE_OUT"])
    out.mkdir(parents=True, exist_ok=True)
    provider = ap.AnthropicLLMProvider(client=FakeAnthropicClient(), api_key="fixture-key", timeout_seconds=60)
    for stage, req in _captured_requests().items():
        sent, _ = compact_request(req)
        wire = ap._to_anthropic_strict_schema(sent.tool_schema)
        body = provider.request_kwargs(sent, model=provider.model_for(sent), max_tokens=64, wire=wire, deadline_s=60)
        body.pop("timeout")
        (out / f"{stage}.json").write_text(json.dumps(body, ensure_ascii=False), encoding="utf-8")
