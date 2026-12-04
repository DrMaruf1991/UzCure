"""Clinical poverty root (live staging dcc2b56, 2026-10-13, synthetic jobs 2363662f/b984cbc4 and 4df12bd4):
the server derived the conditional external exercise question ONLY for a need the registry offered no
candidate for. Retrieval offers its nearest rows for almost every need, so when Author judged every offered
row unfit the need closed NO_INTERNAL_FIT with no external evidence in hand, and the plan delivered 1-4
distinct exercises for complex cases while the later re-search reported REGISTRY_GAP_LIBRARY_ROWS_FOUND.

Invariant (owner platform specification and retrieval contract, 2026-10-13: candidate identity is not
clinical suitability; external PubMed retrieval covers gaps in internal exercise coverage): before Author,
every exercise need holds its external evidence question - Call 1's own when it wrote one, otherwise one the
server writes from Call 1's own words - whether or not the registry offered candidates. Repository first
stays in the decision: that evidence permits an authored exercise only where no offered registry row fits."""
from app.features.plan_generation.application.pipeline import registry_orchestration as ro

PLANNED = [{"query_id": "q1", "search_condition": "total knee arthroplasty", "status": "REQUIRED",
            "population": "adult", "rehabilitation_phase": "subacute"}]


def test_a_need_with_registry_candidates_still_has_its_evidence_question_before_author():
    by_need = [{"need_id": "a", "query": "stair climbing", "candidates": [{"exercise_id": "x"}]},
               {"need_id": "b", "query": "bed to chair transfer", "candidates": []}]
    derived, records = ro.conditional_exercise_questions(PLANNED, by_need)
    assert [q["query_id"] for q in derived] == ["gap:a", "gap:b"]
    by_id = {r["need_id"]: r for r in records}
    assert by_id["a"]["source"] == "server_derived" and by_id["a"]["query_id"] == "gap:a"
    assert by_id["a"]["registry_candidates"] == 1 and by_id["b"]["registry_candidates"] == 0
    assert all(q["status"] == "REQUIRED" and q["search_condition"] == "total knee arthroplasty"
               and q["need_state"] == "CLINICAL_EVIDENCE_GAP" for q in derived)


def test_call_ones_own_question_is_never_duplicated():
    planned = [*PLANNED, {"query_id": "need:a", "need_id": "a", "search_condition": "tka", "status": "CONDITIONAL"}]
    derived, records = ro.conditional_exercise_questions(
        planned, [{"need_id": "a", "query": "stairs", "candidates": [{"exercise_id": "x"}]}])
    assert derived == [] and records[0]["source"] == "assessment"
