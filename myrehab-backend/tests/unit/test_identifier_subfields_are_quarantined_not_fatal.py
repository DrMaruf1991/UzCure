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


def test_identifier_echo_in_query_metadata_blocks_before_more_disclosure():
    def assessment(req, value):
        value = _assess_with_identifier_rows(req, value)
        value["evidence_queries"][0]["condition"] = "retired teacher rehabilitation"
        return value
    outcome, provider = run(assess=assessment)
    assert outcome.disposition == "BLOCK"
    assert outcome.artifact is None
    assert len(provider.requests) == 1
    assert "PRIVACY_RESIDUAL_IDENTIFIER" in {row.get("rule_kind") for row in outcome.findings}


def test_a_residual_identifier_stop_still_names_a_present_acute_signal():
    """R1: the residual-identifier stop BLOCKs before the gate grades layer 1's
    acute findings. The policy grades them deterministically first, so the stop
    is a clinical one in fixed text, carrying no assessment content."""
    from app.features.plan_generation.application.candidate_runner import (
        CandidateHeld,
        to_generation_outcome,
    )
    from app.services.generation_episode import public_failure

    def assessment(req, value):
        value = _assess_with_identifier_rows(req, value)
        value["evidence_queries"][0]["condition"] = "retired teacher rehabilitation"
        value["acute_findings"] = [
            {"rule_id": "acute-chest-pain", "state": "PRESENT", "source_ids": ["src-1"]}
        ]
        return value

    outcome, provider = run(assess=assessment)
    assert outcome.disposition == "BLOCK" and len(provider.requests) == 1
    kinds = [row.get("rule_kind") for row in outcome.findings]
    assert "PRIVACY_RESIDUAL_IDENTIFIER" in kinds
    assert {"rule_kind": "ACUTE_SIGNAL_PRESENT"} in outcome.findings  # codes only
    try:
        to_generation_outcome(outcome, "en")
    except CandidateHeld as held:
        assert held.code == "CANDIDATE_HELD:ACUTE_SIGNAL_UNDER_PRIVACY_STOP"
        assert public_failure("failed", held.code) == ("clinical", False)
        assert held.message.startswith("An acute-danger signal in this case needs clinical")
        assert "retired teacher" not in held.message and "acute-chest-pain" not in held.message
    else:
        raise AssertionError("the stop must raise")


def test_a_residual_identifier_stop_without_an_acute_signal_stays_technical():
    from app.features.plan_generation.application.candidate_runner import (
        CandidateTechnicalFailure,
        to_generation_outcome,
    )

    def assessment(req, value):
        value = _assess_with_identifier_rows(req, value)
        value["evidence_queries"][0]["condition"] = "retired teacher rehabilitation"
        return value

    outcome, _ = run(assess=assessment)
    assert "ACUTE_SIGNAL_PRESENT" not in {row.get("rule_kind") for row in outcome.findings}
    try:
        to_generation_outcome(outcome, "en")
    except CandidateTechnicalFailure as failed:
        assert failed.code == "CANDIDATE_TECHNICAL_FAILURE:unknown_privacy_classification"
    else:
        raise AssertionError("the stop must raise")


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
