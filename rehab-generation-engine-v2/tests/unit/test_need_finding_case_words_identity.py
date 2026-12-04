"""A need names its cited case fact, never a source document mistaken for a fact."""
from copy import deepcopy

import pytest

from app.features.plan_generation.application.review_localization import localized_review_result


def stored_result():
    return {
        "output_language": "ru",
        "case_facts": [
            {"fact_id": "case_history", "source_quote": "Наблюдение о другом состоянии."},
            {"fact_id": "fact-knee", "source_quote": "При ходьбе болит колено."},
        ],
        "findings": [{
            "finding_id": "finding-knee", "code": "REQUIRED_EVIDENCE_NOT_SEARCHED",
            "claim_path": "gap:walking", "subject": "Walking with knee pain",
            "subject_source": "evidence", "outcome": "DOCTOR_ATTENTION",
        }],
        "__meta": {"artifact": {"evidence_need_routing": [{
            "query_id": "gap:walking", "need_id": "walking",
            "origin_ids": ["case_history"], "fact_ids": ["fact-knee"],
        }]}},
    }


@pytest.mark.parametrize("language", ["ru", "uz", "uz-cyrl"])
def test_reader_sees_the_need_case_words_by_fact_identity(language):
    stored = stored_result()
    before = deepcopy(stored)
    finding = localized_review_result(stored, language)["findings"][0]
    assert finding["subject"] == "При ходьбе болит колено."
    assert finding["subject_source"] == "case"
    assert finding["finding_id"] == "finding-knee"
    assert finding["claim_path"] == "gap:walking"
    assert stored == before


def test_document_identity_is_never_used_as_a_fact_identity():
    stored = stored_result()
    stored["__meta"]["artifact"]["evidence_need_routing"][0]["fact_ids"] = ["missing-fact"]
    finding = localized_review_result(stored, "ru")["findings"][0]
    assert finding["subject"] == ""
    assert finding["subject_source"] == "evidence"


def test_old_conditional_question_can_use_its_recorded_need_closure():
    stored = stored_result()
    routing = stored["__meta"]["artifact"]["evidence_need_routing"][0]
    routing.pop("fact_ids")
    routing.pop("need_id")
    routing["conditional_need_id"] = "walking"
    stored["__meta"]["artifact"]["need_closure"] = {
        "facts": [{"fact_id": "fact-knee", "need_ids": ["walking"], "state": "need_not_served"}],
    }
    finding = localized_review_result(stored, "ru")["findings"][0]
    assert finding["subject"] == "При ходьбе болит колено."
    assert finding["subject_source"] == "case"


def test_no_relation_keeps_typed_copy_instead_of_guessing_from_a_document():
    stored = stored_result()
    stored["__meta"]["artifact"]["evidence_need_routing"][0].pop("fact_ids")
    assert localized_review_result(stored, "ru")["findings"][0]["subject"] == ""


def test_an_english_reader_keeps_the_original_evidence_subject():
    stored = stored_result()
    finding = localized_review_result(stored, "en")["findings"][0]
    assert finding["subject"] == "Walking with knee pain"
    assert finding["subject_source"] == "evidence"


def test_routing_preserves_the_explicit_need_fact_link_separately_from_documents():
    from app.features.plan_generation.application.evidence_need_routing import route_needs

    query = {"query_id": "gap:walking", "need_id": "walking", "origin_ids": ["case_history"],
             "need_state": "CLINICAL_EVIDENCE_GAP", "status": "REQUIRED"}
    need = {"need_id": "walking", "fact_ids": ["fact-knee"], "origin_ids": ["case_history"]}
    original = deepcopy((query, need))
    searches, records, _ = route_needs([query], needs=[need])
    assert searches == [query]
    assert records[0]["origin_ids"] == ["case_history"]
    assert records[0]["fact_ids"] == ["fact-knee"]
    stored = stored_result()
    stored["__meta"]["artifact"]["evidence_need_routing"] = records
    assert localized_review_result(stored, "ru")["findings"][0]["subject"] == "При ходьбе болит колено."
    assert (query, need) == original


def test_task_component_keeps_its_parent_fact_link():
    from app.features.plan_generation.application.evidence_need_routing import route_needs

    needs = [{
        "need_id": "walking", "query": "walking", "fact_ids": ["fact-knee"],
        "origin_ids": ["case_history"],
        "task_components": [{"component_id": "turn", "query": "turning while walking",
                             "origin_ids": ["case_history"]}],
    }]
    _, records, _ = route_needs([{
        "query_id": "gap:walking:turn", "need_id": "walking:turn",
        "need_state": "CLINICAL_EVIDENCE_GAP", "status": "REQUIRED", "origin_ids": ["case_history"],
    }], needs=needs)
    assert records[0]["fact_ids"] == ["fact-knee"]


def test_invalid_question_does_not_name_a_fact_as_an_accepted_need():
    stored = stored_result()
    stored["__meta"]["artifact"]["evidence_need_routing"][0]["invalid"] = True
    assert localized_review_result(stored, "ru")["findings"][0]["subject"] == ""


@pytest.mark.parametrize("second_served_by", ["exercise", "education"])
def test_conflicting_raw_need_identity_cannot_pick_an_unrelated_fact(second_served_by):
    from app.features.plan_generation.application.evidence_need_routing import route_needs

    needs = [
        {"need_id": "walking", "query": "walking", "served_by": "exercise", "fact_ids": ["fact-knee"]},
        {"need_id": "walking", "query": "other need", "served_by": second_served_by,
         "fact_ids": ["case_history"]},
    ]
    _, records, _ = route_needs([{
        "query_id": "gap:walking", "need_id": "walking", "origin_ids": ["case_history"],
        "need_state": "CLINICAL_EVIDENCE_GAP", "status": "REQUIRED",
    }], needs=needs)
    stored = stored_result()
    stored["__meta"]["artifact"]["evidence_need_routing"] = records
    assert localized_review_result(stored, "ru")["findings"][0]["subject"] == ""


def test_conflicting_parent_identity_cannot_name_a_task_component():
    from app.features.plan_generation.application.evidence_need_routing import route_needs

    needs = [
        {"need_id": "walking", "query": "walking", "fact_ids": ["fact-knee"],
         "task_components": [{"component_id": "turn", "query": "turning"}]},
        {"need_id": "walking", "query": "different need", "fact_ids": ["case_history"],
         "task_components": [{"component_id": "turn", "query": "different turn"}]},
    ]
    _, records, _ = route_needs([{
        "query_id": "gap:walking", "need_id": "walking:turn",
        "need_state": "CLINICAL_EVIDENCE_GAP", "status": "REQUIRED",
    }], needs=needs)
    assert not records[0]["fact_ids"]


def test_different_needs_reusing_a_query_identity_keep_separate_fact_links():
    from app.features.plan_generation.application.evidence_need_routing import route_needs

    needs = [{"need_id": "walking", "query": "walking", "fact_ids": ["fact-knee"]},
             {"need_id": "other", "query": "other", "fact_ids": ["case_history"]}]
    queries = [{"query_id": "same-question", "need_id": need["need_id"],
                "need_state": "CLINICAL_EVIDENCE_GAP", "status": "REQUIRED"} for need in needs]
    _, records, _ = route_needs(queries, needs=needs)
    assert len(records) == 2
    assert [r["query_id"] for r in records] == ["same-question", "same-question~2"]
    assert [r["fact_ids"] for r in records] == [["fact-knee"], ["case_history"]]
