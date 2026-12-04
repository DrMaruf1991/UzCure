"""The passages layer 1's safety questions retrieved reach the verifier.

Staging, 72 h to 2026-09-29: the author cited a PMID on 12 of 329 rejected
safety leaves, the verifier was sent only cited passages (1.83 of ~19.6 rows),
and it refused 149 safety leaves as "no retrieved evidence" while the safety
questions' passages sat in the pack (320 of 494 kept, 8.5% sent). Repair and
recheck read the same cited-only subset, so 30 of 71 rechecks saw no passage.

The slice is the planner's own typed answer (a question's `safety_question`
boolean, SPEC-X5), never a clinical rule or a keyword, and it is bounded.
"""

from __future__ import annotations

from app.features.plan_generation.application import candidate_pipeline as cp


def _Article(pmid: str, query_ids: list[str], passage: str = ""):
    from app.features.plan_generation.application.ports import EvidenceArticle

    return EvidenceArticle(
        pmid=pmid, title="title " + pmid, journal="Test", year="2024",
        passage=passage or ("passage " + pmid), query_ids=tuple(query_ids),
        domain="rehabilitation", source="pubmed",
        url=f"https://pubmed.ncbi.nlm.nih.gov/{pmid}/", is_rct=True,
    )


ASSESSMENT = {
    "evidence_queries": [
        {"query_id": "q1", "domain": "gait rehabilitation"},
        {"query_id": "q2", "domain": "exercise safety and stop criteria", "safety_question": True},
        {"query_id": "q3", "domain": "anticoagulation", "safety_question": True},
    ]
}
PACK = [
    _Article("11111111", ["q1"]),  # cited by the plan
    _Article("22222222", ["q2"]),  # safety question, uncited
    _Article("33333333", ["q3"]),  # safety need, uncited
    _Article("44444444", ["q1"]),  # ordinary, uncited
]


def _pipeline() -> cp.CandidatePipeline:
    return cp.CandidatePipeline.__new__(cp.CandidatePipeline)


def _ids(rows):
    return [str(row.get("pmid") or row.get("id")) for row in rows]


def test_the_planners_safety_questions_are_read_from_its_typed_answer():
    assert cp.safety_query_ids(ASSESSMENT) == {"q2", "q3"}
    assert cp.safety_query_ids(None) == set()


def test_uncited_safety_passages_travel_after_the_cited_ones_and_nothing_else_does():
    rows, withheld = _pipeline()._verifier_evidence(
        PACK, {"11111111"}, safety_query_ids=cp.safety_query_ids(ASSESSMENT)
    )
    assert _ids(rows) == ["11111111", "22222222", "33333333"]
    assert withheld == 1, "an ordinary uncited passage is still withheld"


def test_the_safety_slice_is_bounded_and_never_cuts_a_cited_row():
    big = [_Article("11111111", ["q1"], "x" * 5000), _Article("22222222", ["q2"], "y" * 5000)]
    rows, withheld = _pipeline()._verifier_evidence(
        big, {"11111111"}, safety_query_ids={"q2"}, char_budget=6000
    )
    assert _ids(rows) == ["11111111"]
    assert withheld == 1


def test_without_safety_questions_the_trim_is_unchanged():
    rows, withheld = _pipeline()._verifier_evidence(PACK, {"11111111"})
    assert _ids(rows) == ["11111111"] and withheld == 3
