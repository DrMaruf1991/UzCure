"""Real fallback error branches with inert provider calls and synthetic prose."""

import logging

import pytest

from app.features.plan_generation.domain.errors import LLMUpstreamError
from app.features.plan_generation.infrastructure.fallback_provider import FallbackLLMProvider
from tests.unit.test_candidate_durable_recovery import SequenceProvider, request


@pytest.mark.asyncio
async def test_failed_provider_legs_never_log_their_echoed_clinical_text(caplog):
    marker = "SYNTHETIC_PROVIDER_ECHO_5822 diagnosis and medication details"

    class UpstreamFailure(RuntimeError):
        status_code = 503

    primary = SequenceProvider(UpstreamFailure(marker))
    secondary = SequenceProvider(UpstreamFailure(marker))
    with caplog.at_level(logging.INFO), pytest.raises(LLMUpstreamError):
        await FallbackLLMProvider(primary=primary, fallback=secondary).call_with_tool(request())
    assert len(primary.requests) == len(secondary.requests) == 1
    assert "llm_primary_failed_failing_over" in caplog.text
    assert "llm_fallback_failed" in caplog.text
    assert marker not in caplog.text
