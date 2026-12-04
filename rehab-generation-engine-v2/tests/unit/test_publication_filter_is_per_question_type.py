"""SPEC-SOURCES (a): the PubMed publication filter is per question type (B2B item 2).

Main 39ef600 searched every question under one filter: systematic review,
RCT, meta-analysis or guideline, published in the last 10 years
(pubmed_service.build_free_text_query, :645-651; the 10-year window :683),
then excluded articles older than 12 years (check_evidence_decay) and suppressed
everything but those four types whenever one was present (suppress_lower_evidence).

THE PROOF the filter excludes what adverse-event, interaction and
medication-precaution questions need: harm evidence is published as case
reports, observational / pharmacovigilance studies and older reports of a rare
reaction. The test below evaluates the term the service actually builds, with
PubMed's own [pt] / [dp] semantics, over articles of those publication types:
the default term admits none of them; the lifted term admits all of them.
Only those three safety domains are lifted; every other question keeps the
default, and the filter each search ran under is recorded in its audit.
Zero network: NCBI is a fake transport.
"""

from __future__ import annotations

import asyncio
import re
from types import SimpleNamespace

import pytest

from app.features.plan_generation.application.safety_domains import (
    ALL_TYPES_DOMAINS,
    SAFETY_DOMAINS,
    publication_scope_for,
)
from app.services.rehab.pubmed_service import (
    ALL_PUBLICATION_TYPES,
    SYSTEMATIC_RECENT,
    PubMedService,
    build_free_text_query,
)

YEAR = 2026

# Articles by PubMed publication type, the shapes harm evidence takes.
HARM_EVIDENCE = [
    {"pmid": "1", "pt": {"Case Reports"}, "year": 2021},
    {"pmid": "2", "pt": {"Observational Study"}, "year": 2019},
    {"pmid": "3", "pt": {"Journal Article", "Comparative Study"}, "year": 2018},
    {"pmid": "4", "pt": {"Case Reports"}, "year": 2009},  # an older report of a rare reaction
    {"pmid": "5", "pt": {"Letter"}, "year": 2023},
]


def _admits(term: str, article: dict) -> bool:
    """PubMed's reading of the two filter clauses: [pt] alternatives and a [dp] year range."""
    types = set(re.findall(r"([A-Za-z ]+?)\[pt\]", term))
    types = {re.sub(r"^(?:OR|AND)\s+", "", t.strip()).lower() for t in types}
    if types and not {p.lower() for p in article["pt"]} & types:
        return False
    window = re.search(r"(\d{4}):(\d{4})\[dp\]", term)
    if window and not int(window.group(1)) <= article["year"] <= int(window.group(2)):
        return False
    return True


def test_the_default_filter_excludes_every_publication_type_harm_evidence_takes():
    term = build_free_text_query("enoxaparin", "bleeding", restrict_to_rehab=False, current_year=YEAR,
                                 date_window_years=10)
    assert "systematic review[pt]" in term and f"{YEAR - 10}:{YEAR}[dp]" in term
    assert [a["pmid"] for a in HARM_EVIDENCE if _admits(term, a)] == []


def test_the_lifted_filter_admits_them_all():
    term = build_free_text_query("enoxaparin", "bleeding", restrict_to_rehab=False, current_year=YEAR,
                                 date_window_years=10, publication_scope=ALL_PUBLICATION_TYPES)
    assert "[pt]" not in term and "[dp]" not in term and "humans[MeSH]" in term
    assert [a["pmid"] for a in HARM_EVIDENCE if _admits(term, a)] == ["1", "2", "3", "4", "5"]


def test_only_the_three_harm_domains_are_lifted():
    assert ALL_TYPES_DOMAINS == {"adverse_events", "interactions", "medication_precautions"}
    searched = {f"q-{d}": d for d in SAFETY_DOMAINS}
    for domain in SAFETY_DOMAINS:
        scope = publication_scope_for({"query_id": f"q-{domain}"}, searched)
        assert scope == (ALL_PUBLICATION_TYPES if domain in ALL_TYPES_DOMAINS else SYSTEMATIC_RECENT), domain
    # An ordinary question, or a domain question that is not the searched one, keeps the default.
    assert publication_scope_for({"query_id": "q-other"}, searched) == SYSTEMATIC_RECENT


# ── the service, over a fake NCBI ─────────────────────────────────────────


class _Ncbi:
    def __init__(self):
        self.terms: list[str] = []

    async def get(self, client, url, params=None, **kwargs):
        params = params or {}
        if url.endswith("esearch.fcgi"):
            self.terms.append(params["term"])
            ids = [a["pmid"] for a in HARM_EVIDENCE + [_RCT] if _admits(params["term"], a)]
            return _Resp({"esearchresult": {"idlist": ids}})
        ids = params["id"].split(",")
        if url.endswith("esummary.fcgi"):
            rows = {a["pmid"]: {"pubtype": sorted(a["pt"]), "pubdate": f"{a['year']} Jan", "title": f"t{a['pmid']}",
                                "source": "J"} for a in HARM_EVIDENCE + [_RCT] if a["pmid"] in ids}
            return _Resp({"result": rows})
        xml = "<PubmedArticleSet>" + "".join(
            f"<PubmedArticle><MedlineCitation><PMID>{i}</PMID><Article><Abstract><AbstractText>"
            f"passage {i}</AbstractText></Abstract></Article></MedlineCitation></PubmedArticle>" for i in ids
        ) + "</PubmedArticleSet>"
        return _Resp(None, xml)


_RCT = {"pmid": "9", "pt": {"Randomized Controlled Trial"}, "year": 2024}


class _Resp:
    status_code = 200

    def __init__(self, body, text=""):
        self._body, self.text = body, text

    def raise_for_status(self):
        return None

    def json(self):
        return self._body


class _Client:
    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False


@pytest.fixture()
def ncbi(monkeypatch):
    import app.services.rehab.pubmed_service as mod

    fake = _Ncbi()
    monkeypatch.setattr(mod, "_aget_with_retry", fake.get)
    monkeypatch.setattr(mod, "_ncbi_client", lambda: _Client())
    return fake


def _search(**kwargs):
    return asyncio.run(PubMedService(db=None).search("enoxaparin", "bleeding", restrict_to_rehab=False,
                                                     allow_widening=False, **kwargs))


def test_a_lifted_search_keeps_case_reports_old_reports_and_no_suppression(ncbi):
    articles, audit = _search(publication_scope=ALL_PUBLICATION_TYPES)
    assert sorted(a.pmid for a in articles) == ["1", "2", "3", "4", "5", "9"]
    assert audit.publication_scope == ALL_PUBLICATION_TYPES and not audit.pmids_suppressed
    assert "[pt]" not in ncbi.terms[-1]


def test_a_default_search_is_unchanged(ncbi):
    articles, audit = _search()
    assert [a.pmid for a in articles] == ["9"]
    assert audit.publication_scope == SYSTEMATIC_RECENT
    assert "systematic review[pt]" in ncbi.terms[-1]


# ── the retriever passes the scope, records it, keeps default identities ──


def test_the_retriever_passes_a_lifted_scope_and_records_it(monkeypatch):
    from app.features.plan_generation.application.ports import EvidenceQuery
    from app.features.plan_generation.infrastructure.evidence_retriever import PubMedEvidenceRetriever

    calls = []

    class _Service:
        db = None

        async def search(self, condition, intervention, **kwargs):
            calls.append(kwargs)
            article = SimpleNamespace(pmid="1", url="https://pubmed.ncbi.nlm.nih.gov/1/", title="t",
                                      abstract="a case of bleeding", journal="J", year="2021",
                                      is_systematic_review=False, is_rct=False, is_meta_analysis=False,
                                      is_guideline=False, publication_types=("Case Reports",),
                                      suppressed=False, decay_status="current")
            return [article], SimpleNamespace(source="pubmed_live", pmids_returned=["1"], pmids_final=["1"])

    monkeypatch.setattr("app.services.rehab.pubmed_service.PubMedService", _Service)
    retriever = PubMedEvidenceRetriever()
    lifted = EvidenceQuery(condition="enoxaparin bleeding", query_id="q-ae", search_condition="enoxaparin",
                           publication_scope=ALL_PUBLICATION_TYPES, safety_domain="adverse_events")
    default = EvidenceQuery(condition="knee arthroplasty", query_id="q-ex", search_condition="knee arthroplasty")
    asyncio.run(retriever.retrieve(lifted))
    asyncio.run(retriever.retrieve(default))
    assert calls[0].get("publication_scope") == ALL_PUBLICATION_TYPES
    assert "publication_scope" not in calls[-1], "a default request keeps its exact-cache identity"
    summaries = {row["query_id"]: row for row in retriever.query_audit if row["kind"] == "retrieval_summary"}
    assert summaries["q-ae"]["publication_scope"] == ALL_PUBLICATION_TYPES
    assert summaries["q-ex"]["publication_scope"] == SYSTEMATIC_RECENT
    dispatch = [row for row in retriever.query_audit if row["kind"] == "pubmed_dispatch"]
    assert dispatch[0]["parameters"]["publication_scope"] == ALL_PUBLICATION_TYPES


def test_a_lifted_question_is_a_different_search_from_the_same_terms():
    from app.features.plan_generation.application.pipeline.assessment import retrieval_group_key

    base = {"condition": "x", "search_condition": "x", "intervention": "", "drugs": []}
    assert retrieval_group_key(base) == retrieval_group_key({**base, "publication_scope": SYSTEMATIC_RECENT})
    assert retrieval_group_key(base) != retrieval_group_key({**base, "publication_scope": ALL_PUBLICATION_TYPES})
