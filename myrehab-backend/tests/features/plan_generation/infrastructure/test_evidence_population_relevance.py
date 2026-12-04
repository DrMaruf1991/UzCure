from app.features.plan_generation.application.ports import EvidenceArticle
from app.features.plan_generation.infrastructure.evidence_retriever import (
    evidence_title_matches_query,
)


def _article(title):
    return EvidenceArticle("1", title, "J", "2026", "https://pubmed/1")


def test_rejects_cross_population_title():
    assert not evidence_title_matches_query(
        _article("Knee osteoarthritis exercise in healthy older adults"),
        "Parkinson disease orthostatic hypotension safety",
    )


def test_accepts_diagnosis_specific_title():
    assert evidence_title_matches_query(
        _article("Orthostatic hypotension in Parkinson disease"),
        "Parkinson disease orthostatic hypotension safety",
    )
