"""An NCBI outage and an unsupported claim are not the same failure.

`EvidenceVerificationFailed` covered both, and its own docstring said so:
"either NCBI is unreachable (cannot confirm), or an exercise that claimed
evidence is left with no PMID that resolves". One code, two failures, opposite
remedies -- the same conflation already split for LLM_TRUNCATED vs
TOOL_CALL_MISSING.

The doctor consequence: an outage was reported under a class that tells them the
plan was stopped by a check on its content, when nothing was wrong with the plan
or the case and the identical request would succeed later.

Both still fail closed. This changes what the doctor is TOLD, never what is
delivered -- which is what the subclass relationship pins below.
"""

from __future__ import annotations

from app.features.plan_generation.domain.errors import (
    EvidenceSourceUnreachable,
    EvidenceVerificationFailed,
)
from app.services.generation_episode import (
    FAILURE_CLINICAL,
    FAILURE_TRANSIENT,
    class_for_code,
)


def test_an_outage_is_transient():
    assert class_for_code(EvidenceSourceUnreachable.code) == FAILURE_TRANSIENT


def test_an_unsupported_claim_is_a_clinical_decision():
    """Same kind of refusal as CLAIM_EVIDENCE_BLOCKED, which is already clinical."""
    assert class_for_code(EvidenceVerificationFailed.code) == FAILURE_CLINICAL
    assert class_for_code("CLAIM_EVIDENCE_BLOCKED") == FAILURE_CLINICAL


def test_the_two_no_longer_share_a_code():
    assert EvidenceSourceUnreachable.code != EvidenceVerificationFailed.code


def test_every_existing_fail_closed_handler_still_catches_the_outage():
    """The split must not weaken a safety handler.

    Any `except EvidenceVerificationFailed` predates the split; if the new class
    escaped it, an outage would stop failing closed.
    """
    assert issubclass(EvidenceSourceUnreachable, EvidenceVerificationFailed)
    try:
        raise EvidenceSourceUnreachable("ncbi down")
    except EvidenceVerificationFailed as caught:
        assert caught.code == "EVIDENCE_SOURCE_UNREACHABLE"
    else:  # pragma: no cover
        raise AssertionError("the outage escaped the existing fail-closed handler")
