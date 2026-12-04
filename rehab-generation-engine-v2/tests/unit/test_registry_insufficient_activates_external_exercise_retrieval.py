"""EXT: an exercise need without an internal fit is searched externally before AUTHOR.

SYMPTOM (staging hip 092c21f0, 2026-10-10): the Author closed chair_transfer
NO_INTERNAL_FIT, the run made 0 external exercise searches for it, and the
doctor was told "no published source found for it supported an exercise"
(REGISTRY_GAP_EXERCISE_WITHHELD, reason `no_supported_external_exercise`).
TKA 8b29f360 recorded every need's conditional question as `planned: False`.

ROOT: the conditional external exercise question existed only if Call 1 wrote
a literal `gap:<need_id>` evidence question (candidate_pipeline
_plan_evidence_searches; the prompt asked for it, nothing derived it), and the
post-Author continuation that once searched gaps was removed (1cb7842) to keep
three calls. The gap reason was a constant, not the search receipt.

INVARIANT (principle step 3): registry insufficient -> external retrieval,
never model memory. Every exercise need gets its conditional exercise question
BEFORE AUTHOR - Call 1's when it wrote one (linked by need_id or the gap id),
otherwise one the server derives from Call 1's own need query and condition -
under the existing evidence cap and window, with no extra LLM call. A need that
ends without an exercise is named with the reason its search receipt states.
"""

from __future__ import annotations

from tests.unit import e4_case_harness as h
from tests.unit.test_orchestrator_registry_first_end_to_end import _PubMedTransport, _ledger_schema  # noqa: F401


def _no_fit_for_quads(value, req, state):
    """The author judges the offered quadriceps rows unfit and writes no external exercise."""
    for row in value["need_decisions"]:
        if row["need_id"] == "n-quads":
            row.update(decision="NO_INTERNAL_FIT", registry_id=None, reason="offered rows do not fit",
                       external_query={"condition": "hip arthroplasty", "intervention": "quadriceps strengthening",
                                       "search_condition": "hip arthroplasty", "search_intervention": "quadriceps"})
    exercises = value["plan"]["phases"][0]["exercises"]
    keep = [i for i, e in enumerate(exercises) if e.get("need_id") != "n-quads"]
    value["plan"]["phases"][0]["exercises"] = [exercises[i] for i in keep]
    value["statements"] = [s for s in value["statements"] if not s["claim_path"].startswith("phases.")] + [
        s for s in __import__("tests.bench.candidate_hooks", fromlist=["x"]).statements_for_plan_exercises(
            "case_history", 1, len(keep))]
    return value


import pytest  # noqa: E402


@pytest.fixture
def quads_unmatched(monkeypatch):
    """The registry offers no candidate for n-quads (R-B1, P8: only such a need derives an
    external exercise search; with candidates the repository is used first)."""
    from tests.unit.test_orchestrator_registry_first_end_to_end import _OrchestratorRepo

    original = _OrchestratorRepo.registry_by_need

    async def registry_by_need(self, **kwargs):
        result = await original(self, **kwargs)
        for need in result["needs"]:
            if need.get("need_id") == "n-quads":
                need["candidates"] = []
        return result

    monkeypatch.setattr(_OrchestratorRepo, "registry_by_need", registry_by_need)


def _conditional(outcome, need_id):
    return next(r for r in outcome.registry_targeting["conditional_evidence"] if r["need_id"] == need_id)


def test_a_need_call_one_planned_no_question_for_is_searched_externally_before_author(quads_unmatched):
    outcome, provider, repo, state, rows = h.run("extderive", author_edit=_no_fit_for_quads)
    assert outcome.artifact is not None, (outcome.disposition, outcome.failure, outcome.findings[-3:])
    # the search ran, before the one Author call, with Call 1's own need words
    assert any("quadriceps setting" in intervention for _, intervention in _PubMedTransport.searches), \
        _PubMedTransport.searches
    assert any("gap:n-quads" in row["query_ids"] for row in state["author_payload"]["evidence"])
    record = _conditional(outcome, "n-quads")
    assert record["query_id"] == "gap:n-quads" and record["source"] == "server_derived"
    # three physical calls: retrieval is not an LLM call
    assert h.stages(provider) == [
        "assess_patient_context", "author_grounded_rehabilitation_plan", "verify_complete_artifact"]
    assert len(rows) == 3
    # REWRITTEN 2026-10-11 (merge with E5 FIT-2): the internal re-search found a row
    # (BENCH-EX-0000) the author was never offered for this need, so the doctor reads
    # that row - it outranks "external evidence did not support". The external search
    # above still ran and is recorded; the receipt path is tested without the re-search
    # result in test_the_doctor_reads_the_receipt_on_the_row_in_every_language.
    # REWRITTEN 2026-10-12 (R-B1, P8): the need is now one the registry offered nothing
    # for (fixture quads_unmatched), so the need closes on its external search receipt.
    withheld = {g["need_id"]: g for g in outcome.registry_targeting["gaps_withheld"]}
    assert withheld["n-quads"]["reason"] == "external_evidence_did_not_support", withheld
    assert record["planned"] is True


def test_an_exercise_need_search_runs_beside_the_cap(quads_unmatched):
    """REWRITTEN 2026-10-11 (P3, owner: external retrieval is core, not optional fallback).
    The test before this asserted that a cap of 1 left the quadriceps need unsearched and
    named it "external_search_capped": the need's exercise was then absent from the plan
    with no search behind it. A registry-gap exercise question is searched beside the cap,
    as the safety-domain questions are; the cap still bounds the ordinary questions."""
    def cap(pipeline):
        pipeline._max_evidence_queries = 1

    outcome, provider, repo, state, rows = h.run("extcap", author_edit=_no_fit_for_quads, configure=cap)
    assert outcome.artifact is not None, (outcome.disposition, outcome.failure)
    assert any("quadriceps setting" in i for _, i in _PubMedTransport.searches)
    withheld = {g["need_id"]: g["reason"] for g in outcome.registry_targeting["gaps_withheld"]}
    assert withheld["n-quads"] != "external_search_capped", withheld
    assert len(rows) == 3


def test_call_ones_own_question_linked_by_need_id_is_used_not_duplicated(quads_unmatched):
    def own_question(value, source):
        query = dict(value["evidence_queries"][0])
        query.update(query_id="ex-walk", need_id="n-walk", intervention="sit to stand training",
                     search_intervention="sit to stand", status="REQUIRED")
        value["evidence_queries"].append(query)

    outcome, provider, repo, state, rows = h.run("extown", assess_edit=own_question)
    assert outcome.artifact is not None, (outcome.disposition, outcome.failure, outcome.findings[-3:])
    walk = _conditional(outcome, "n-walk")
    assert walk["query_id"] == "ex-walk" and walk["source"] == "assessment" and walk["planned"] is True
    assert not any("gap:n-walk" in row["query_ids"] for row in state["author_payload"]["evidence"])
    assert _conditional(outcome, "n-quads")["source"] == "server_derived"


def test_under_the_staging_evidence_contract_the_derived_question_is_routed_and_a_served_need_is_not_an_open_requirement(quads_unmatched):
    """typed-v1 / required-only (policy 2026-10-03.staging): the derived question
    is a CLINICAL_EVIDENCE_GAP routed to external search; a conditional question
    whose need a delivered registry exercise serves is not an unresolved intake
    requirement (it was a contingency the author did not need)."""
    outcome, provider, repo, state, rows = h.run("exttyped", typed=True, author_edit=_no_fit_for_quads)
    assert outcome.artifact is not None, (outcome.disposition, outcome.failure, outcome.findings[-3:])
    routing = {r["query_id"]: r for r in outcome.evidence_need_routing}
    assert routing["gap:n-quads"]["external_search"] is True
    assert routing["gap:n-quads"]["conditional_need_id"] == "n-quads"
    assert any("quadriceps setting" in i for _, i in _PubMedTransport.searches)
    open_paths = {p for f in outcome.findings if f.get("kind") == "unresolved_intake_coverage" for p in f["paths"]}
    assert "gap:n-walk" not in open_paths
    assert len(rows) == 3


def test_the_planned_flag_states_whether_the_search_ran(quads_unmatched):
    """TKA 8b29f360 recorded `planned: False` for needs whose questions ran."""
    outcome, *_ = h.run("extplanned", author_edit=_no_fit_for_quads)
    assert _conditional(outcome, "n-quads")["planned"] is True

    def cap(pipeline):
        pipeline._max_evidence_queries = 1

    # REWRITTEN 2026-10-11 (P3): under a cap of 1 the exercise-need question still runs.
    capped, *_ = h.run("extplancap", author_edit=_no_fit_for_quads, configure=cap)
    assert _conditional(capped, "n-quads")["planned"] is True


def test_staging_recorded_question_ids_link_their_needs_and_an_unlinked_need_is_derived():
    """Shapes Call 1 wrote on staging: TKA 8b29f360 `need:stairs`; ARDS 100cedf4
    `gap:voice_communication` for the need `phone_communication` (no link)."""
    from app.features.plan_generation.application.pipeline.registry_orchestration import (
        conditional_exercise_questions,
    )

    planned = [
        {"query_id": "need:stairs", "status": "REQUIRED", "search_condition": "total knee arthroplasty",
         "condition": "total knee arthroplasty", "intervention": "stair training"},
        {"query_id": "gap:voice_communication", "status": "REQUIRED", "search_condition": "post-ICU weakness",
         "condition": "post-ICU weakness", "intervention": "voice therapy"},
    ]
    by_need = [{"need_id": "stairs", "query": "stair climbing", "candidates": [{"exercise_id": "x"}]},
               {"need_id": "phone_communication", "query": "sustained phone speaking", "candidates": [],
                "origin_ids": ["case_history"]}]
    derived, records = conditional_exercise_questions(planned, by_need)
    by_id = {r["need_id"]: r for r in records}
    assert by_id["stairs"] == {"need_id": "stairs", "adequacy": "unknown", "query_id": "need:stairs",
                               "planned": True, "source": "assessment"}
    assert by_id["phone_communication"]["source"] == "server_derived"
    assert [q["query_id"] for q in derived] == ["gap:phone_communication"]
    question = derived[0]
    # Call 1's own words only: its need query and the condition of its first required question.
    assert question["intervention"] == "sustained phone speaking"
    assert question["search_condition"] == "total knee arthroplasty"
    assert question["status"] == "REQUIRED" and question["origin_ids"] == ["case_history"]


def test_without_a_searchable_condition_nothing_is_derived_and_the_need_says_so():
    from app.features.plan_generation.application.pipeline.registry_orchestration import (
        GAP_REASON_NOT_PLANNED,
        conditional_exercise_questions,
        conditional_gap_reasons,
    )

    derived, records = conditional_exercise_questions([], [{"need_id": "n1", "query": "stairs"}])
    assert derived == [] and records[0]["source"] == "not_derived" and records[0]["query_id"] is None
    reasons = conditional_gap_reasons(records, planned_ids=[], capped_ids=[], gaps=[], pack_query_ids=[])
    assert reasons == {"n1": GAP_REASON_NOT_PLANNED}


def test_each_receipt_is_read_from_its_own_record():
    from app.features.plan_generation.application.pipeline import registry_orchestration as ro

    records = [{"need_id": n, "query_id": f"gap:{n}"} for n in ("a", "b", "c", "d", "e")]
    reasons = ro.conditional_gap_reasons(
        records, planned_ids=["gap:c", "gap:d", "gap:e"], capped_ids=["gap:a"],
        gaps=[{"query_id": "gap:b", "reason": "timeout"}, {"query_id": "gap:c", "reason": "source_unavailable"}],
        pack_query_ids=["gap:d"],
    )
    assert reasons == {"a": ro.GAP_REASON_CAPPED, "b": ro.GAP_REASON_TIMED_OUT,
                       "c": ro.GAP_REASON_SOURCE_UNAVAILABLE, "d": ro.GAP_REASON_NOT_SUPPORTED,
                       "e": ro.GAP_REASON_NO_RESULTS}


def test_the_doctor_reads_the_receipt_on_the_row_in_every_language(monkeypatch, quads_unmatched):
    """Staging probe EXT reads `findings[].reason` on the doctor's GET; before the
    fix the row carried one constant sentence for every need.

    REWRITTEN 2026-10-11 (merge with E5 FIT-2): the internal re-search finds nothing
    new here, so the need closes on its external search receipt (with a new library
    row, FIT-2's reason takes precedence; see the test above)."""
    from app.features.plan_generation.application import candidate_pipeline

    monkeypatch.setattr(candidate_pipeline, "library_rows_found_for_gaps", lambda *a, **k: {})
    from app.features.plan_generation.application.candidate_runner import c4_findings
    from app.features.plan_generation.application.pipeline.registry_orchestration import GAP_REASONS
    from app.features.plan_generation.application.review_localization import (
        localized_review_result,
        review_detail,
    )

    outcome, *_ = h.run("extread", author_edit=_no_fit_for_quads)
    for language in ("en", "ru", "uz", "uz-Cyrl"):
        rows = [row.model_dump(mode="json") for row in c4_findings(outcome.findings, language)]
        gap = next(r for r in rows if r["code"] == "REGISTRY_GAP_EXERCISE_WITHHELD")
        assert gap["claim_path"] == "need_decisions.n-quads"
        assert gap["reason"] == "external_evidence_did_not_support"
        assert gap["detail"] == review_detail("REGISTRY_GAP_REASON_EXTERNAL_EVIDENCE_DID_NOT_SUPPORT", language)
        # No other row gains the key.
        assert all("reason" not in r for r in rows if r["code"] != "REGISTRY_GAP_EXERCISE_WITHHELD")
        # The read re-localizes from the stored row and keeps the receipt.
        read = localized_review_result({"output_language": language, "findings": [gap]})["findings"][0]
        assert read["reason"] == gap["reason"] and read["detail"] == gap["detail"]
    for reason in GAP_REASONS:
        texts = [review_detail(f"REGISTRY_GAP_REASON_{reason.upper()}", lang) for lang in ("en", "ru", "uz", "uz-Cyrl")]
        assert all(texts) and len(set(texts)) == 4, reason


def test_a_stored_row_without_a_receipt_claims_no_search():
    """Results stored before EXT have no receipt; their sentence said a published
    source was found and did not support an exercise, also for hip chair_transfer,
    which was never searched."""
    from app.features.plan_generation.application.review_localization import finding_detail

    english = finding_detail({"code": "REGISTRY_GAP_EXERCISE_WITHHELD"}, "en")
    assert "published source" not in english and "does not state whether an external search was run" in english


def test_a_case_with_only_safety_domain_questions_still_searches_every_exercise_need():
    """Staging hip 092c21f0: Call 1 wrote ten safety-domain questions and no other;
    chair_transfer must still be searched, under the condition Call 1 wrote."""
    from app.features.plan_generation.application.pipeline.registry_orchestration import (
        conditional_exercise_questions,
    )

    planned = [
        {"query_id": "safety:contraindications", "safety_domain": "contraindications", "status": "REQUIRED",
         "search_condition": "hip fracture hemiarthroplasty", "condition": "hip fracture hemiarthroplasty",
         "population": "older adults"},
        {"query_id": "safety:supplements", "safety_domain": "supplements", "status": "REQUIRED",
         "search_condition": "osteoporosis", "condition": "osteoporosis"},
    ]
    derived, records = conditional_exercise_questions(
        planned, [{"need_id": "chair_transfer", "query": "bed to chair transfer", "candidates": []}])
    assert records[0]["source"] == "server_derived"
    assert derived[0]["search_condition"] == "hip fracture hemiarthroplasty"
    assert derived[0]["intervention"] == "bed to chair transfer"
    assert not derived[0].get("safety_domain") and derived[0]["safety_question"] is False


def test_end_to_end_only_safety_questions_the_need_is_searched_before_author(quads_unmatched):
    def only_safety(value, source):
        for query in value["evidence_queries"]:
            query["safety_domain"] = "contraindications"

    outcome, provider, repo, state, rows = h.run("extsafeonly", assess_edit=only_safety,
                                                 author_edit=_no_fit_for_quads)
    assert outcome.artifact is not None, (outcome.disposition, outcome.failure, outcome.findings[-3:])
    assert any("quadriceps setting" in i for _, i in _PubMedTransport.searches), _PubMedTransport.searches
    assert _conditional(outcome, "n-quads")["planned"] is True
    assert len(rows) == 3


# ── Repository first in the decision, evidence for every need (2026-10-13; supersedes R-B1) ──


def test_a_need_with_registry_candidates_still_derives_its_external_search():
    from app.features.plan_generation.application.pipeline import registry_orchestration as ro

    planned = [{"query_id": "q1", "search_condition": "total knee arthroplasty", "status": "REQUIRED",
                "population": "adult", "rehabilitation_phase": "subacute"}]
    by_need = [{"need_id": "a", "query": "stair climbing", "candidates": [{"exercise_id": "x"}]},
               {"need_id": "b", "query": "sustained phone speaking", "candidates": [], "origin_ids": ["case_history"]},
               {"need_id": "c", "query": "sit to stand", "candidates": [{"exercise_id": "y"}, {"exercise_id": "z"}]},
               {"need_id": "d", "query": "bed to chair transfer", "candidates": []}]
    derived, records = ro.conditional_exercise_questions(planned, by_need)
    assert [q["query_id"] for q in derived] == ["gap:a", "gap:b", "gap:c", "gap:d"]
    by_id = {r["need_id"]: r for r in records}
    assert [r["need_id"] for r in records] == ["a", "b", "c", "d"]
    assert all(by_id[n]["source"] == "server_derived" and by_id[n]["query_id"] == f"gap:{n}" for n in by_id)
    assert [by_id[n]["registry_candidates"] for n in "abcd"] == [1, 0, 2, 0]
    # The derived questions keep their shape: REQUIRED, the need's own words, Call 1's condition.
    assert all(q["status"] == "REQUIRED" and q["search_condition"] == "total knee arthroplasty" for q in derived)


def test_call_ones_own_question_for_a_need_with_candidates_stays_as_written():
    from app.features.plan_generation.application.pipeline import registry_orchestration as ro

    planned = [{"query_id": "need:stairs", "search_condition": "tka", "status": "CONDITIONAL"}]
    derived, records = ro.conditional_exercise_questions(
        planned, [{"need_id": "stairs", "query": "stairs", "candidates": [{"exercise_id": "x"}]}])
    assert derived == [] and records[0]["source"] == "assessment" and records[0]["query_id"] == "need:stairs"


def test_the_case_harness_searches_externally_for_every_exercise_need():
    """The e4 case harness (its needs all carry registry candidates): every exercise need's
    evidence question reaches Author beside Call 1's own and the safety questions (2026-10-13)."""
    _PubMedTransport.searches = []
    outcome, provider, repo, state, rows = h.run("p8", author_edit=_no_fit_for_quads)
    assert outcome.artifact is not None, (outcome.disposition, outcome.failure, outcome.findings[-3:])
    records = outcome.registry_targeting["conditional_evidence"]
    assert all(r["source"] in ("server_derived", "assessment") and r["query_id"] for r in records), records
    assert all(r["planned"] or r.get("registry_candidates", 0) > 0 for r in records), records
    assert h.stages(provider) == [
        "assess_patient_context", "author_grounded_rehabilitation_plan", "verify_complete_artifact"]
