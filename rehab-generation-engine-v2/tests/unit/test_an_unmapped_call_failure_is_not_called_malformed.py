"""A provider-call failure no row names is not reported as a malformed answer,
and is promised no retry (ledger C1-8).

The layer-call failure map defaulted every unmapped code to INVALID_JSON, a
retryable kind, so an unexpected local error -- a bug, a refused reservation --
read as "the model answered malformed, try again". Driven through the real
three-call pipeline on the offline bench; no provider is contacted.
"""

from __future__ import annotations

import asyncio

import pytest

from app.features.plan_generation.domain.errors import ToolCallMissingError
from app.features.plan_generation.policy import failure_policy as fp
from app.services.generation_episode import CANDIDATE_TECHNICAL_KINDS
from tests.unit.test_repair_gate_does_not_hold_on_bookkeeping import CASE, _pipeline


class _Raises:
    def __init__(self, exc):
        self.exc = exc

    async def call_with_tool(self, req):
        raise self.exc


def _failure_kind(exc) -> str:
    try:
        outcome = asyncio.run(
            _pipeline(_Raises(exc)).run(case_text=CASE, target_language="en", source_ids=["src-1"])
        )
    except BaseException as raised:  # noqa: BLE001 - the pipeline's own failure surface
        code = str(getattr(raised, "code", "") or "")
        decision = getattr(raised, "decision", None)
        if decision is not None:
            return decision.kind.value
        return code.partition(":")[2].lower() or code
    failure = getattr(outcome, "failure", None) or getattr(outcome, "decision", None)
    return getattr(getattr(failure, "kind", None), "value", str(failure))


def test_an_unexpected_local_error_is_unclassified_and_not_retryable():
    kind = _failure_kind(ValueError("an unexpected local bug"))
    assert kind != fp.FailureKind.INVALID_JSON.value, "a local bug was reported as malformed output"
    assert kind == fp.FailureKind.UNCLASSIFIED_TECHNICAL_FAILURE.value
    assert CANDIDATE_TECHNICAL_KINDS[kind.upper()][1] is False, "an unknown failure promised a retry"


def test_a_missing_structured_answer_is_still_the_malformed_case():
    kind = _failure_kind(ToolCallMissingError("no tool call"))
    assert kind == fp.FailureKind.INVALID_JSON.value


@pytest.mark.parametrize("kind", list(fp.FailureKind))
def test_every_failure_kind_states_its_outcome(kind):
    assert fp.outcome_for(kind) in {"HOLD", "TECHNICAL_FAILURE"}
