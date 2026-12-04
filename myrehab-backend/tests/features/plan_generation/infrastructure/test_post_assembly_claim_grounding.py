"""Regression proofs for the live claim-verification failure on 2026-08-28.

The deployed TKA job ``bbdc631fb26e452aa9f506a4eb055dd9`` retrieved real
abstracts but rejected every phase and safety claim.  These tests pin the two
architectural losses that occur between retrieval and verification; neither is
allowed to be repaired by weakening the verifier.
"""

from app.features.plan_generation.application.ports import EvidenceArticle
from app.features.plan_generation.infrastructure.evidence_retriever import (
    rerank_evidence_by_strength,
)


def _article(pmid: str, query_id: str) -> EvidenceArticle:
    return EvidenceArticle(
        pmid=pmid,
        title=f"Evidence for {query_id}",
        journal="Journal",
        year="2026",
        url=f"https://pubmed.ncbi.nlm.nih.gov/{pmid}/",
        is_systematic_review=True,
        passage=f"Abstract passage supporting {query_id}",
        domain="safety_policy",
        query_ids=(query_id,),
    )


def test_prompt_cap_preserves_at_least_one_article_for_every_evidence_need() -> None:
    """Seven safety queries sharing one domain must not collapse to two slots."""

    query_ids = [f"q{i}" for i in range(1, 8)]
    articles = [_article(str(100 + i), query_id) for i, query_id in enumerate(query_ids)]

    kept = rerank_evidence_by_strength(articles, top_n=4)

    covered = {query_id for article in kept for query_id in article.query_ids}
    assert covered == set(query_ids)
