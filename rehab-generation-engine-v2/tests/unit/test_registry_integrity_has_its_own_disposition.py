"""Registry-ID integrity is an engineering control, not an evidence rule.

History. `engine.evaluate` once graded both `EVIDENCE_NOT_VERIFIED` and
`REGISTRY_ID_INVALID` from the single bundle key `EVIDENCE_NOT_VERIFIED`, so
relaxing evidence to generate-and-flag silently relaxed registry integrity. The
two keys were separated, and then (ledger C8-4) it was found that the engine's
citation and registry checks were never fed at all: the only production caller
is the layer-1 gate, which has no statements, exercises or ids. Membership is
decided per claim by the admission (and per exercise, owner decision V2-N1).

What these tests hold now: whatever the bundle says about evidence, an invented
registry id is refused; and the two keys signed bundles carry still load and are
validated, but cannot grade a gate disposition from inputs the gate never has.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from app.features.plan_generation.application.pipeline.admission import AdmissionMixin
from app.features.plan_generation.policy.bundle import PolicyBundleError, bundle_from_payload
from app.features.plan_generation.policy.engine import evaluate


def _bundle(**rules: str):
    return bundle_from_payload(
        {
            "policy_version": "test-policy/1",
            "effective_date": "2026-01-01",
            "approved_by": "a test",
            "schema_version": "rehab-policy-bundle/1.0.0",
            "provider_privacy_policies": [
                {"provider": "openai", "allowed_classifications": ["CLINICAL_REQUIRED"]}
            ],
            "acute_disposition_rules": rules,
        }
    )


@pytest.mark.parametrize("evidence_rule", ["PROCEED", "HOLD"])
def test_an_invalid_registry_id_is_refused_whatever_the_evidence_rule(evidence_rule):
    _bundle(EVIDENCE_NOT_VERIFIED=evidence_rule, REGISTRY_ID_INVALID="HOLD")
    _, withheld, _ = AdmissionMixin()._admit_statements(
        [{"claim_path": "phases.0.exercises.0", "provenance": {"channel": "REGISTRY", "registry_id": "nope"}}],
        [],
        [SimpleNamespace(exercise_id="known_row")],
    )
    assert withheld == [("phases.0.exercises.0", "REGISTRY_ID_INVALID")]


def test_the_two_per_claim_keys_still_load_and_are_validated():
    bundle = _bundle(EVIDENCE_NOT_VERIFIED="PROCEED", REGISTRY_ID_INVALID="HOLD")
    assert bundle.acute_disposition_rules["REGISTRY_ID_INVALID"] == "HOLD"
    with pytest.raises(PolicyBundleError):
        _bundle(REGISTRY_ID_INVALID="MAYBE")


def test_the_gate_cannot_be_handed_statements_or_exercises():
    with pytest.raises(TypeError):
        evaluate(_bundle(), provider="openai", exercises=({"registry_id": "x"},))
    with pytest.raises(TypeError):
        evaluate(_bundle(), provider="openai", statements=({"claim_path": "a"},))
