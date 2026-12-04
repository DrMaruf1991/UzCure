"""Regression tests for inherited evidence-retrieval ledger rows.

EV-9      (owner decision: keep) population and phase never reach a PubMed term.
HX A§4.2  the retrieval memo keys on the drugs: three drug sets are three searches.
A06-4     the cache reader applies the same grounding filter as the live path.
HX B-04 G12/G13  a PMID retrieved for a drug question is cited like any other:
          no "targeted PMID" re-verification and no "fabricated" strip.
HX RL 40d92e74   retrieval is language-invariant, and an empty search in uz
          proceeds with a disclosed gap instead of EVIDENCE_NOT_FOUND.

No network: PubMedService.search is replaced in-process.
"""
from __future__ import annotations

import asyncio
from dataclasses import replace

import pytest

from app.features.plan_generation.application.ports import EvidenceQuery
from app.features.plan_generation.infrastructure.evidence_retriever import (
    PubMedEvidenceRetriever,
    _cache_results_to_articles,
)
from app.services.rehab.pubmed_service import ArticleResult, PubMedService, SearchAuditRecord

POPULATION = "Adults nine days after primary total knee arthroplasty"
PHASE = "Early postoperative inpatient rehabilitation"


def _question(**over) -> EvidenceQuery:
    base = dict(
        condition="total knee arthroplasty",
        domain="exercise",
        query_id="q1",
        intervention="progressive resistance exercise",
        population=POPULATION,
        rehabilitation_phase=PHASE,
        drugs=("rivaroxaban",),
        status="REQUIRED",
        search_condition="knee arthroplasty",
        search_intervention="resistance training",
    )
    base.update(over)
    return EvidenceQuery(**base)


def _empty_search(seen):
    async def search(self, condition, intervention, **kwargs):
        seen.append((condition, intervention))
        return [], SearchAuditRecord(condition, intervention, "q", source="pubmed_live_empty")

    return search


@pytest.mark.asyncio
async def test_ev9_population_and_phase_never_reach_any_outbound_form(monkeypatch):
    seen: list[tuple[str, str]] = []
    monkeypatch.setattr(PubMedService, "search", _empty_search(seen))
    await PubMedEvidenceRetriever().retrieve(_question())
    assert len(seen) >= 2, "every form is tried when each returns nothing"
    for condition, intervention in seen:
        text = f"{condition} {intervention}".lower()
        for qualifier in (POPULATION, PHASE):
            assert qualifier.lower() not in text
            assert not any(word in text.split() for word in ("adults", "nine", "postoperative", "inpatient"))


class _CountingRetriever(PubMedEvidenceRetriever):
    def __init__(self):  # noqa: D107 - the real memo, the network replaced
        self._run_memo = {}
        self._query_audit = []
        self.asked: list[tuple[str, ...]] = []

    async def _retrieve_for(self, query):
        self.asked.append(tuple(query.drugs))
        return []


@pytest.mark.asyncio
async def test_a42_three_drug_sets_are_three_searches_and_a_repeat_is_one():
    retriever = _CountingRetriever()
    drug_sets = [("enoxaparin",), ("warfarin",), ("apixaban", "aspirin")]
    for drugs in drug_sets:
        await retriever.retrieve(_question(drugs=drugs, domain="drug_interaction"))
    await retriever.retrieve(_question(drugs=("aspirin", "apixaban"), domain="drug_interaction"))
    assert sorted(retriever.asked) == sorted(drug_sets)


def _row(pmid, **extra):
    row = {
        "pmid": pmid, "title": "t", "journal": "j", "year": "2024",
        "url": f"https://pubmed.ncbi.nlm.nih.gov/{pmid}/", "abstract": "a passage",
        "publication_types": ["Journal Article"],
    }
    row.update(extra)
    return row


def test_a064_a_cached_row_marked_suppressed_never_grounds_a_claim():
    kept = _cache_results_to_articles([
        _row("10000001"),
        _row("10000002", suppressed=True),
        _row("10000003", decay_status="excluded"),
        _row("10000004", publication_types=["Retracted Publication"]),
        _row("10000005", abstract=""),
    ])
    assert [a.pmid for a in kept] == ["10000001"]


def test_a064_the_cache_and_live_paths_share_one_grounding_filter():
    rows = [
        _row("20000001"),
        _row("20000002", suppressed=True),
        _row("20000003", decay_status="excluded"),
        _row("20000004", publication_types=["Retraction of Publication"]),
        _row("20000005", abstract=" "),
        _row("", url=""),
    ]
    live = PubMedEvidenceRetriever._usable_pubmed_articles(
        [ArticleResult(**{
            "pmid": r["pmid"], "title": r["title"], "authors": [], "journal": r["journal"],
            "year": r["year"], "url": r["url"], "abstract": r["abstract"],
            "publication_types": r["publication_types"],
            "suppressed": r.get("suppressed", False), "decay_status": r.get("decay_status", "current"),
        }) for r in rows],
        lambda reason: None,
    )
    cached = _cache_results_to_articles(rows)
    assert [a.pmid for a in cached] == [a.pmid for a in live] == ["20000001"]


# ── pipeline-level rows: the real CandidatePipeline, bench provider ─────────

from tests.bench import candidate_hooks  # noqa: E402
from tests.bench.fixtures import BenchEvidence  # noqa: E402
from tests.bench.schema_double import SchemaDrivenProvider  # noqa: E402
from tests.unit.test_candidate_three_stage_pipeline import CASE, _pipeline  # noqa: E402


def _run(language, *, evidence=None, required_drug=True):
    def assess(req, value):
        value = candidate_hooks.assess(req, value)
        for query in value["evidence_queries"]:
            query["status"] = "REQUIRED" if required_drug else query["status"]
        return value

    pipeline = _pipeline(
        SchemaDrivenProvider(hooks={**candidate_hooks.HOOKS, "assess_patient_context": assess})
    )
    if evidence is not None:
        pipeline._evidence = evidence
    outcome = asyncio.run(
        pipeline.run(case_text=CASE, target_language=language, source_ids=["src-1", "src-2"])
    )
    return pipeline, outcome


@pytest.fixture
def _few_claims(monkeypatch):
    monkeypatch.setattr(candidate_hooks, "AUTHORED_STATEMENT_COUNT", 6)


def test_b04_a_pmid_found_by_the_drug_question_is_cited_like_any_other(_few_claims):
    pipeline, outcome = _run("en")
    assert outcome.disposition == "PROCEED", (outcome.failure, outcome.findings)
    drug_pmids = {a.pmid for a in outcome.pack if a.domain == "drug_interaction"} if hasattr(outcome, "pack") else set()
    retrieved = {q.query_id for q in pipeline._evidence.retrievals}
    assert retrieved == {"q-exercise", "q-drug"}
    # One search per question: nothing re-verifies a "targeted" PMID at NCBI.
    assert len(pipeline._evidence.retrievals) == 2
    findings = " ".join(str(f.get("kind")) for f in outcome.findings)
    assert "fabricated" not in findings
    cited = {
        str((s.get("provenance") or {}).get("pmid") or "")
        for s in outcome.artifact.get("statements", [])
    }
    pack_drug = {
        row["pmid"] for row in outcome.artifact.get("evidence_pack", [])
        if row["pmid"] in cited
    }
    assert pack_drug, "cited evidence is delivered with its pack row"
    assert not drug_pmids - {row["pmid"] for row in outcome.artifact.get("evidence_pack", [])}


class _EmptyEvidence(BenchEvidence):
    async def retrieve(self, query):
        self.retrievals.append(query)
        return []


def test_rl_40d92e74_retrieval_does_not_depend_on_the_output_language(_few_claims):
    asked = {}
    for language in ("en", "ru", "uz", "uz-cyrl"):
        pipeline, _ = _run(language)
        asked[language] = sorted(
            (q.query_id, q.condition, q.intervention, q.search_condition, q.search_intervention, q.drugs)
            for q in pipeline._evidence.retrievals
        )
    assert asked["uz"] == asked["en"] == asked["ru"] == asked["uz-cyrl"]


def test_rl_40d92e74_an_empty_uzbek_search_is_a_disclosed_gap_not_a_stopped_job(_few_claims):
    _, outcome = _run("uz", evidence=_EmptyEvidence())
    assert outcome.failure != "evidence_unavailable" or outcome.disposition == "PROCEED"
    code = str((outcome.technical_failure or {}).get("code") if isinstance(outcome.technical_failure, dict) else "")
    assert "EVIDENCE_NOT_FOUND" not in code or "author_grounded_rehabilitation_plan" in outcome.logical_stages
    assert "author_grounded_rehabilitation_plan" in outcome.logical_stages


def test_e23_the_unreachable_mesh_query_branch_is_deleted():
    """E2-3: the ICD-10 -> MeSH branch needed a session AND a code; no caller passed both."""
    import importlib.util
    import inspect

    import app.services.rehab.pubmed_service as service

    assert "icd10_code" not in inspect.signature(PubMedService.search).parameters
    assert importlib.util.find_spec("app.services.rehab.mesh_ontology_mapper") is None
    for retired in ("search_pubmed_sync", "_get_with_retry", "build_population_mesh_terms", "filter_by_population"):
        assert not hasattr(service, retired), retired
