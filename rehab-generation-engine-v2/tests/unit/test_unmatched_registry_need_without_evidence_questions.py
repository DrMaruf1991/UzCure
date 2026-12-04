"""An empty Assess literature plan cannot suppress a proven internal registry gap.

The minimum-evidence contract admits no literature questions. Each source-bound
exercise need still needs conditional evidence before Author: offered candidate
identity is not clinical suitability, which the single Author call judges.
The server searches only the assessed task, invents no diagnosis or other need,
and the existing transport deduplicates identical questions.
"""

from tests.unit import e4_case_harness as h
from tests.unit.test_orchestrator_registry_first_end_to_end import (
    _ledger_schema,  # noqa: F401
    _OrchestratorRepo,
    _PubMedTransport,
)


def test_an_unmatched_source_bound_need_is_searched_when_assess_plans_no_literature(monkeypatch):
    original = _OrchestratorRepo.registry_by_need

    async def registry_by_need(self, **kwargs):
        result = await original(self, **kwargs)
        for need in result["needs"]:
            if need["need_id"] == "n-quads":
                need["candidates"] = []
        return result

    monkeypatch.setattr(_OrchestratorRepo, "registry_by_need", registry_by_need)

    def no_questions(value, source):
        value["evidence_queries"] = []

    outcome, provider, _repo, state, ledger = h.run(
        "unmatched-no-questions", typed=True, assess_edit=no_questions
    )

    assert state["assessment"]["evidence_queries"] == []
    assert state["offered"]["n-quads"] == []
    assert state["offered"]["n-walk"], "Candidate identity is not proof of clinical suitability"
    assert _PubMedTransport.searches == [("sit to stand from chair", ""), ("quadriceps setting", "")], (
        "No model-authored condition exists, so the exact assessed need is the entire query",
        _PubMedTransport.searches,
    )
    assert any("gap:n-quads" in row["query_ids"] for row in state["author_payload"]["evidence"])
    assert any("gap:n-walk" in row["query_ids"] for row in state["author_payload"]["evidence"])
    conditional = {row["need_id"]: row for row in outcome.registry_targeting["conditional_evidence"]}
    assert conditional["n-quads"]["planned"] is True
    assert conditional["n-walk"]["planned"] is True
    routing = next(row for row in outcome.evidence_need_routing if row["query_id"] == "gap:n-quads")
    assert routing["need_id"] == "n-quads" and routing["fact_ids"] == ["fact-03"]
    assert routing["origin_ids"] == ["case_history"], "Source identities must stay separate from need facts"
    assert h.stages(provider) == [
        "assess_patient_context", "author_grounded_rehabilitation_plan", "verify_complete_artifact"
    ]
    assert len(ledger) == 3


def test_offered_rows_rejected_by_author_still_have_external_evidence_before_author():
    from tests.unit.test_registry_insufficient_activates_external_exercise_retrieval import _no_fit_for_quads

    def no_questions(value, source):
        value["evidence_queries"] = []

    outcome, provider, repo, state, ledger = h.run(
        "offered-rejected-no-questions", typed=True, assess_edit=no_questions,
        author_edit=_no_fit_for_quads,
    )

    assert state["offered"]["n-quads"], "Candidate identity must not be treated as clinical suitability"
    decision = next(row for row in state["authored"]["need_decisions"] if row["need_id"] == "n-quads")
    assert decision["decision"] == "NO_INTERNAL_FIT"
    assert _PubMedTransport.searches == [("sit to stand from chair", ""), ("quadriceps setting", "")]
    assert any("gap:n-quads" in row["query_ids"] for row in state["author_payload"]["evidence"])
    assert h.stages(provider) == [
        "assess_patient_context", "author_grounded_rehabilitation_plan", "verify_complete_artifact"
    ]
    assert len(ledger) == 3


def test_a_need_only_search_keeps_source_identity_and_invents_no_condition():
    from app.features.plan_generation.application.pipeline.registry_orchestration import (
        conditional_exercise_questions,
    )

    need = {"need_id": "task", "query": "Assessed task and qualifiers", "candidates": [],
            "origin_ids": ["case_history", "document:4"]}
    derived, records = conditional_exercise_questions([], [need])

    assert len(derived) == 1
    question = derived[0]
    assert question["condition"] == need["query"]
    assert question["search_condition"] == "", "A task must not become an invented disease index term"
    assert question["intervention"] == question["search_intervention"] == ""
    assert question["population"] == question["rehabilitation_phase"] == ""
    assert question["drugs"] == []
    assert question["origin_ids"] == need["origin_ids"]
    assert question["status"] == "REQUIRED" and question["need_state"] == "CLINICAL_EVIDENCE_GAP"
    assert records[0]["registry_candidates"] == 0


def test_no_question_does_not_invent_an_unattributed_blank_or_unassessed_need():
    from app.features.plan_generation.application.pipeline.registry_orchestration import (
        conditional_exercise_questions,
    )

    derived, records = conditional_exercise_questions([], [
        {"need_id": "unattributed", "query": "Unattributed task", "candidates": []},
        {"need_id": "blank", "query": "   ", "origin_ids": ["case_history"], "candidates": []},
    ])

    assert derived == []
    assert all(record["planned"] is False for record in records)
    assert conditional_exercise_questions([], []) == ([], [])


def test_identical_conditional_need_topics_are_searched_once_without_losing_attribution():
    def same_task(value, source):
        value["evidence_queries"] = []
        for need in value["retrieval_needs"]:
            if need["served_by"] == "exercise":
                need["query"] = "sit to stand from chair"

    outcome, provider, repo, state, ledger = h.run(
        "same-need-topic-no-questions", typed=True, assess_edit=same_task,
    )

    assert _PubMedTransport.searches == [("sit to stand from chair", "")]
    assert len(state["author_payload"]["evidence"]) == 1
    assert set(state["author_payload"]["evidence"][0]["query_ids"]) == {"gap:n-walk", "gap:n-quads"}
    assert {row["query_id"] for row in outcome.evidence_need_routing} == {"gap:n-walk", "gap:n-quads"}
    assert h.stages(provider) == [
        "assess_patient_context", "author_grounded_rehabilitation_plan", "verify_complete_artifact"
    ]
    assert len(ledger) == 3
