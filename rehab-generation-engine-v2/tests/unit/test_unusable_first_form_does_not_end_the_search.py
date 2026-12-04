"""W3-1: a query form that returns only unusable articles must not end the PubMed search.

`_search_pubmed` stopped at the first form that returned ANY article, and dropped articles without an
abstract passage (and suppressed/retracted/decayed ones) only after the loop. A form whose articles were all
unusable therefore ended the question with an empty pack although a later form had usable evidence.
"""
import asyncio
from types import SimpleNamespace

from app.features.plan_generation.application.ports import EvidenceQuery
from app.features.plan_generation.infrastructure import evidence_retriever as er


def _article(pmid: str, abstract: str):
    return SimpleNamespace(pmid=pmid, url=f"https://pubmed.ncbi.nlm.nih.gov/{pmid}/", abstract=abstract,
                           title=f"t{pmid}", journal="j", year="2024", publication_types=(),
                           suppressed=False, decay_status="current", is_systematic_review=False,
                           is_rct=False, is_meta_analysis=False, is_guideline=False)


def _run(monkeypatch, answers):
    monkeypatch.setattr(er, "_pubmed_query_forms", lambda query: [("form a", "x", "first"), ("form b", "x", "second")])

    class _Svc:
        pass

    import app.services.rehab.pubmed_service as pubmed_service

    monkeypatch.setattr(pubmed_service, "PubMedService", _Svc)
    retriever = er.PubMedEvidenceRetriever()
    asked = []

    async def shared(svc, cand, intervention, **_kw):
        asked.append(cand)
        return answers[len(asked) - 1], SimpleNamespace(source="pubmed_live", pmids_returned=["1"], pmids_final=["1"]), False

    monkeypatch.setattr(retriever, "_shared_pubmed_search", shared)
    query = EvidenceQuery(condition="c", domain="exercise", query_id="q1", intervention="x")
    return asyncio.run(retriever._search_pubmed(query, "x")), asked


def test_an_all_unusable_first_form_falls_through_to_the_next_form(monkeypatch):
    out, asked = _run(monkeypatch, [[_article("11", "")], [_article("22", "a usable abstract passage")]])
    assert asked == ["form a", "form b"]
    assert [a.pmid for a in out] == ["22"]


def test_a_usable_first_form_still_stops_the_search(monkeypatch):
    out, asked = _run(monkeypatch, [[_article("11", "usable")], [_article("22", "also usable")]])
    assert asked == ["form a"]
    assert [a.pmid for a in out] == ["11"]
