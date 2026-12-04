"""A contradiction kind the bundle did not name follows the bundle's default.

FOUND ON THE RUNNING SYSTEM, in the live policy bundle staging actually serves
(`PLAN_V3_POLICY_BUNDLE`, `uzcure-rehab-policy/2026-09-05-draft`):

    "contradiction_policy": {
        "laterality": "HOLD", "medication": "HOLD",
        "diagnosis": "HOLD", "default": "HOLD"
    }

THE `default` ENTRY IS DEAD CONFIG. `evaluate_contradictions` and
`contradiction_disposition` both read
`bundle.contradiction_policy.get(kind, "HOLD")` — a LITERAL, so the bundle's own
default is consulted only if a contradiction's kind is the word "default". That
is config saying one thing while the running system does another, and it means
the policy owner cannot soften or tighten the unnamed case at all.

IT MATTERS BECAUSE THE MODEL COINS ITS OWN KINDS. Staging job e657a9f1
(2026-09-07) reported `medication_record_conflict`, `medication_dose_conflict`
and `medication_duration_conflict`; the bundle names `medication`. Not one of
those three was graded by the policy — each fell to the hardcoded HOLD, and the
generation stopped.

The engine still never softens on its own: an unknown kind with no default
configured still holds, and `stricter` still refuses an unrecognised value.
"""

from __future__ import annotations

import pytest

from app.features.plan_generation.policy.bundle import bundle_from_payload
from app.features.plan_generation.policy.engine import (
    contradiction_disposition,
    evaluate_contradictions,
)

BASE = {
    "policy_version": "test/1",
    "effective_date": "2026-09-07",
    "approved_by": "test",
    "schema_version": "rehab-policy-bundle/1.0.0",
}


def _bundle(policy):
    return bundle_from_payload({**BASE, "contradiction_policy": policy})


UNNAMED = [{"kind": "medication_dose_conflict", "first_source_id": "case_history",
            "second_source_id": "patient360:medication:13"}]


def test_an_unnamed_kind_follows_the_bundles_default():
    """THE REPRODUCTION. The bundle says PROCEED for anything it did not name,
    and the engine must obey it."""
    bundle = _bundle({"laterality": "HOLD", "default": "PROCEED"})
    assert contradiction_disposition(bundle, UNNAMED) == "PROCEED"


def test_the_unnamed_kind_is_still_reported_to_the_doctor():
    """Softening the disposition never silences the finding. The doctor still
    reads what disagreed with what."""
    bundle = _bundle({"default": "PROCEED"})
    findings = evaluate_contradictions(bundle, UNNAMED)
    assert len(findings) == 1
    assert findings[0].rule_kind == "FACT_CONTRADICTION"
    assert "patient360:medication:13" in findings[0].detail
    assert "PROCEED" in findings[0].detail, "the finding states the policy it was graded by"


def test_a_named_kind_still_wins_over_the_default():
    bundle = _bundle({"medication_dose_conflict": "HOLD", "default": "PROCEED"})
    assert contradiction_disposition(bundle, UNNAMED) == "HOLD"


def test_with_no_default_configured_an_unknown_kind_still_holds():
    """The engine never softens on its own. A bundle that says nothing about the
    unnamed case gets the strict behaviour it has always had."""
    assert contradiction_disposition(_bundle({"laterality": "HOLD"}), UNNAMED) == "HOLD"
    assert contradiction_disposition(_bundle({}), UNNAMED) == "HOLD"


def test_an_unrecognised_default_is_not_a_licence_to_proceed():
    with pytest.raises(Exception):
        _bundle({"default": "CARRY_ON"})


def test_the_clinician_addendum_still_supersedes_everything():
    """A conflict where one side is the clinician's attested addendum is
    disclosed, not held, whatever the default says."""
    bundle = _bundle({"default": "HOLD"})
    rows = [{"kind": "diagnosis", "first_source_id": "clinical_context_update",
             "second_source_id": "case_history"}]
    assert contradiction_disposition(bundle, rows) == "PROCEED"
    assert evaluate_contradictions(bundle, rows)[0].rule_kind == "FACT_SUPERSEDED_BY_CLINICIAN"
