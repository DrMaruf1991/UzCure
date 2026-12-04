"""SPEC-SOURCES (b): regulatory drug labels as a validated source behind a port (B2B item 2).

Measured need (replayed staging corpus, 24 jobs, 2026-10-04): 18 jobs name 78
medication facts, Call 1 asked a medication question in 3, and 0 of 22 authored
plans carried a drug interaction: the PubMed default filter cannot return a
label. The openFDA drug-label endpoint (FDA SPL, public domain CC0) answers a
generic name with the label's own sections, cited by set id and version.

Zero network: every transport here is a fake; the first real call is verified
at the milestone run only.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

from app.features.plan_generation.application.ports import DrugLabelSource, EvidenceQuery
from app.features.plan_generation.infrastructure.drug_label_source import (
    OPENFDA_LABEL_ENDPOINT,
    SOURCE_PERMISSIONS,
    OpenFDADrugLabelSource,
    is_label_evidence_id,
)

RECORD = {
    "set_id": "0b1c2d3e-0000-4000-8000-000000000001",
    "version": "17",
    "effective_time": "20250312",
    "drug_interactions": ["7 DRUG INTERACTIONS Concomitant use increases bleeding risk."],
    "warnings_and_cautions": ["5 WARNINGS AND PRECAUTIONS Monitor for bleeding."],
    "adverse_reactions": ["6 ADVERSE REACTIONS Bleeding was the most common adverse reaction."],
    "indications_and_usage": ["not a safety section"],
}


def _source(answer):
    seen = []

    async def transport(url, params):
        seen.append((url, dict(params)))
        if isinstance(answer, Exception):
            raise answer
        return answer

    return OpenFDADrugLabelSource(transport), seen


def test_a_label_is_read_into_cited_sections_with_its_permissions_recorded():
    source, seen = _source((200, {"results": [RECORD]}))
    assert isinstance(source, DrugLabelSource)
    articles = asyncio.run(source.articles_for(["enoxaparin"]))
    assert seen == [(OPENFDA_LABEL_ENDPOINT, {"search": 'openfda.generic_name:"enoxaparin"', "limit": "1"})]
    ids = [a.pmid for a in articles]
    assert ids == [
        f"fdalabel:{RECORD['set_id']}:v17:drug_interactions",
        f"fdalabel:{RECORD['set_id']}:v17:warnings_and_cautions",
        f"fdalabel:{RECORD['set_id']}:v17:adverse_reactions",
    ]
    assert all(is_label_evidence_id(i) for i in ids)
    first = articles[0]
    assert first.url == f"https://dailymed.nlm.nih.gov/dailymed/lookup.cfm?setid={RECORD['set_id']}"
    assert first.passage.startswith("7 DRUG INTERACTIONS") and first.year == "2025"
    assert first.source == "openfda_drug_label" and first.publication_types == ("Drug Label",)
    (row,) = source.audit
    assert row["outcome"] == "returned" and row["version"] == "17" and row["set_id"] == RECORD["set_id"]
    assert row["permissions"]["license"].startswith("public domain, CC0 1.0")
    assert SOURCE_PERMISSIONS["openfda_drug_label"]["automated_access"].startswith("permitted")


def test_no_match_a_failure_or_a_record_without_identity_is_recorded_never_raised():
    for answer, outcome in (((404, {"error": {"code": "NOT_FOUND"}}), "empty"),
                            (TimeoutError("slow"), "failed"),
                            ((500, None), "failed"),
                            ((200, {"results": [{"drug_interactions": ["no set id"]}]}), "empty")):
        source, _ = _source(answer)
        assert asyncio.run(source.articles_for(["x"])) == []
        assert source.audit[-1]["outcome"] == outcome


class _Labels:
    def __init__(self, fail=False):
        self.asked, self.fail, self.audit = [], fail, []

    async def articles_for(self, drugs):
        return list((await self.lookup(drugs)).articles)

    async def lookup(self, drugs):
        self.asked.append(list(drugs))
        if self.fail:
            raise RuntimeError("label source down")
        source, _ = _source((200, {"results": [RECORD]}))
        lookup = await source.lookup(drugs)
        self.audit.extend(source.audit)
        return lookup


def _retriever(labels, monkeypatch):
    from app.features.plan_generation.infrastructure.evidence_retriever import PubMedEvidenceRetriever

    class _Service:
        db = None

        async def search(self, condition, intervention, **kwargs):
            article = SimpleNamespace(pmid="31", url="https://pubmed.ncbi.nlm.nih.gov/31/", title="t",
                                      abstract="observational bleeding data", journal="J", year="2020",
                                      is_systematic_review=False, is_rct=False, is_meta_analysis=False,
                                      is_guideline=False, publication_types=("Observational Study",),
                                      suppressed=False, decay_status="current")
            return [article], SimpleNamespace(source="pubmed_live", pmids_returned=["31"], pmids_final=["31"])

    monkeypatch.setattr("app.services.rehab.pubmed_service.PubMedService", _Service)
    return PubMedEvidenceRetriever(label_source=labels)


def _query(domain, drugs=("enoxaparin",)):
    return EvidenceQuery(condition="anticoagulation", query_id=f"q-{domain}", search_condition="enoxaparin",
                         drugs=tuple(drugs), safety_domain=domain, publication_scope="all_publication_types")


def test_an_interaction_question_reads_the_label_section_first(monkeypatch):
    labels = _Labels()
    found = asyncio.run(_retriever(labels, monkeypatch).retrieve(_query("interactions")))
    assert [a.pmid for a in found] == [f"fdalabel:{RECORD['set_id']}:v17:drug_interactions", "31"]
    assert found[0].query_ids == ("q-interactions",)


def test_a_precaution_question_reads_the_warning_sections(monkeypatch):
    found = asyncio.run(_retriever(_Labels(), monkeypatch).retrieve(_query("medication_precautions")))
    assert [a.pmid.rsplit(":", 1)[-1] for a in found[:-1]] == ["warnings_and_cautions"]


def test_no_label_for_other_domains_or_a_question_without_drugs(monkeypatch):
    labels = _Labels()
    retriever = _retriever(labels, monkeypatch)
    asyncio.run(retriever.retrieve(_query("stop_criteria")))
    asyncio.run(retriever.retrieve(_query("interactions", drugs=())))
    assert labels.asked == []


def test_a_failed_label_source_leaves_the_literature_answer(monkeypatch):
    retriever = _retriever(_Labels(fail=True), monkeypatch)
    found = asyncio.run(retriever.retrieve(_query("adverse_events")))
    assert [a.pmid for a in found] == ["31"]
    assert any(row.get("kind") == "drug_label_lookup" and row.get("outcome") == "failed"
               for row in retriever.query_audit)


def test_the_production_builder_wires_the_label_source_by_setting(monkeypatch):
    import pytest
    from app.features.plan_generation.infrastructure import evidence_retriever as module
    from app.features.plan_generation.settings import get_plan_v2_settings

    monkeypatch.setattr(module, "_fixture_answered_stack", lambda: False)
    built = module.build_evidence_retriever(None)
    from app.features.plan_generation.infrastructure.source_permission_repo import PermissionAuthorityError
    calls = []
    async def lookup(self, drugs):
        calls.append(drugs)
        raise AssertionError("Missing permission must stop before the provider")
    monkeypatch.setattr(OpenFDADrugLabelSource, "lookup", lookup)
    assert callable(built._label_source.lookup)
    with pytest.raises(PermissionAuthorityError):
        asyncio.run(built._label_source.lookup(["synthetic drug"]))
    assert calls == []
    monkeypatch.setenv("PLAN_V2_DRUG_LABEL_SOURCE_ENABLED", "false")
    get_plan_v2_settings.cache_clear()
    try:
        assert module.build_evidence_retriever(None)._label_source is None
    finally:
        monkeypatch.delenv("PLAN_V2_DRUG_LABEL_SOURCE_ENABLED")
        get_plan_v2_settings.cache_clear()


def test_a_label_citation_is_a_bound_source_in_the_provenance_projection():
    import json

    from app.features.plan_generation.application.claim_provenance_projection import project_claim_provenance

    label = f"fdalabel:{RECORD['set_id']}:v17:drug_interactions"
    plan = {"safety_alerts": ["Monitor for bleeding."]}
    rows = project_claim_provenance(
        authored_plan=plan, delivered_plan=plan, content_withheld_paths=(),
        statements=[{"server_leaf": True, "claim_path": "safety_alerts",
                     "text": "Plan leaf as authored: " + json.dumps(plan["safety_alerts"]),
                     "support": [{"support_state": "SUPPORTED",
                                  "provenance": {"channel": "GENERAL_EVIDENCE", "pmid": label}}]}],
        verdicts=[{"claim_path": "safety_alerts", "verdict": "SUPPORTED", "source_ids": [label]}],
        evidence_pack=[{"pmid": label}],
    )
    assert [r["evidence_pmids"] for r in rows] == [[label]]


# --- openFDA pacing and 429 handling (external audit 2026-10-10) -------------

class _FakeLimiter:
    def __init__(self, refuse=False):
        self.acquired, self.deferred, self.refuse = 0, [], refuse

    async def acquire_async(self, max_wait=None):
        if self.refuse:
            from app.services.rehab.ncbi_rate_limiter import NcbiPacingWaitExceeded
            raise NcbiPacingWaitExceeded("slot beyond budget")
        self.acquired += 1

    async def defer_async(self, seconds):
        self.deferred.append(seconds)


def _label_record():
    return {"set_id": "s1", "version": "3", "effective_time": "20250101",
            "drug_interactions": ["Interaction text."]}


def _source_with(responses, limiter):
    from app.features.plan_generation.infrastructure.drug_label_source import OpenFDADrugLabelSource

    calls, slept = [], []

    async def transport(url, params):
        calls.append(params)
        return responses[min(len(calls) - 1, len(responses) - 1)]

    async def sleep(seconds):
        slept.append(seconds)

    return OpenFDADrugLabelSource(transport, limiter=limiter, sleep=sleep), calls, slept



async def test_openfda_429_honours_retry_after_then_returns_the_label():
    limiter = _FakeLimiter()
    src, calls, slept = _source_with(
        [(429, None, {"retry-after": "2"}), (200, {"results": [_label_record()]}, {})], limiter
    )
    result = await src.lookup(["ibuprofen"])
    assert len(calls) == 2 and slept == [2.0]
    assert limiter.acquired == 2 and limiter.deferred == [2.0]
    row = result.audit[0]
    assert row["outcome"] == "returned" and row["attempts"] == 2 and row["retry_after_s"] == 2.0
    assert result.articles



async def test_openfda_429_beyond_budget_is_recorded_not_raised():
    limiter = _FakeLimiter()
    src, calls, slept = _source_with([(429, None, {"retry-after": "600"})], limiter)
    result = await src.lookup(["ibuprofen", "naproxen"])
    assert slept == []  # never waits past the bounded budget
    assert [r["outcome"] for r in result.audit] == ["rate_limited", "rate_limited"]
    assert all(d <= 12.0 for d in limiter.deferred)
    assert result.articles == ()



async def test_openfda_pacing_refusal_is_a_recorded_failure_not_a_job_failure():
    src, calls, _ = _source_with([(200, {"results": [_label_record()]}, {})], _FakeLimiter(refuse=True))
    result = await src.lookup(["ibuprofen"])
    assert calls == []
    assert result.audit[0]["outcome"] == "failed"
    assert result.audit[0]["error_class"] == "NcbiPacingWaitExceeded"


def test_real_transport_draws_from_the_shared_openfda_limiter(monkeypatch):
    from app.features.plan_generation.infrastructure import drug_label_source as m

    monkeypatch.delenv("REDIS_URL", raising=False)
    monkeypatch.delenv("OPENFDA_RATE_LIMIT_REDIS_URL", raising=False)
    m.get_openfda_rate_limiter.cache_clear()
    try:
        src = m.OpenFDADrugLabelSource()
        assert src._limiter is m.get_openfda_rate_limiter()
        assert abs(src._limiter.min_interval - 0.25) < 1e-9
    finally:
        m.get_openfda_rate_limiter.cache_clear()
