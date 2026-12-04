"""Every key of a policy bundle is read or refused, and a loaded bundle cannot change.

C8-12: bundle_from_payload dropped any unknown key, outside the hash, so a
misspelt clinical key disabled its requirement silently; taxonomy
`requires_facts` and `allowed_field_classifications` were never validated; the
mappings stayed mutable after the hash was taken.
C8-2 / OM-90 / A03-O1: `acute_disposition_rules.FACT_CONTRADICTION` was
validated, hashed and never read, and a key nothing grades could be signed.
HX A C-3/C-4: under an empty or closed acute taxonomy, a bundle with
UNKNOWN_RULE_ID = PROCEED graded every reported acute signal PROCEED.
"""

from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest

from app.features.plan_generation.policy.bundle import PolicyBundleError, bundle_from_payload
from app.features.plan_generation.policy.engine import (
    contradiction_disposition,
    evaluate_acute_findings,
)

ROOT = Path(__file__).resolve().parents[2] / "policy_bundles"
SIGNED = json.loads((ROOT / "uzcure-rehab-policy-2026-10-01.candidate.json").read_text(encoding="utf-8"))
STAGING = json.loads((ROOT / "uzcure-rehab-policy-2026-10-03.staging.json").read_text(encoding="utf-8"))

# Hashes of the shipped bundles, measured with the loader before this change:
# reading every key and freezing the mappings changes none of them.
SHIPPED_HASHES = {
    "uzcure-rehab-policy-2026-09-05-draft.json": "bd833055c688786c1336b9ec06c31ab2f71400e061a6036e607b642d19866178",
    "uzcure-rehab-policy-2026-10-01.candidate.json": "6ad1eefa6dcb5bc8c0ffe928fa08b6f9ad4233dcc1c142ed17d1b6309e3d0703",
    "uzcure-rehab-policy-2026-10-02.candidate.json": "372265ea4f7a5708cc221f3504f0c7da0440c042b2827cdd4c2629542942dea1",
    "uzcure-rehab-policy-2026-10-03.staging.json": "9a6f509c9b1e6494318eef8beaee90c8e092510b939817497bd05e1fbbcd22c3",
}


def _with(base: dict, **changes) -> dict:
    payload = copy.deepcopy(base)
    payload.update(changes)
    return payload


def test_every_shipped_bundle_loads_with_its_hash_unchanged():
    for name, expected in SHIPPED_HASHES.items():
        payload = json.loads((ROOT / name).read_text(encoding="utf-8"))
        assert bundle_from_payload(payload).policy_hash() == expected, name


def test_a_misspelt_top_level_key_is_refused_not_dropped():
    payload = _with(STAGING, retraction_freshness_requirement={"unknown_status": "disclose"})
    with pytest.raises(PolicyBundleError, match="retraction_freshness_requirement"):
        bundle_from_payload(payload)


def test_an_annotation_key_is_allowed_and_never_read():
    payload = _with(STAGING, _signer_note="reviewed with the rehabilitation team")
    assert bundle_from_payload(payload).policy_hash() == SHIPPED_HASHES[
        "uzcure-rehab-policy-2026-10-03.staging.json"
    ]


def test_a_taxonomy_row_is_read_whole_and_its_facts_are_codes():
    row = {"rule_id": "R1", "label": "r", "disposition": "HOLD", "uncertain_disposition": "HOLD"}
    with pytest.raises(PolicyBundleError, match="requires_fact"):
        bundle_from_payload(_with(STAGING, acute_danger_taxonomy=[{**row, "requires_fact": ["x"]}]))
    with pytest.raises(PolicyBundleError, match="not fact category codes"):
        bundle_from_payload(_with(STAGING, acute_danger_taxonomy=[{**row, "requires_facts": ["blood pressure"]}]))


def test_an_unknown_field_classification_is_refused():
    with pytest.raises(PolicyBundleError, match="allowed_field_classifications"):
        bundle_from_payload(_with(STAGING, allowed_field_classifications=["CLINICAL_REQUIRED", "CLINICAL_REQUIRD"]))


def test_a_disposition_rule_nothing_grades_is_refused():
    rules = dict(STAGING["acute_disposition_rules"], FACT_CONTRADICTON="HOLD")
    with pytest.raises(PolicyBundleError, match="FACT_CONTRADICTON"):
        bundle_from_payload(_with(STAGING, acute_disposition_rules=rules))


def test_a_loaded_bundle_cannot_be_changed_after_its_hash():
    bundle = bundle_from_payload(copy.deepcopy(STAGING))
    before = bundle.policy_hash()
    with pytest.raises(TypeError):
        bundle.acute_disposition_rules["FACT_CONTRADICTION"] = "PROCEED"  # type: ignore[index]
    with pytest.raises(TypeError):
        bundle.contradiction_policy["default"] = "HOLD"  # type: ignore[index]
    with pytest.raises((TypeError, AttributeError)):
        bundle.evidence_source_requirements["external_search_mode"] = "all_planned"  # type: ignore[index]
    assert bundle.policy_hash() == before


def test_the_fact_contradiction_rule_is_read():
    # 10-03: contradiction_policy is PROCEED for every kind, FACT_CONTRADICTION is HOLD.
    bundle = bundle_from_payload(copy.deepcopy(STAGING))
    assert contradiction_disposition(bundle, [{"kind": "laterality"}]) == "HOLD"
    assert contradiction_disposition(bundle, []) == "PROCEED"


def test_an_acute_signal_no_category_names_is_never_waved_through():
    # 10-01, the owner-signed bundle: empty taxonomy, UNKNOWN_RULE_ID = PROCEED.
    bundle = bundle_from_payload(copy.deepcopy(SIGNED))
    assert bundle.acute_danger_taxonomy == ()
    findings, disposition = evaluate_acute_findings(
        bundle, [{"rule_id": "SUSPECTED_DVT", "state": "UNCERTAIN", "currency": "CURRENT_UNRESOLVED"}]
    )
    assert disposition == "HOLD"
    assert findings and findings[0].policy_rule_id == "SUSPECTED_DVT"
    # A signal the first call read as absent or historical still grades nothing.
    assert evaluate_acute_findings(bundle, [{"rule_id": "SUSPECTED_DVT", "state": "ABSENT"}])[1] == "PROCEED"
