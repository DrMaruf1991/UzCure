"""Refusing to build a plan on ungroundable claims is a CLINICAL decision.

`CLAIM_EVIDENCE_BLOCKED` and `EXERCISE_REGISTRY_UNAVAILABLE` were absent from
`_CODE_TO_CLASS`, so `class_for_code` returned None and `failure_class` was
NULL. The doctor's screen then rendered a fail-CLOSED evidence refusal -- the
strongest clinical decision this system makes -- under "Technical failure",
beside a retry affordance. Retrying an unchanged case asks the same
ungroundable question again.

OBSERVED LIVE 2026-09-02, job 4e6fd3cc (uz-Cyrl neurological case, 678s, $1.27
across grounding, correction and verification): 41 consequential claim paths came
back unsupported after a correction pass -- `emergency_action`, five emergency
stop criteria, nine safety alerts, eight medication-schedule fields, both phase
goals and durations -- and the doctor was told the system had broken.

The two codes are classified differently on purpose. An ungroundable claim is a
statement about THIS patient's evidence; an unreachable exercise registry is our
own infrastructure, and the same request succeeds once it returns.
"""

from __future__ import annotations

import pytest

from app.services.generation_episode import (
    FAILURE_CLINICAL,
    FAILURE_TRANSIENT,
    class_for_code,
)


def test_an_ungroundable_claim_graph_is_a_clinical_stop():
    assert class_for_code("CLAIM_EVIDENCE_BLOCKED") == FAILURE_CLINICAL


def test_the_qualified_form_keeps_the_class():
    """The stage appends a machine-readable reason; the family still decides."""
    assert (
        class_for_code("CLAIM_EVIDENCE_BLOCKED:preassembly_claim_graph_rejected")
        == FAILURE_CLINICAL
    )


def test_an_unreachable_registry_is_our_fault_not_the_patients():
    assert class_for_code("EXERCISE_REGISTRY_UNAVAILABLE") == FAILURE_TRANSIENT


def test_a_genuinely_unknown_code_still_returns_none():
    """None is a real answer here, not a fallback -- guessing a class would put
    an unclassified failure under a heading that asserts something about the
    patient."""
    assert class_for_code("SOMETHING_NEW_FROM_A_LATER_STAGE") is None
    assert class_for_code(None) is None


@pytest.mark.parametrize(
    "code,expected",
    [
        ("LATERALITY_MISMATCH", FAILURE_CLINICAL),
        ("SAFETY_INTERPRETATION_BLOCKED:clinical_interpretation_insufficient", FAILURE_CLINICAL),
        ("PROVIDER_TIMEOUT", FAILURE_TRANSIENT),
    ],
)
def test_the_existing_classifications_are_unchanged(code, expected):
    assert class_for_code(code) == expected
