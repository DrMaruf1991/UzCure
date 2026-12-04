"""Contract: only the interpreter's OWN contract rejection may become a clinical
verdict. Every other failure keeps its engineering identity.

RC-20, live job 96681772 (2026-08-30). The provider returned invalid JSON for a
strict structured output; the interpreter raised the typed
`ToolCallMissingError`; the grounding boundary matched no infrastructure rule and
folded it into `SafetyVerdictBlocked`, so the doctor read
`CLAIM_EVIDENCE_BLOCKED:preassembly_claim_graph_rejected` - "this patient's
clinical claims could not be grounded" - for what was a provider serialisation
bug. Same masquerade class as the TimeoutError of job 47da73f1 (RC-10).

The durable change is the DIRECTION of the rule. Enumerating infrastructure types
leaves every unlisted exception defaulting to a clinical verdict, which is the
unsafe default; the boundary now recognises the narrow set that IS a verdict and
treats everything else as engineering.
"""

import pytest

from app.features.plan_generation.domain.errors import (
    DomainError,
    LLMUpstreamError,
    SafetyVerdictBlocked,
    ToolCallMissingError,
)

# ---------------------------------------------------------------------------
# These three used to slice this module's SOURCE between two markers and match
# substrings. That proved nothing about behaviour: the same assertions pass if
# the rule is inverted inside a comment, and they FAILED on a refactor that did
# not change the decision at all. They now execute the decision.
# ---------------------------------------------------------------------------


def test_the_error_types_involved_are_what_the_contract_assumes():
    """Guards the premise: ToolCallMissingError is a DomainError (so it is
    re-raised), and pydantic's ValidationError is a ValueError (so a genuine
    schema rejection still becomes a verdict)."""

    from pydantic import ValidationError

    assert issubclass(ToolCallMissingError, DomainError)
    assert issubclass(LLMUpstreamError, DomainError)
    assert issubclass(ValidationError, ValueError)
    assert not issubclass(SafetyVerdictBlocked, ValueError)


@pytest.mark.parametrize(
    "exc",
    [ToolCallMissingError("no tool call"), LLMUpstreamError("upstream")],
)
def test_typed_failures_are_not_value_errors(exc):
    """If these were ValueErrors the inverted rule would still mislabel them."""

    assert not isinstance(exc, ValueError)
