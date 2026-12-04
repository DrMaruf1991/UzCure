"""Wire strictness must not manufacture clinical values for optional fields."""
from __future__ import annotations

from copy import deepcopy

from jsonschema import Draft202012Validator
import pytest

from app.features.plan_generation.domain.entities import PlanMetadata
from app.features.plan_generation.application.ports import LLMRequest
from app.features.plan_generation.infrastructure.openai_provider import (
    OpenAILLMProvider, _restore_strict_optional_omissions, _to_openai_strict_schema,
)
from app.features.plan_generation.application.llm_functions import plan_tool_schema


@pytest.mark.parametrize("optional", [
    {"type": "integer", "minimum": 1, "maximum": 52},
    {"type": "number", "minimum": 0.5},
    {"type": "string", "enum": ["left", "right"]},
    {"type": "array", "items": {"type": "integer"}, "minItems": 1, "default": []},
    {"type": "object", "properties": {"note": {"type": "string"}}, "required": ["note"]},
    {"anyOf": [{"type": "integer", "minimum": 1}, {"type": "string", "pattern": "^unknown$"}]},
    {"$ref": "#/$defs/Duration"},
])
def test_optional_property_can_be_explicitly_unknown_on_strict_wire(optional):
    source = {
        "type": "object", "properties": {"known": {"type": "string"}, "optional": optional},
        "required": ["known"], "$defs": {"Duration": {"type": "integer", "minimum": 1}},
    }
    original = deepcopy(source)
    strict = _to_openai_strict_schema(source)
    validator = Draft202012Validator(strict)
    validator.validate({"known": "supplied", "optional": None})
    assert strict["required"] == ["known", "optional"]
    assert strict["additionalProperties"] is False
    assert not validator.is_valid({"known": "supplied"})
    assert not validator.is_valid({"known": None, "optional": None})
    assert source == original


@pytest.mark.parametrize("value", [0, 53, "4 weeks", True])
def test_nullable_optional_numeric_keeps_exact_original_value_constraints(value):
    schema = {"type": "object", "properties": {"weeks": {
        "type": "integer", "minimum": 1, "maximum": 52,
    }}, "required": []}
    validator = Draft202012Validator(_to_openai_strict_schema(schema))
    assert not validator.is_valid({"weeks": value})
    assert validator.is_valid({"weeks": 4})
    assert validator.is_valid({"weeks": None})


def test_nested_required_enum_is_not_made_nullable_or_loosened():
    schema = {"type": "object", "properties": {"facts": {
        "type": "array", "items": {"type": "object", "properties": {
            "state": {"type": "string", "enum": ["PRESENT", "ABSENT"]},
            "count": {"type": "integer", "minimum": 1},
        }, "required": ["state"]},
    }}, "required": ["facts"]}
    validator = Draft202012Validator(_to_openai_strict_schema(schema))
    validator.validate({"facts": [{"state": "PRESENT", "count": None}]})
    assert not validator.is_valid({"facts": [{"state": None, "count": None}]})
    assert not validator.is_valid({"facts": [{"state": "invented", "count": None}]})
    assert not validator.is_valid({"facts": None})


def test_actual_plan_metadata_unknown_duration_survives_wire_and_domain():
    schema = plan_tool_schema()["properties"]["plan_metadata"]
    strict = _to_openai_strict_schema(schema)
    data = {
        "patient_name": "Synthetic fixture", "patient_id": "fixture-1",
        "diagnosis_short": "Source diagnosis", "start_date": "2031-02-03",
        "total_duration_weeks": None, "total_duration_days": None, "reward_day": None,
        "post_discharge_cap_weeks": 0, "post_discharge_note": "Source note",
    }
    Draft202012Validator(strict).validate(data)
    parsed = PlanMetadata.model_validate(data)
    assert parsed.total_duration_weeks is None
    assert parsed.total_duration_days is None
    assert parsed.reward_day == ""
    assert parsed.post_discharge_note == data["post_discharge_note"]
    assert not Draft202012Validator(strict).is_valid({**data, "post_discharge_cap_weeks": None})


def test_already_nullable_optional_and_second_conversion_keep_the_contract():
    schema = {"type": "object", "properties": {"rest": {
        "type": ["integer", "null"], "minimum": 0, "maximum": 600,
    }}, "required": []}
    strict = _to_openai_strict_schema(schema)
    assert _to_openai_strict_schema(strict) == strict
    validator = Draft202012Validator(strict)
    assert validator.is_valid({"rest": None})
    assert validator.is_valid({"rest": 29})
    assert not validator.is_valid({"rest": 601})


@pytest.mark.asyncio
async def test_actual_responses_adapter_transmits_nullable_totals_and_retains_unknown_result():
    from tests.features.plan_generation.infrastructure.test_openai_responses_structured import _Client, _response

    source = plan_tool_schema()["properties"]["plan_metadata"]
    data = {
        "patient_name": "Synthetic fixture", "patient_id": "fixture-1",
        "diagnosis_short": "Source diagnosis", "start_date": "2031-02-03",
        "total_duration_weeks": None, "total_duration_days": None, "reward_day": None,
        "post_discharge_cap_weeks": 0, "post_discharge_note": "Source note",
    }
    client = _Client(_response(data))
    provider = OpenAILLMProvider(client=client, model="gpt-5.5", api_key="test")
    from app.features.plan_generation.application.candidate_recovery import CandidateRecoveryProvider
    response = await CandidateRecoveryProvider(provider).call_with_tool(LLMRequest(
        system=[{"type": "text", "text": "Synthetic schema boundary test."}],
        user_message="Unknown totals remain unknown.", tool_schema=source,
        tool_name="submit_plan_metadata", max_output_tokens=2048, force_tool=True,
        generation_stage="clinical_interpretation", complexity_class="moderate",
    ))
    assert len(client.responses.calls) == 1
    wire = client.responses.kwargs["text"]["format"]["schema"]
    Draft202012Validator(wire).validate(data)
    assert response.tool_input == {key: value for key, value in data.items() if value is not None}
    import json
    assert json.loads(response.raw_text) == data, "original response stays available for forensic provenance"
    from app.features.plan_generation.policy.failure_policy import schema_violations
    assert schema_violations(response.tool_input, source) == [], "candidate validates the original contract before Pydantic"
    parsed = PlanMetadata.model_validate(response.tool_input)
    assert parsed.total_duration_weeks is None and parsed.total_duration_days is None


def test_restoration_preserves_nullable_required_unknown_and_nonnull_values():
    schema = {"type": "object", "additionalProperties": False, "properties": {
        "required": {"type": "string"}, "optional": {"type": "integer", "minimum": 1},
        "nullable": {"type": ["integer", "null"]}, "narrative": {"type": "string"},
    }, "required": ["required"]}
    payload = {"required": None, "optional": None, "nullable": None, "narrative": "  less than 60  ", "unrecognized": None}
    original = deepcopy(payload)
    actual = _restore_strict_optional_omissions(payload, schema)
    assert actual == {key: value for key, value in payload.items() if key != "optional"}
    assert payload == original
    assert not Draft202012Validator(schema).is_valid(actual), "required null and unknown field still fail"


def test_restoration_walks_nested_objects_arrays_and_local_nullable_references():
    schema = {"type": "object", "properties": {"rows": {
        "type": "array", "items": {"$ref": "#/$defs/Row"},
    }}, "required": ["rows"], "$defs": {
        "Nullable": {"type": ["integer", "null"]},
        "Row": {"type": "object", "additionalProperties": False, "properties": {
            "source": {"type": "string"}, "unknown_count": {"type": "integer", "minimum": 1},
            "nullable_count": {"$ref": "#/$defs/Nullable"},
        }, "required": ["source"]},
    }}
    payload = {"rows": [{"source": "exact source 08:00 PM", "unknown_count": None, "nullable_count": None}]}
    actual = _restore_strict_optional_omissions(payload, schema)
    assert actual == {"rows": [{"source": "exact source 08:00 PM", "nullable_count": None}]}
    Draft202012Validator(schema).validate(actual)
    assert payload["rows"][0]["unknown_count"] is None


def test_restoration_selects_valid_original_union_without_loosening_its_constraints():
    schema = {"type": "object", "properties": {"detail": {"anyOf": [
        {"type": "object", "additionalProperties": False, "properties": {
            "source": {"type": "string"}, "count": {"type": "integer", "minimum": 1},
        }, "required": ["source"]}, {"type": "null"},
    ]}}, "required": []}
    actual = _restore_strict_optional_omissions({"detail": {"source": "supplied", "count": None}}, schema)
    assert actual == {"detail": {"source": "supplied"}}
    Draft202012Validator(schema).validate(actual)
    invalid = {"detail": {"source": None, "count": 0}}
    assert _restore_strict_optional_omissions(invalid, schema) == invalid
    assert not Draft202012Validator(schema).is_valid(invalid)
