"""Lossless verdict metadata compression at the actual OpenAI adapter boundary."""
from copy import deepcopy
from dataclasses import replace
import json

import pytest

from app.features.plan_generation.application.verifier_source_contract import verifier_source_contract
from app.features.plan_generation.application.ports import LLMRequest
from app.features.plan_generation.application.llm_functions import CONTRACT_VERSION
from app.features.plan_generation.infrastructure.openai_provider import OpenAILLMProvider
from tests.features.plan_generation.infrastructure.test_openai_responses_structured import _Client, _response

NAMES = {"claim_path": "p", "verdict": "v", "reason_codes": "r", "source_ids": "s",
         "repairable": "a", "support_in_context": "c", "requirement_state": "n",
         "associated_need_ids": "i", "repair_instruction": "x"}


def request():
    contract = verifier_source_contract(
        [{"claim_path": "phases.0.exercises.0.instructions"},
         {"claim_path": "safety_alerts.1.message", "disclosure_source": {"disclosure_id": "warning-1"}}],
        ["registry-row-1", "article-1"], coverage_need_ids=["need-1"])
    return LLMRequest(system=[{"type": "text", "text": "Verify every claim independently."}],
        user_message=json.dumps({"claims": [{"claim_path": "phases.0.exercises.0.instructions",
                                             "text": "Use support for the left arm."}]}),
        tool_schema=contract.schema, cache_routing_schema=contract.schema,
        tool_name="verify_complete_artifact", generation_stage="verify_complete_artifact",
        max_output_tokens=8192, thinking_effort="low", routing_tier="balanced")


def answer():
    return {"contract_version": CONTRACT_VERSION, "policy_version": "fixture-policy", "verdicts": [
        {"claim_path": "phases.0.exercises.0.instructions", "verdict": "UNSUPPORTED",
         "reason_codes": ["INSUFFICIENT_SUPPORT"], "source_ids": ["article-1"], "repairable": True,
         "support_in_context": False, "requirement_state": "CLINICAL_EVIDENCE_GAP",
         "associated_need_ids": ["need-1"], "repair_instruction": "Retain the left side and seek evidence."},
        {"claim_path": "safety_alerts.1.message", "verdict": "SUPPORTED", "reason_codes": [],
         "source_ids": [], "repairable": False, "support_in_context": True,
         "requirement_state": "SUPPORTED", "associated_need_ids": []}],
        "possibly_missing_domains": []}


def encode(payload):
    return {**payload, "verdicts": [{NAMES.get(key, key): value for key, value in row.items()}
                                   for row in payload["verdicts"]]}


@pytest.mark.asyncio
async def test_real_adapter_roundtrip_preserves_every_verdict_and_raw_wire():
    canonical = answer()
    from app.features.plan_generation.policy.failure_policy import schema_violations
    assert not schema_violations(canonical, request().tool_schema)
    wire = encode(canonical)
    client = _Client(_response(wire))
    req = request()
    original = deepcopy(req)
    result = await OpenAILLMProvider(client=client, api_key="offline-fixture").call_with_tool(req)
    assert result.tool_input == canonical
    assert json.loads(result.raw_text) == wire
    assert req == original
    assert client.responses.kwargs["input"] == req.user_message
    assert len(client.responses.calls) == 1


@pytest.mark.asyncio
async def test_wire_schema_shortens_names_without_changing_source_authority():
    client = _Client(_response(encode(answer())))
    await OpenAILLMProvider(client=client, api_key="offline-fixture").call_with_tool(request())
    schema = client.responses.kwargs["text"]["format"]["schema"]
    branches = schema["properties"]["verdicts"]["items"]["anyOf"]
    assert all("p" in row["properties"] and "claim_path" not in row["properties"] for row in branches)
    assert all(set(row["required"]) == set(row["properties"]) for row in branches)
    assert any(row["properties"]["s"].get("maxItems") == 0 for row in branches)
    assert "claim_path" in client.responses.kwargs["instructions"]
    assert "source_ids" in client.responses.kwargs["instructions"]


def test_schema_transformation_is_exactly_reversible_including_source_constraints():
    from app.features.plan_generation.infrastructure.verdict_wire import encoded_schema
    original = request().tool_schema
    encoded = encoded_schema(original)
    assert original == request().tool_schema
    inverse = {value: key for key, value in NAMES.items()}
    restored = deepcopy(encoded)
    item = restored["properties"]["verdicts"]["items"]
    for branch in item.get("anyOf", [item]):
        branch["properties"] = {inverse.get(key, key): value for key, value in branch["properties"].items()}
        branch["required"] = [inverse.get(key, key) for key in branch["required"]]
    assert restored == original


def test_240_claims_and_late_critical_refusal_roundtrip_without_merging_or_fill():
    from app.features.plan_generation.infrastructure.verdict_wire import decode_response
    canonical = answer()
    canonical["verdicts"] = [
        {**canonical["verdicts"][0], "claim_path": f"safety_alerts.{index}.message"}
        for index in range(240)]
    canonical["verdicts"][-1].update(verdict="CONTRADICTED", repairable=False,
                                   repair_instruction="Do not deliver the contraindicated intervention.")
    assert decode_response(encode(canonical)) == canonical
    missing = encode(canonical)
    missing["verdicts"].pop()
    decoded = decode_response(missing)
    assert len(decoded["verdicts"]) == 239
    assert "safety_alerts.239.message" not in {row["claim_path"] for row in decoded["verdicts"]}
    from app.features.plan_generation.policy import failure_policy as fp
    from app.features.plan_generation.application.recommendation_coverage import coverage_schema
    from app.features.plan_generation.application.llm_functions import ARTIFACT_VERIFICATION_SCHEMA
    decision = fp.assess_model_output(payload=decoded,
        schema=coverage_schema(ARTIFACT_VERIFICATION_SCHEMA, ["need-1"]),
        submitted_claim_paths=[row["claim_path"] for row in canonical["verdicts"]],
        verdicts=decoded["verdicts"])
    assert decision.kind == fp.FailureKind.VERIFIER_OMITTED_CLAIM


def test_unknown_source_and_unknown_property_survive_for_canonical_refusal():
    from app.features.plan_generation.infrastructure.verdict_wire import decode_response
    from app.features.plan_generation.policy.failure_policy import schema_violations
    wire = encode(answer())
    wire["verdicts"][0]["s"] = ["invented-source"]
    wire["verdicts"][0]["invented_field"] = "must not disappear"
    decoded = decode_response(wire)
    assert decoded["verdicts"][0]["source_ids"] == ["invented-source"]
    assert decoded["verdicts"][0]["invented_field"] == "must not disappear"
    assert schema_violations(decoded, request().tool_schema)


@pytest.mark.asyncio
async def test_mixed_aliases_fail_with_billed_usage_and_no_extra_request():
    from app.features.plan_generation.domain.errors import ToolCallMissingError
    wire = encode(answer())
    wire["verdicts"][0]["claim_path"] = "a different path"
    client = _Client(_response(wire))
    with pytest.raises(ToolCallMissingError) as caught:
        await OpenAILLMProvider(client=client, api_key="offline-fixture").call_with_tool(request())
    assert caught.value.usage["output_tokens"] == 4639
    assert caught.value.response_artifact["verdicts"][0]["p"] == answer()["verdicts"][0]["claim_path"]
    assert len(client.responses.calls) == 1


@pytest.mark.asyncio
async def test_recheck_and_optional_null_use_the_same_reversible_contract():
    canonical = answer()
    wire = encode(canonical)
    wire["verdicts"][1]["x"] = None
    client = _Client(_response(wire))
    req = replace(request(), generation_stage="recheck_repaired_artifact_paths")
    result = await OpenAILLMProvider(client=client, api_key="offline-fixture").call_with_tool(req)
    assert result.tool_input == canonical


@pytest.mark.parametrize("stage", ["assess_patient_context", "author_grounded_rehabilitation_plan",
                                   "translate_plan_presentations", "verify_plan_presentations"])
def test_other_stage_contracts_remain_byte_equivalent(stage):
    from app.features.plan_generation.infrastructure.verdict_wire import compact_request
    req = replace(request(), generation_stage=stage)
    result, used = compact_request(req)
    assert not used and result is req


def test_unrecognized_or_colliding_schema_opts_out_without_widening():
    from app.features.plan_generation.infrastructure.verdict_wire import compact_request
    req = request()
    schema = deepcopy(req.tool_schema)
    schema["properties"]["verdicts"]["items"]["anyOf"][0]["properties"]["p"] = {"type": "string"}
    req = replace(req, tool_schema=schema)
    result, used = compact_request(req)
    assert not used and result is req


@pytest.mark.parametrize("field", ["VERDICT_WIRE_VERSION", "WIRE_INSTRUCTION", "FIELD_NAMES"])
def test_wire_contract_changes_invalidate_reuse_fingerprint(monkeypatch, field):
    from app.features.plan_generation.infrastructure import verdict_wire
    from app.features.plan_generation.infrastructure.candidate_checkpoint import candidate_contract_hash
    before = candidate_contract_hash()
    value = getattr(verdict_wire, field)
    monkeypatch.setattr(verdict_wire, field, {**value, "extra": "z"} if isinstance(value, dict) else value + "-changed")
    assert candidate_contract_hash() != before


@pytest.mark.parametrize("mutation", ["invented_source", "wrong_need", "missing_required", "null_required", "late_refusal"])
def test_original_and_compact_schema_make_identical_authority_decisions(mutation):
    from jsonschema import Draft202012Validator
    from app.features.plan_generation.infrastructure.verdict_wire import encoded_schema, decode_response
    canonical = answer()
    row = canonical["verdicts"][0]
    if mutation == "invented_source":
        row["source_ids"] = ["not-supplied"]
    elif mutation == "wrong_need":
        row["associated_need_ids"] = ["unknown-need"]
    elif mutation == "missing_required":
        del row["verdict"]
    elif mutation == "null_required":
        row["verdict"] = None
    else:
        row.update(verdict="CONTRADICTED", repairable=False)
    wire = encode(canonical)
    schema = request().tool_schema
    original_valid = Draft202012Validator(schema).is_valid(canonical)
    assert Draft202012Validator(encoded_schema(schema)).is_valid(wire) == original_valid
    assert decode_response(wire) == canonical
    assert original_valid == (mutation == "late_refusal")


@pytest.mark.parametrize("keyword,value", [
    ("dependentRequired", {"claim_path": ["source_ids"]}),
    ("dependentSchemas", {"claim_path": {"required": ["verdict"]}}),
    ("propertyNames", {"pattern": "claim_path"}),
    ("patternProperties", {"claim_path": {"type": "string"}}),
    ("if", {"required": ["claim_path"]}),
    ("allOf", [{"required": ["claim_path"]}]),
    ("unevaluatedProperties", False),
    ("$ref", "#/properties/verdicts/items"),
])
def test_future_key_dependent_constraints_opt_out_without_mutation(keyword, value):
    from app.features.plan_generation.infrastructure.verdict_wire import compact_request
    req = request()
    schema = deepcopy(req.tool_schema)
    schema["properties"]["verdicts"]["items"]["anyOf"][0][keyword] = value
    req = replace(req, tool_schema=schema)
    original = deepcopy(req)
    result, used = compact_request(req)
    assert not used and result is req and req == original
