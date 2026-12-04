"""Identifiers layer 1 finds inside an authorised field are quarantined, not fatal.

Staging job 7e1cebfe (2026-09-05, golden case 1, no patient name anywhere):
layer 1 classified three fields as DIRECT_IDENTIFIER and the run BLOCKED after
the case had already been dispatched. The bundle had authorised the `case`
field before dispatch; what the model reports about sub-fields inside it is
acted on exactly — the facts are withheld from layers 2 and 3 and the
quarantine is recorded — and the clinical work proceeds.
"""
from __future__ import annotations

import copy
import json

from tests.bench import candidate_hooks as h
from tests.bench.candidate import BENCH_POLICY_PAYLOAD
from tests.unit.test_codex_candidate_findings_wave2_2026_09_05 import Capture, run
from tests.never_fail_support import no_authored_content


def _assess_with_identifier_rows(req, value):
    value = h.assess(req, value)
    # The privacy key is the fact's classified sub-field (`field`); the
    # category is a record code (fact_categories.py) and plays no part here.
    value["facts"].append({**value["facts"][0], "category": "social_history", "field": "occupation", "value": "retired teacher"})
    value["facts"].append({**value["facts"][0], "category": "demographics", "field": "dates", "value": "[DATE]"})
    value["field_classifications"] = [
        {"field": "diagnosis", "classification": "CLINICAL_REQUIRED"},
        {"field": "occupation", "classification": "DIRECT_IDENTIFIER"},
        {"field": "dates", "classification": "UNKNOWN_CLASSIFICATION"},
        # A model relabelling the dispatched case field is overruled by the bundle.
        {"field": "case", "classification": "DIRECT_IDENTIFIER"},
    ]
    return value


def test_identifier_subfields_are_withheld_downstream_and_the_run_proceeds():
    o, p = run(assess=_assess_with_identifier_rows)
    assert o.disposition == "PROCEED", (o.failure, o.findings[:3])
    assert sorted(o.privacy_quarantined) == ["dates", "occupation"]
    kinds = {f.get("rule_kind") for f in o.findings}
    assert "PRIVACY_FIELD_QUARANTINED" in kinds
    # Nothing under the quarantined fields reached the author or the verifier.
    downstream = [r for r in p.requests if r.generation_stage != "assess_patient_context"]
    assert downstream, "layers 2 and 3 must have run"
    for req in downstream:
        sent = (req.user_message or "") + json.dumps(req.system or [], ensure_ascii=False)
        assert "retired teacher" not in sent
        assert '"field": "occupation"' not in sent


def _downstream_never_holds(provider, outcome, text):
    downstream = [r for r in provider.requests if r.generation_stage != "assess_patient_context"]
    assert downstream, "layers 2 and 3 ran"
    for req in downstream:
        sent = (req.user_message or "") + json.dumps(req.system or [], ensure_ascii=False)
        assert text not in sent
    assert text not in json.dumps(outcome.artifact, ensure_ascii=False, default=str)
    assert text not in json.dumps(outcome.findings, ensure_ascii=False, default=str)


def test_identifier_echo_in_query_metadata_is_redacted_and_the_run_goes_on():
    """NEVER-FAIL d6 (B2B): the echo is redacted before anything is searched or
    sent, re-scanned, and the run continues; nothing unredacted leaves."""
    def assessment(req, value):
        value = _assess_with_identifier_rows(req, value)
        value["evidence_queries"][0]["condition"] = "retired teacher rehabilitation"
        return value
    outcome, provider = run(assess=assessment)
    assert outcome.disposition == "PROCEED", (outcome.failure, outcome.findings[-3:])
    assert outcome.artifact is not None and outcome.artifact.get("delivery") != "DOCTOR_DRAFT"
    kinds = {row.get("kind") for row in outcome.findings}
    assert "privacy_residual_identifier_redacted" in kinds
    _downstream_never_holds(provider, outcome, "retired teacher")
    searched = json.dumps(outcome.evidence_query_audit, ensure_ascii=False, default=str)
    assert "retired teacher" not in searched


def test_a_redacted_echo_beside_an_acute_signal_still_grades_the_signal():
    def assessment(req, value):
        value = _assess_with_identifier_rows(req, value)
        value["evidence_queries"][0]["condition"] = "retired teacher rehabilitation"
        value["acute_findings"] = [
            {"rule_id": "acute-chest-pain", "state": "PRESENT", "source_ids": ["src-1"]}
        ]
        return value

    outcome, provider = run(assess=assessment)
    assert outcome.artifact is not None, (outcome.disposition, outcome.failure)
    # The gate graded the acute finding as usual (the plan carries a review state).
    assert outcome.safety_review.get("state") not in (None, "", "NORMAL"), outcome.safety_review
    _downstream_never_holds(provider, outcome, "retired teacher")


def test_an_echo_redaction_cannot_clear_still_stops_and_sends_nothing(monkeypatch):
    """Privacy stays absolute: when the re-scan still finds the value, the stop stands."""
    from app.features.plan_generation.application import partial_delivery

    monkeypatch.setattr(partial_delivery, "echoes", lambda value, values: True)

    def assessment(req, value):
        value = _assess_with_identifier_rows(req, value)
        value["evidence_queries"][0]["condition"] = "retired teacher rehabilitation"
        return value

    outcome, provider = run(assess=assessment)
    assert outcome.disposition == "BLOCK" and len(provider.requests) == 1
    assert "PRIVACY_RESIDUAL_IDENTIFIER" in {row.get("rule_kind") for row in outcome.findings}
    assert no_authored_content(outcome.artifact)


def test_a_direct_identifier_the_bundle_names_still_blocks_before_dispatch():
    # Unchanged control: the bundle's own classification of a dispatched field
    # is enforced before the first byte leaves (Codex finding 7b).
    from tests.unit.test_codex_candidate_findings_2026_09_05 import (
        test_a_field_the_bundle_classifies_as_not_allowed_blocks_before_dispatch,
    )

    class _Hooks(dict):
        pass

    hooks = _Hooks(h.HOOKS)
    test_a_field_the_bundle_classifies_as_not_allowed_blocks_before_dispatch(hooks)
