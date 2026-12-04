"""Registry-ID integrity is an engineering control, not an evidence rule.

`engine.evaluate` graded BOTH `EVIDENCE_NOT_VERIFIED` and `REGISTRY_ID_INVALID`
from the single bundle key `acute_disposition_rules["EVIDENCE_NOT_VERIFIED"]`.
The bundle's own `REGISTRY_ID_INVALID` key was accepted, validated, hashed, and
then never read — so a bundle could say one thing about registry integrity and
the engine would do another.

That coupling matters now. The reviewing physician (2026-09-15) chose
generate-and-flag over a global hold for ordinary evidence uncertainty, while
keeping the deterministic engineering safeguards — "source/registry-ID
integrity" named among them. Under one shared key those two decisions cannot
both be expressed: relaxing evidence would silently relax an exercise citing a
registry row that does not exist.

These tests hold the two rule kinds apart, and hold each one's fail-safe.
"""

from __future__ import annotations

import pytest

from app.features.plan_generation.policy.bundle import bundle_from_payload
from app.features.plan_generation.policy.engine import evaluate

_INVALID_EXERCISE = ({"registry_id": "not_in_the_registry"},)


def _bundle(**rules: str):
    return bundle_from_payload(
        {
            "policy_version": "test-policy/1",
            "effective_date": "2026-01-01",
            "approved_by": "a test",
            "schema_version": "rehab-policy-bundle/1.0.0",
            # A provider with no policy blocks on its own, which would mask
            # every disposition these tests are about.
            "provider_privacy_policies": [
                {"provider": "openai", "allowed_classifications": ["CLINICAL_REQUIRED"]}
            ],
            "acute_disposition_rules": rules,
        }
    )


def _run(bundle, **kwargs):
    return evaluate(bundle, provider="openai", registry_ids=("known_row",), **kwargs)


def test_an_invalid_registry_id_holds_even_when_evidence_is_generate_and_flag():
    """The physician's two decisions, expressed at once."""
    result = _run(
        _bundle(EVIDENCE_NOT_VERIFIED="PROCEED", REGISTRY_ID_INVALID="HOLD"),
        exercises=_INVALID_EXERCISE,
    )
    assert result.of_kind("REGISTRY_ID_INVALID"), "the finding itself must still be raised"
    assert result.disposition == "HOLD"


def test_unverified_evidence_generates_and_flags_without_dragging_registry_along():
    """A flagged claim proceeds; the finding stays on the record for the doctor."""
    result = _run(
        _bundle(EVIDENCE_NOT_VERIFIED="PROCEED", REGISTRY_ID_INVALID="HOLD"),
        statements=(
            {"claim_path": "phases.0.note", "provenance": {"channel": "GENERAL_EVIDENCE"}},
        ),
    )
    assert result.of_kind("EVIDENCE_NOT_VERIFIED"), "flagging means recorded, not discarded"
    assert result.disposition == "PROCEED"


@pytest.mark.parametrize("rules", [{}, {"EVIDENCE_NOT_VERIFIED": "PROCEED"}])
def test_a_bundle_that_names_no_registry_rule_still_holds(rules: dict[str, str]):
    """Fail-safe: silence is never permission, and never borrowed from evidence."""
    result = _run(_bundle(**rules), exercises=_INVALID_EXERCISE)
    assert result.disposition == "HOLD"


def test_evidence_still_holds_when_the_bundle_says_so():
    """The change must not make the strict setting unreachable."""
    result = _run(
        _bundle(EVIDENCE_NOT_VERIFIED="HOLD"),
        statements=(
            {"claim_path": "phases.0.note", "provenance": {"channel": "GENERAL_EVIDENCE"}},
        ),
    )
    assert result.disposition == "HOLD"
