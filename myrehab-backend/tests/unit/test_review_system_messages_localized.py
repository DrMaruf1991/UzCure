from copy import deepcopy

import pytest

from app.features.plan_generation.api.routes import operator_free_result


def _stored(language):
    return {
        "output_language": language,
        "findings": [{"finding_id": "stable-id", "code": "TIMELINE_AWAITING_DOCTOR",
                      "message_key": "finding.TIMELINE_AWAITING_DOCTOR", "claim_path": "plan_metadata.total_duration_weeks",
                      "detail": "the programme length was not independently verified (: author:UNSUPPORTED)",
                      "subject": "1", "subject_source": "plan"}],
        "case_facts": [{"source_quote": "Sex/gender (as recorded): female", "value": "Женщина"}],
    }


@pytest.mark.parametrize("language,expected", [("ru", "Продолжительность"), ("uz", "Davomiylik"), ("uz-cyrl", "Давомийлик")])
def test_existing_stored_system_finding_localizes_by_code_without_mutating_source(language, expected):
    stored = _stored(language)
    original = deepcopy(stored)
    public = operator_free_result(stored)
    assert expected in public["findings"][0]["detail"]
    assert "programme length" not in public["findings"][0]["detail"]
    assert public["findings"][0]["finding_id"] == "stable-id"
    assert public["findings"][0]["detail_language"] == language
    assert public["case_facts"] == original["case_facts"]
    assert stored == original


@pytest.mark.parametrize("language", ["en", "ru", "uz", "uz-cyrl"])
@pytest.mark.parametrize("kind", ["timeline_awaiting_doctor", "unrepaired_claims_withheld", "fact_source_quote_aligned", "undisclosed_empty_sections"])
def test_captured_kinds_are_localized_at_producer_with_identical_decision_identity(language, kind):
    from app.features.plan_generation.application.candidate_runner import c4_findings
    from app.features.plan_generation.application.review_localization import review_detail
    raw = [{"kind": kind, "detail": "Recorded operator explanation", "paths": ["phases.0.exercises.0"],
            "subjects": {"phases.0.exercises.0": {"text": "Тренировка перемещений", "source": "plan"}}}]
    original = deepcopy(raw)
    reference = c4_findings(raw)[0]
    rendered = c4_findings(raw, language)[0]
    assert rendered.detail == review_detail(kind, language)
    assert rendered.finding_id == reference.finding_id
    assert rendered.claim_path == reference.claim_path
    assert rendered.subject == reference.subject
    assert raw == original


@pytest.mark.parametrize("language", ["en", "ru", "uz", "uz-cyrl"])
def test_draft_reason_gets_readable_typed_detail_without_erasing_audit_code(language):
    from app.features.plan_generation.application.review_localization import localized_review_result, draft_reason_detail
    result = _stored(language)
    result["__meta"] = {"artifact": {"exercise_drafts": {"phases.0.exercises.0": {
        "registry_id": "EX-1", "reason": "repair:REGISTRY_BINDING_DROPPED", "verdict": "UNSUPPORTED"}}}}
    original = deepcopy(result)
    public = localized_review_result(result)
    row = public["__meta"]["artifact"]["exercise_drafts"]["phases.0.exercises.0"]
    assert row["reason_detail"] == draft_reason_detail("repair:REGISTRY_BINDING_DROPPED", language)
    assert row["reason"] == "repair:REGISTRY_BINDING_DROPPED"
    assert row["reason_message_key"] == "finding.EXERCISE_AWAITING_DOCTOR"
    assert result == original


def test_clinical_constraints_unknown_kinds_and_original_quotes_are_not_translated():
    from app.features.plan_generation.application.review_localization import localized_review_result
    stored = _stored("uz-cyrl")
    stored["findings"] = [{"code": "CLINICAL_PROPOSAL_AWAITING_DOCTOR", "detail": "Actual authored missing support: 36 kg", "subject": "Original quote"}]
    assert localized_review_result(stored) == stored


@pytest.mark.parametrize("language", ["en", "ru", "uz", "uz-cyrl"])
def test_typed_proposal_prefix_localizes_but_all_authored_requirements_survive(language):
    from app.features.plan_generation.application.candidate_runner import c4_findings
    from app.features.plan_generation.application.review_localization import localized_review_result, review_detail
    requirements = ["Joriy yelka harakati cheklovlari", "36 kg " + "source detail " * 80]
    raw = [{"kind": "clinical_proposal_awaiting_doctor", "detail": "Operator context unchanged",
            "paths": ["phases.0.exercises.0"], "delivered_paths": {"phases.0.exercises.0": "phases.0.exercises.0"},
            "review_requirements": requirements}]
    finding = c4_findings(raw, language)[0]
    assert finding.detail.startswith(review_detail("CLINICAL_PROPOSAL_AWAITING_DOCTOR", language))
    assert all(value in finding.detail for value in requirements)
    stored = {"output_language": language, "findings": [finding.model_dump()], "__meta": {"artifact": {
        "doctor_review_proposals": {"phases.0.exercises.0": {"verified": False, "authored_constraints": [
            {"missing_support": requirements[:1], "clarification_request": requirements[1]}]}}}}}
    public = localized_review_result(stored)
    assert public["findings"][0]["detail"] == finding.detail
    assert public["findings"][0]["finding_id"] == finding.finding_id
