"""Actual staging-policy coverage of known edit payloads and privacy negatives."""
import json
from pathlib import Path

import pytest

from app.features.plan_generation.application.presentation_refresh import PRESENTATION_DISPATCH_FIELDS
from app.features.plan_generation.policy.bundle import bundle_from_payload
from app.features.plan_generation.policy.engine import provider_dispatch_permitted

POLICY_PATH = Path(__file__).resolve().parents[2] / "policy_bundles/uzcure-rehab-policy-2026-10-11.staging.candidate.json"


def policy():
    return bundle_from_payload(json.loads(POLICY_PATH.read_text(encoding="utf-8")))


def test_shipped_staging_policy_covers_the_actual_deidentified_edit_envelopes():
    bundle = policy()
    classifications = [{"field": key, "classification": bundle.classification_of(key)}
                       for key in PRESENTATION_DISPATCH_FIELDS]
    allowed, findings = provider_dispatch_permitted(bundle, provider="openai", classifications=classifications)
    assert allowed, [(finding.subject, finding.detail) for finding in findings]
    assert bundle.classification_of("source") == "CLINICAL_REQUIRED"
    assert bundle.classification_of("translations") == "CLINICAL_REQUIRED"
    assert bundle.classification_of("master_revision") == "CLINICAL_OPTIONAL"


@pytest.mark.parametrize("field", ["name", "patient_name", "national_id", "email", "phone", "address"])
def test_an_identifier_cannot_be_relabelled_as_clinical_to_bypass_the_policy(field):
    allowed, findings = provider_dispatch_permitted(policy(), provider="openai",
        classifications=[{"field": field, "classification": "CLINICAL_REQUIRED"}])
    assert not allowed and findings


def test_unknown_fields_and_nonselected_provider_remain_denied():
    bundle = policy()
    assert not provider_dispatch_permitted(bundle, provider="openai",
        classifications=[{"field": "future_unclassified_field", "classification": bundle.classification_of("future_unclassified_field")}])[0]
    assert not provider_dispatch_permitted(bundle, provider="anthropic",
        classifications=[{"field": "source", "classification": "CLINICAL_REQUIRED"}])[0]
