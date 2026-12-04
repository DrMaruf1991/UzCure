"""The evidence cap must not starve a domain the case needs.

Evidence is retrieved per domain — exercise, supplement, drug — and merged into
one pack, then `rerank_evidence_by_strength` orders it by tier, recency and PMID
and cuts it to 12 for the prompt. The comment there reasons that 12 > the
per-domain max of 10 means "no single domain can be starved".

That does not hold. `EvidenceArticle` carries no domain, so the sort cannot see
one. Three domains contribute up to 30 candidates for 12 slots, ranked purely by
publication type, and exercise rehabilitation is far richer in systematic reviews
and meta-analyses than drug-exercise interaction work. A case whose drug evidence
is RCTs loses every slot to exercise SRs.

Measured on the deployed system: a post-THA case with amlodipine, metformin and
alendronate, complete prescription data, 12 articles retrieved and
`drug_interactions: []` — interactions require RETRIEVED_EVIDENCE support by
design, so evidence that never reaches the prompt is evidence that cannot ground
an interaction.
"""

from __future__ import annotations

from app.features.plan_generation.application.ports import EvidenceArticle
from app.features.plan_generation.infrastructure.evidence_retriever import (
    rerank_evidence_by_strength,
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


# What a real merge looks like for a patient on medication: exercise
# rehabilitation is rich in systematic reviews; drug-exercise interaction work is
# mostly trials.
EXERCISE = [_article(f"1{i:03d}", domain="exercise", year="2024", sr=True) for i in range(10)]
DRUG = [_article(f"2{i:03d}", domain="drug", year="2023", rct=True) for i in range(10)]
SUPPLEMENT = [_article(f"3{i:03d}", domain="supplement", year="2022", rct=True) for i in range(5)]


def _domains(pack):
    return {a.domain for a in pack}


def test_the_drug_domain_survives_the_cap() -> None:
    kept = rerank_evidence_by_strength(EXERCISE + DRUG, top_n=12)
    assert "drug" in _domains(kept), (
        "every slot went to exercise; a patient's drug evidence never reaches the prompt"
    )


def test_every_requested_domain_survives_the_cap() -> None:
    kept = rerank_evidence_by_strength(EXERCISE + DRUG + SUPPLEMENT, top_n=12)
    assert _domains(kept) == {"exercise", "drug", "supplement"}


def test_the_cap_is_still_respected() -> None:
    assert len(rerank_evidence_by_strength(EXERCISE + DRUG + SUPPLEMENT, top_n=12)) == 12


def test_the_strongest_of_each_domain_is_what_is_kept() -> None:
    """Sharing slots must not mean keeping weak evidence over strong."""
    weak = _article("2999", domain="drug", year="2001")
    strong = _article("2001", domain="drug", year="2024", sr=True)
    kept = rerank_evidence_by_strength(EXERCISE + [weak, strong], top_n=12)
    drug_pmids = [a.pmid for a in kept if a.domain == "drug"]
    assert "2001" in drug_pmids
    assert drug_pmids[0] == "2001"


def test_a_single_domain_pack_is_unchanged() -> None:
    """No case has fewer articles than before because of domain sharing."""
    kept = rerank_evidence_by_strength(EXERCISE, top_n=12)
    assert len(kept) == 10
    assert [a.pmid for a in kept] == [a.pmid for a in EXERCISE]


def test_ordering_stays_deterministic() -> None:
    """Reproducible audit ids depend on this."""
    pack = EXERCISE + DRUG + SUPPLEMENT
    first = [a.pmid for a in rerank_evidence_by_strength(pack, top_n=12)]
    shuffled = pack[::-1]
    assert [a.pmid for a in rerank_evidence_by_strength(shuffled, top_n=12)] == first


def test_articles_without_a_domain_still_rank() -> None:
    """Older cached rows carry no domain and must not be dropped."""
    legacy = EvidenceArticle(
        pmid="4000", title="legacy", journal="J", year="2024",
        url="https://pubmed.ncbi.nlm.nih.gov/4000/", is_meta_analysis=True,
    )
    kept = rerank_evidence_by_strength([legacy] + DRUG, top_n=12)
    assert "4000" in [a.pmid for a in kept]


def test_no_cap_returns_everything_ordered() -> None:
    kept = rerank_evidence_by_strength(EXERCISE + DRUG, top_n=None)
    assert len(kept) == 20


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
