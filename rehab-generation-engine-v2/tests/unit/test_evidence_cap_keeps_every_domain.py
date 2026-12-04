"""The evidence cap must not starve a domain the case needs.

Evidence is retrieved per question — exercise, supplement, drug — and the
prompt keeps 12 articles. The first cap sorted the merged pack by publication
type and recency, which is domain-blind: exercise rehabilitation is far richer
in systematic reviews than drug-exercise interaction work, so a case whose drug
evidence is RCTs lost every slot to exercise reviews.

Measured on the deployed system: a post-THA case with amlodipine, metformin and
alendronate, complete prescription data, 12 articles retrieved and
`drug_interactions: []` — interactions require RETRIEVED_EVIDENCE support by
design, so evidence that never reaches the prompt is evidence that cannot ground
an interaction.

The cap is now `select_by_relevance_rank` (EV-7): one ranked answer per
question, rank 1 of every question first. These pin that the guarantee
survived the change of cap.
"""

from __future__ import annotations

from app.features.plan_generation.application.ports import EvidenceArticle
from app.features.plan_generation.infrastructure.evidence_retriever import (
    select_by_relevance_rank,
)


def _article(pmid: str, *, domain: str, year: str, sr: bool = False, rct: bool = False):
    return EvidenceArticle(
        pmid=pmid,
        title=f"{domain} study {pmid}",
        journal="J Rehabil",
        year=year,
        url=f"https://pubmed.ncbi.nlm.nih.gov/{pmid}/",
        is_systematic_review=sr,
        is_meta_analysis=sr,
        is_rct=rct,
        domain=domain,
    )


# What a real retrieval looks like for a patient on medication: exercise
# rehabilitation is rich in systematic reviews; drug-exercise interaction work is
# mostly trials. One ranked answer per question.
EXERCISE = [_article(f"1{i:03d}", domain="exercise", year="2024", sr=True) for i in range(10)]
DRUG = [_article(f"2{i:03d}", domain="drug", year="2023", rct=True) for i in range(10)]
SUPPLEMENT = [_article(f"3{i:03d}", domain="supplement", year="2022", rct=True) for i in range(5)]
DOMAIN_OF = {a.pmid: a.domain for a in EXERCISE + DRUG + SUPPLEMENT}


def _domains(pmids):
    return {DOMAIN_OF[p] for p in pmids}


def test_the_drug_domain_survives_the_cap() -> None:
    kept = select_by_relevance_rank([EXERCISE, DRUG], top_n=12)
    assert "drug" in _domains(kept), (
        "every slot went to exercise; a patient's drug evidence never reaches the prompt"
    )


def test_every_requested_domain_survives_the_cap() -> None:
    kept = select_by_relevance_rank([EXERCISE, DRUG, SUPPLEMENT], top_n=12)
    assert _domains(kept) == {"exercise", "drug", "supplement"}


def test_the_cap_is_still_respected() -> None:
    assert len(select_by_relevance_rank([EXERCISE, DRUG, SUPPLEMENT], top_n=12)) == 12


def test_a_single_domain_pack_under_the_cap_is_unchanged() -> None:
    """No case has fewer articles, or a different order, because of the cap."""
    assert select_by_relevance_rank([EXERCISE], top_n=12) == [a.pmid for a in EXERCISE]


def test_the_retriever_stamps_the_domain_it_was_asked_for() -> None:
    """The floor is worthless if nothing sets the field it keys on.

    Stamped in `retrieve`, the only place that knows the query, so the three
    article constructors below it cannot disagree and a fourth cannot forget.
    """
    import asyncio

    from app.features.plan_generation.application.ports import EvidenceQuery
    from app.features.plan_generation.infrastructure.evidence_retriever import (
        PubMedEvidenceRetriever,
    )

    retriever = PubMedEvidenceRetriever.__new__(PubMedEvidenceRetriever)

    async def _unstamped(query):
        return [
            EvidenceArticle(
                pmid="9001", title="t", journal="j", year="2024",
                url="https://pubmed.ncbi.nlm.nih.gov/9001/",
            )
        ]

    retriever._retrieve_for = _unstamped
    out = asyncio.run(retriever.retrieve(EvidenceQuery(condition="hip arthroplasty", domain="drug", intervention="medication safety")))
    assert [a.domain for a in out] == ["drug"]
