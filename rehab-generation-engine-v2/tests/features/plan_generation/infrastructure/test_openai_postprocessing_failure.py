"""A local processing fault must retain billed usage and must not buy a retry."""
import pytest

from app.features.plan_generation.application.candidate_recovery import _recoverable
from app.features.plan_generation.application.technical_failure import technical_failure_summary
from app.features.plan_generation.infrastructure import openai_provider
from tests.features.plan_generation.infrastructure.test_openai_responses_structured import (
    _Client, _request, _response,
)


@pytest.mark.asyncio
@pytest.mark.parametrize("failure", [ModuleNotFoundError("jsonschema"), ValueError("local schema traversal")])
async def test_completed_provider_response_processing_fault_retains_usage_without_retry(monkeypatch, failure):
    client = _Client(_response({"required_value": "ok", "defaulted_list": []}))
    provider = openai_provider.OpenAILLMProvider(client=client, model="gpt-5.5", api_key="test")

    def broken_restore(*_):
        raise failure

    monkeypatch.setattr(openai_provider, "_restore_strict_optional_omissions", broken_restore)
    with pytest.raises(Exception) as caught:
        await provider.call_with_tool(_request())
    assert getattr(caught.value, "code", None) == "LLM_POSTPROCESSING_ERROR"
    assert caught.value.usage["input_tokens"] == 3594
    assert caught.value.usage["cached_tokens"] == 1024
    assert caught.value.usage["output_tokens"] == 4639
    assert caught.value.usage["reasoning_tokens"] == 516
    assert caught.value.usage["provider"] == "openai"
    assert caught.value.usage["model"] == "gpt-5.5-2026-04-23"
    assert caught.value.usage["estimated_cost_usd"] > 0
    assert not _recoverable(caught.value)
    assert technical_failure_summary(caught.value)["code"] == "LLM_POSTPROCESSING_ERROR"
    assert len(client.responses.calls) == 1
    assert getattr(caught.value, "response_artifact", None) == {"required_value": "ok", "defaulted_list": []}


def test_local_dependency_error_is_not_reported_as_bad_model_json():
    result = technical_failure_summary(ModuleNotFoundError("jsonschema"))
    assert result["code"] == "LLM_RUNTIME_DEPENDENCY_MISSING"
    assert "jsonschema" not in result["message"]
