"""Regression: infrastructure failures at claim grounding must never masquerade
as clinical grounding verdicts (RC-10, 2026-08-30, job 47da73f1).

A per-call TimeoutError (SSL read stall) inside ground_claims was folded into
SafetyVerdictBlocked and surfaced to the doctor as
CLAIM_EVIDENCE_BLOCKED:preassembly_claim_graph_rejected. The taxonomy rule:
infrastructure/provider exceptions surface as LLM_UPSTREAM_ERROR; only genuine
contract rejections fail closed as verdicts.
"""

from __future__ import annotations

import pytest

from app.services.llm_error_classifier import is_infrastructure_failure


class _FakeProviderError(Exception):
    status_code = 429


def test_timeout_is_infrastructure():
    assert is_infrastructure_failure(TimeoutError("per-call deadline")) is True


def test_status_code_bearing_exception_is_infrastructure():
    assert is_infrastructure_failure(_FakeProviderError("rate limited")) is True


def test_contract_valueerror_is_not_infrastructure():
    # The interpreter's genuine rejections (audit #1/#5 class) are ValueErrors
    # with contract text; they must remain fail-closed clinical verdicts.
    assert (
        is_infrastructure_failure(ValueError("claim support cites unretrieved evidence"))
        is False
    )


def test_typeerror_is_not_infrastructure():
    assert is_infrastructure_failure(TypeError("unsupported correction value type")) is False
