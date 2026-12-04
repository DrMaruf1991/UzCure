"""Retrieval roots proven on recorded staging evidence (remediation workstream W3).

Every test replays recorded inputs: the evidence questions Call 1 wrote on staging
and the exact PubMed rows those searches were answered from
(`tests/fixtures/staging_evidence_replay_20261004.json`, read-only export of jobs
df81cf0a, aa715cc2, cb795dc4 and ee0ddc9a). Faults (timeouts, 429s, a Redis
outage) are injected around that data. Nothing here may reach a network: the
autouse guard turns any outbound socket connection into a test failure.

Register IDs: EV-2, EV-3, C5-1, C5-2, C5-3, C5-5, E1-1, E1-2, DPB-4, DPB-7,
DPB-8, EV-11.
"""

from __future__ import annotations

from tests._clock import patch_module_clock
import asyncio
import json
import socket
from dataclasses import fields, replace
from pathlib import Path
from unittest.mock import AsyncMock

import pytest

from app.features.plan_generation.application.ports import EvidenceArticle, EvidenceQuery
from app.features.plan_generation.infrastructure.evidence_retriever import (
    PubMedEvidenceRetriever,
)
from app.services.rehab.pubmed_service import ArticleResult, PubMedService, SearchAuditRecord
from tests.fixture_schema import create_tables

FIXTURE = Path(__file__).resolve().parents[1] / "fixtures" / "staging_evidence_replay_20261004.json"
RECORDED = json.loads(FIXTURE.read_text(encoding="utf-8"))["searches"]


@pytest.fixture(autouse=True)
def _no_network(monkeypatch):
    # Loopback stays open: the Windows event loop builds its self-pipe from a
    # 127.0.0.1 socket pair. Anything else is an outbound call and fails.
    original_connect = socket.socket.connect
    original_connect_ex = socket.socket.connect_ex

    def _loopback(address) -> bool:
        host = address[0] if isinstance(address, tuple) else ""
        return host in {"127.0.0.1", "::1", "localhost"}

    def connect(self, address):
        if not _loopback(address):
            raise AssertionError(f"W3 tests must never open a network connection: {address!r}")
        return original_connect(self, address)

    def connect_ex(self, address):
        if not _loopback(address):
            raise AssertionError(f"W3 tests must never open a network connection: {address!r}")
        return original_connect_ex(self, address)

    def create_connection(address, *_a, **_k):
        raise AssertionError(f"W3 tests must never open a network connection: {address!r}")

    monkeypatch.setattr(socket.socket, "connect", connect)
    monkeypatch.setattr(socket.socket, "connect_ex", connect_ex)
    monkeypatch.setattr(socket, "create_connection", create_connection)


def recorded(job: str, query_id: str) -> dict:
    return next(s for s in RECORDED if s["job"] == job and s["query"]["query_id"] == query_id)


def query_of(entry: dict, **changes) -> EvidenceQuery:
    names = {f.name for f in fields(EvidenceQuery)}
    data = {k: (tuple(v) if isinstance(v, list) else v) for k, v in entry["query"].items() if k in names}
    return replace(EvidenceQuery(**data), **changes)


def article_results(entry: dict) -> list[ArticleResult]:
    return [
        ArticleResult(
            pmid=a["pmid"], title=a["title"] or "", authors=[], journal=a["journal"] or "",
            year=a["year"] or "", url=a["url"], abstract=a["abstract"] or "",
            publication_types=list(a["publication_types"] or []),
            is_systematic_review=bool(a["is_systematic_review"]), is_rct=bool(a["is_rct"]),
            is_meta_analysis=bool(a["is_meta_analysis"]), is_guideline=bool(a["is_guideline"]),
        )
        for a in entry["articles"]
    ]


def evidence_articles(entry: dict) -> list[EvidenceArticle]:
    return [
        EvidenceArticle(pmid=a.pmid, title=a.title, journal=a.journal, year=a.year, url=a.url,
                        passage=a.abstract, source="evidence_cache")
        for a in article_results(entry)
    ]


def replay_service(monkeypatch, answer):
    """PubMedService.search answered from recorded rows; `answer(cond, interv)` -> list | None."""
    seen: list[tuple[str, str, dict]] = []

    async def search(self, condition, intervention, **kwargs):
        seen.append((condition, intervention, kwargs))
        articles = answer(condition, intervention) or []
        audit = SearchAuditRecord(
            condition, intervention, f"({condition}) AND ({intervention})",
            source="pubmed_live" if articles else "pubmed_live_empty",
            pmids_returned=[a.pmid for a in articles], pmids_final=[a.pmid for a in articles],
        )
        return list(articles), audit

    monkeypatch.setattr(PubMedService, "search", search)
    return seen


def searches(retriever) -> list[dict]:
    return [row for row in retriever.query_audit if row.get("kind") == "pubmed_search"]


# ── EV-2: PubMed's answer is not overruled by a literal-word screen ─────────────


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "job,query_id,expected",
    [
        # 0 of 10 kept on staging: "neurorehabilitation" vs PubMed's MeSH mapping
        # "neurological rehabilitation"; the job then stopped as EVIDENCE_NOT_FOUND.
        ("df81cf0a", "tbi_neurorehabilitation_cognitive_balance", 10),
        # 5 of 10 kept; the screen dropped "Melodic intonation therapy in
        # post-stroke nonfluent aphasia" and kept "Liraglutide in acute minor stroke".
        ("cb795dc4", "stroke_aphasia_speech_therapy", 10),
        ("ee0ddc9a", "q3", 10),
        ("df81cf0a", "tbi_return_to_work_cognitive_fatigue", 10),
    ],
)
async def test_recorded_pubmed_pack_reaches_the_pipeline_whole(monkeypatch, job, query_id, expected):
    entry = recorded(job, query_id)
    replay_service(monkeypatch, lambda c, i: article_results(entry))
    found = await PubMedEvidenceRetriever().retrieve(query_of(entry))
    assert len(found) == expected
    assert {a.pmid for a in found} == set(entry["recorded_search"]["pmids_final"])
    assert all(a.query_ids == (query_id,) for a in found)


@pytest.mark.asyncio
async def test_source0_hit_is_served_as_stored_not_rescreened(monkeypatch):
    entry = recorded("df81cf0a", "tbi_neurorehabilitation_cognitive_balance")
    seen = replay_service(monkeypatch, lambda c, i: [])
    retriever = PubMedEvidenceRetriever(cache_lookup=AsyncMock(return_value=evidence_articles(entry)))
    found = await retriever.retrieve(query_of(entry))
    assert len(found) == 10
    assert seen == []  # the stored answer was used; no second search


# ── EV-3: a drug ANDed into an exercise question has a drug-free form ───────────


@pytest.mark.asyncio
async def test_drug_conjunction_that_finds_nothing_is_retried_without_the_drug(monkeypatch):
    entry = recorded("aa715cc2", "post_stroke_spasticity_rehabilitation")
    assert entry["recorded_search"]["candidate_intervention"] == "(stretching) AND ((baclofen))"
    assert entry["recorded_search"]["source"] == "pubmed_live_empty"
    stretching = article_results(recorded("cb795dc4", "stroke_aphasia_speech_therapy"))[:3]

    seen = replay_service(monkeypatch, lambda c, i: [] if "baclofen" in i else stretching)
    retriever = PubMedEvidenceRetriever()
    found = await retriever.retrieve(query_of(entry))
    assert [a.pmid for a in found] == [a.pmid for a in stretching]
    assert "baclofen" in seen[0][1]  # the drug form is still asked first
    assert "baclofen" not in seen[-1][1]
    rows = searches(retriever)
    assert rows[-1]["query_form"] == "assessor_search_terms+drug_qualifier_dropped"
    assert rows[0]["query_form"] == "assessor_search_terms"


@pytest.mark.asyncio
async def test_drug_conjunction_that_answers_is_not_relaxed(monkeypatch):
    entry = recorded("aa715cc2", "post_stroke_spasticity_rehabilitation")
    pack = article_results(recorded("ee0ddc9a", "q3"))[:2]
    seen = replay_service(monkeypatch, lambda c, i: pack)
    found = await PubMedEvidenceRetriever().retrieve(query_of(entry))
    assert len(found) == 2 and len(seen) == 1 and "baclofen" in seen[0][1]


# ── C5-1: a Latin diacritic is a searchable Latin letter ────────────────────────


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "condition,search_condition",
    [
        ("Guillain-Barré syndrome", "Guillain-Barre syndrome"),
        ("Ménière disease", "Meniere disease"),
        ("Sjögren syndrome", "Sjogren syndrome"),
        ("Behçet disease", "Behcet disease"),
    ],
)
async def test_diacritic_condition_is_searched(monkeypatch, condition, search_condition):
    pack = article_results(recorded("ee0ddc9a", "q3"))[:1]
    seen = replay_service(monkeypatch, lambda c, i: pack)
    query = EvidenceQuery(condition=condition, query_id="dx", intervention="rehabilitation",
                          search_condition=search_condition, search_intervention="rehabilitation")
    found = await PubMedEvidenceRetriever().retrieve(query)
    assert len(found) == 1
    assert seen[0][0] == search_condition


@pytest.mark.asyncio
async def test_diacritic_reaches_pubmed_folded_to_its_ascii_letters(monkeypatch):
    """The full-question form carries the model's spelling; the outbound term is ASCII."""
    seen = replay_service(monkeypatch, lambda c, i: [])
    query = EvidenceQuery(condition="Ménière disease", query_id="dx", intervention="vestibular rehabilitation",
                          search_condition="", search_intervention="")
    await PubMedEvidenceRetriever().retrieve(query)
    assert seen and seen[0][0] == "Meniere disease"
    assert all(ch.isascii() for c, i, _ in seen for ch in c + i)


@pytest.mark.asyncio
async def test_cyrillic_condition_is_still_never_sent(monkeypatch):
    seen = replay_service(monkeypatch, lambda c, i: [])
    query = EvidenceQuery(condition="Ишемик инсульт", query_id="dx", intervention="rehabilitation",
                          search_condition="", search_intervention="")
    retriever = PubMedEvidenceRetriever()
    assert await retriever.retrieve(query) == []
    assert seen == []
    assert any(row.get("kind") == "query_unsearchable" for row in retriever.query_audit)


# ── C5-2: schema-valid question dimensions never raise an untyped ValueError ────


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "changes",
    [
        {"population": "adults with Guillain-Barré syndrome"},
        {"rehabilitation_phase": "phase aiguë"},
        {"population": "взрослые после инсульта"},  # never sent to PubMed at all
        {"intervention": "реабилитация"},  # the assessor terms are searchable
    ],
)
async def test_unsearchable_or_diacritic_qualifier_does_not_raise(monkeypatch, changes):
    entry = recorded("ee0ddc9a", "q3")
    replay_service(monkeypatch, lambda c, i: article_results(entry))
    found = await PubMedEvidenceRetriever().retrieve(query_of(entry, **changes))
    assert len(found) == 10


@pytest.mark.asyncio
async def test_empty_intervention_searches_the_condition_without_raising(monkeypatch):
    entry = recorded("ee0ddc9a", "q3")
    seen = replay_service(monkeypatch, lambda c, i: article_results(entry))
    found = await PubMedEvidenceRetriever().retrieve(
        query_of(entry, intervention="", search_intervention="")
    )
    assert len(found) == 10
    assert seen[0][0] == "spinal cord injury" and seen[0][1] == ""


# ── C5-3: an unreadable cache is a miss with a record, never a job stop ─────────


@pytest.mark.asyncio
async def test_failed_source0_cache_read_falls_through_to_live_search(monkeypatch):
    entry = recorded("ee0ddc9a", "q3")
    replay_service(monkeypatch, lambda c, i: article_results(entry))
    retriever = PubMedEvidenceRetriever(cache_lookup=AsyncMock(side_effect=RuntimeError("synthetic outage")))
    found = await retriever.retrieve(query_of(entry))
    assert len(found) == 10
    assert any(r.get("kind") == "cache_lookup" and r.get("outcome") == "technical_failure"
               for r in retriever.query_audit)


@pytest.mark.asyncio
async def test_slow_exact_cache_read_falls_through_to_live_search(monkeypatch):
    entry = recorded("ee0ddc9a", "q3")
    replay_service(monkeypatch, lambda c, i: article_results(entry))

    async def slow(_identity):
        await asyncio.sleep(3600)

    from app.features.plan_generation.infrastructure import evidence_retriever as module

    monkeypatch.setattr(module, "_CACHE_READ_TIMEOUT_S", 0.01, raising=False)
    monkeypatch.setattr(module, "_WRITE_THROUGH_TIMEOUT_S", 0.01)
    retriever = PubMedEvidenceRetriever(exact_cache_lookup=slow)
    found = await retriever.retrieve(query_of(entry))
    assert len(found) == 10
    exact = [r for r in retriever.query_audit if r.get("kind") == "pubmed_exact_cache"]
    assert exact and exact[0]["outcome"] == "error"
    assert any(r.get("kind") == "pubmed_dispatch" and r.get("outcome") == "completed"
               for r in retriever.query_audit)


def test_l1_entry_expiring_between_check_and_read_is_a_miss(monkeypatch):
    from cachetools import TTLCache

    from app.services import cached_evidence_store as store

    class ExpiringCache(TTLCache):
        def __contains__(self, key):
            return True  # the TTL lapses right after the membership test

        def __getitem__(self, key):
            raise KeyError(key)

    class Query:
        def filter(self, *a, **k):
            return self

        def populate_existing(self):
            return self

        def first(self):
            return None

    class Db:
        def query(self, *_a):
            return Query()

    monkeypatch.setattr(store, "_l1_cache", ExpiringCache(maxsize=4, ttl=60))
    from tests.unit.test_in_memory_evidence_cache_honours_max_age import _no_source_use
    assert store.get_cached_evidence(Db(), "spinal cord injury", "rehabilitation", permission_use=_no_source_use()) is None


def test_exact_cache_row_of_an_older_shape_is_a_miss():
    from sqlalchemy import create_engine
    from sqlalchemy.orm import Session

    from app.models.evidence_cache import EvidenceCache
    from app.services.exact_pubmed_cache import read_exact, request_identity, write_exact

    engine = create_engine("sqlite:///:memory:")
    create_tables(engine, EvidenceCache)
    with Session(engine) as db:
        identity = request_identity("spinal cord injury", "(resistance exercise)", {}, year=2026)
        entry = recorded("ee0ddc9a", "q3")
        audit = SearchAuditRecord("c", "i", "q", source="pubmed_live", pmids_final=["1"])
        write_exact(db, identity, article_results(entry)[:1], audit)
        row = db.query(EvidenceCache).one()
        row.results_json = [{**row.results_json[0], "field_from_another_version": 1}]
        db.commit()
        assert read_exact(db, identity) is None


# ── C5-5: the Source-0 key names exactly one search ─────────────────────────────


def test_lookup_key_keeps_word_order():
    from app.services.cached_evidence_store import _make_lookup_key

    assert _make_lookup_key("left knee osteoarthritis right hip pain", "(rehabilitation)") != _make_lookup_key(
        "right knee osteoarthritis left hip pain", "(rehabilitation)"
    )


@pytest.mark.asyncio
async def test_source0_key_separates_questions_that_search_different_terms(monkeypatch):
    replay_service(monkeypatch, lambda c, i: [])
    keys = []

    async def lookup(condition, intervention):
        keys.append((condition, intervention))
        return []

    base = query_of(recorded("ee0ddc9a", "q3"))
    retriever = PubMedEvidenceRetriever(cache_lookup=lookup)
    await retriever.retrieve(base)
    await retriever.retrieve(replace(base, search_intervention="strength training"))
    assert len(keys) == 2 and keys[0] != keys[1]


@pytest.mark.asyncio
async def test_source0_miss_is_in_the_retrieval_audit(monkeypatch):
    replay_service(monkeypatch, lambda c, i: [])
    retriever = PubMedEvidenceRetriever(cache_lookup=AsyncMock(return_value=[]))
    await retriever.retrieve(query_of(recorded("ee0ddc9a", "q3")))
    assert any(r.get("kind") == "cache_lookup" and r.get("outcome") == "miss" for r in retriever.query_audit)


# ── DPB-4: the search form is not reported as PubMed date widening ─────────────


@pytest.mark.asyncio
async def test_first_form_search_is_not_marked_widened(monkeypatch):
    entry = recorded("ee0ddc9a", "q3")
    replay_service(monkeypatch, lambda c, i: article_results(entry))
    retriever = PubMedEvidenceRetriever()
    await retriever.retrieve(query_of(entry))
    row = searches(retriever)[0]
    assert row["audit"]["widening_applied"] is False
    assert row["audit"]["widening_reason"] == ""
    assert row["query_form"] == "assessor_search_terms"


# ── E1-1: a long Retry-After cannot stall every later NCBI request ─────────────


class _FakeClock:
    def __init__(self):
        self.now = 1000.0
        self.slept: list[float] = []

    def monotonic(self):
        return self.now

    async def sleep(self, seconds):
        self.slept.append(seconds)
        self.now += max(0.0, seconds)


class _Response:
    def __init__(self, status, headers=None):
        self.status_code = status
        self.headers = headers or {}


class _Client:
    def __init__(self, statuses):
        self.statuses = list(statuses)
        self.calls = 0

    async def get(self, url, params=None):
        self.calls += 1
        status, headers = self.statuses.pop(0)
        return _Response(status, headers)


@pytest.mark.asyncio
@pytest.mark.parametrize("retry_after", ["60", "600"])
@pytest.mark.usefixtures("reviewed_pubmed_transport")
async def test_long_retry_after_does_not_stall_the_next_request(monkeypatch, retry_after):
    from app.services.rehab import ncbi_rate_limiter, pubmed_service

    clock = _FakeClock()
    patch_module_clock(monkeypatch, ncbi_rate_limiter, clock.monotonic)
    monkeypatch.setattr(ncbi_rate_limiter.asyncio, "sleep", clock.sleep)
    monkeypatch.setattr(asyncio, "sleep", clock.sleep)
    limiter = ncbi_rate_limiter.NcbiRateLimiter(10.0)
    monkeypatch.setattr(ncbi_rate_limiter, "get_ncbi_rate_limiter", lambda: limiter)

    first = await pubmed_service._aget_with_retry(
        _Client([(429, {"retry-after": retry_after})]), "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esearch.fcgi", params={}
    )
    assert first.status_code == 429
    started = clock.now
    try:
        await pubmed_service._aget_with_retry(_Client([(200, {})]), "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esearch.fcgi", params={})
    except Exception:  # a typed fast failure is acceptable; a stall is not
        pass
    assert clock.now - started <= pubmed_service._NCBI_THROTTLE_BUDGET_S
    assert max(clock.slept, default=0.0) <= pubmed_service._NCBI_THROTTLE_BUDGET_S


# Shared provider pacing must fail closed during a coordination-store outage.

@pytest.mark.asyncio
async def test_redis_outage_refuses_dispatch_then_recovers_shared_pacing(monkeypatch):
    import redis
    from app.services.rehab import ncbi_rate_limiter as module

    clock = _FakeClock()
    patch_module_clock(monkeypatch, module, clock.monotonic)

    class Store:
        healthy = False
        calls = 0
        def eval(self, *_a, **_k):
            self.calls += 1
            if not self.healthy:
                raise redis.ConnectionError("synthetic outage")
            return 0

    store = Store()
    limiter = module.SharedNcbiRateLimiter(10.0, store, "ncbi:pacing:test")
    with pytest.raises(module.NcbiPacingUnavailable):
        await limiter.acquire_async()
    with pytest.raises(module.NcbiPacingUnavailable):
        limiter.acquire_sync()
    assert store.calls == 1  # Outage cooldown does not hammer the store.
    await limiter.defer_async(0.0)
    store.healthy = True
    clock.now += module._SHARED_STORE_RETRY_S + 1
    await limiter.acquire_async()
    limiter.acquire_sync()
    assert store.calls == 3  # Both grants come from restored shared coordination.


# ── EV-11 / DPB-8: NCBI's own query handling and truncation are recorded ───────


def _xml(pmid: str, text: str) -> str:
    return (
        "<PubmedArticleSet><PubmedArticle><MedlineCitation><PMID>" + pmid + "</PMID><Article>"
        "<Abstract><AbstractText>" + text + "</AbstractText></Abstract></Article></MedlineCitation>"
        "</PubmedArticle></PubmedArticleSet>"
    )


@pytest.mark.asyncio
@pytest.mark.usefixtures("reviewed_pubmed_transport")
async def test_ncbi_translation_warnings_and_abstract_truncation_are_recorded(monkeypatch):
    from app.services.rehab import pubmed_service

    entry = recorded("df81cf0a", "tbi_neurorehabilitation_cognitive_balance")
    first = entry["articles"][0]
    long_abstract = (first["abstract"] + " ") * 10
    assert len(long_abstract) > pubmed_service._ABSTRACT_MAX_CHARS

    class R:
        def __init__(self, body=None, text=""):
            self._body, self.text, self.status_code = body, text, 200

        def raise_for_status(self):
            return None

        def json(self):
            return self._body

    translation = '"neurological rehabilitation"[MeSH Terms] OR ("neurological"[All Fields] AND "rehabilitation"[All Fields])'

    async def fake_get(client, url, *, params):
        if url.endswith("esearch.fcgi"):
            return R({"esearchresult": {"idlist": [first["pmid"]], "querytranslation": translation,
                                        "warninglist": {"phrasesignored": ["of"], "quotedphrasesnotfound": [],
                                                        "outputmessages": []}}})
        if url.endswith("esummary.fcgi"):
            return R({"result": {first["pmid"]: {"title": first["title"], "pubdate": "2024",
                                                 "pubtype": ["Systematic Review"]}}})
        return R(text=_xml(first["pmid"], long_abstract))

    monkeypatch.setattr(pubmed_service, "_aget_with_retry", fake_get)
    articles, audit = await PubMedService().search(
        "traumatic brain injury", "(neurorehabilitation)", restrict_to_rehab=False, allow_widening=False
    )
    assert audit.ncbi_query_translation == translation
    assert audit.ncbi_warnings == {"phrasesignored": ["of"]}
    assert audit.pmids_abstract_truncated == [first["pmid"]]
    # The cut is stated in the passage itself (SILENT-4), after the bounded text.
    abstract = articles[0].abstract
    assert abstract.startswith(" ".join(long_abstract.split())[: pubmed_service._ABSTRACT_MAX_CHARS])
    assert "abstract shortened: the first 4000 of" in abstract


def test_query_text_from_ncbi_is_not_stored_in_the_shared_cache_metadata():
    from sqlalchemy import create_engine
    from sqlalchemy.orm import Session

    from app.models.evidence_cache import EvidenceCache
    from app.services.exact_pubmed_cache import read_exact, request_identity, write_exact

    engine = create_engine("sqlite:///:memory:")
    create_tables(engine, EvidenceCache)
    with Session(engine) as db:
        identity = request_identity("spinal cord injury", "(resistance exercise)", {}, year=2026)
        audit = SearchAuditRecord("c", "i", "q", source="pubmed_live", pmids_final=["1"])
        audit.ncbi_query_translation = "spinal cord injury[MeSH Terms]"
        audit.ncbi_warnings = {"phrasesignored": ["cord"]}
        write_exact(db, identity, article_results(recorded("ee0ddc9a", "q3"))[:1], audit)
        stored = db.query(EvidenceCache).one().filters_applied["audit"]
        assert "ncbi_query_translation" not in stored and "ncbi_warnings" not in stored
        assert read_exact(db, identity) is not None


# ── DPB-7: 0 days cannot silently disable both caches ──────────────────────────


def test_evidence_cache_max_age_zero_is_refused():
    from pydantic import ValidationError

    from app.core.config import Settings

    with pytest.raises(ValidationError):
        Settings(EVIDENCE_CACHE_MAX_AGE_DAYS=0)


# ── Per-question funnel (W2 hand-off): retrieved vs kept vs dropped, by query_id ──


def _summary(retriever, query_id):
    rows = [r for r in retriever.query_audit
            if r.get("kind") == "retrieval_summary" and r.get("query_id") == query_id]
    assert len(rows) == 1
    return rows[0]


@pytest.mark.asyncio
async def test_retrieved_then_dropped_is_distinguished_from_nothing_returned(monkeypatch):
    entry = recorded("df81cf0a", "tbi_neurorehabilitation_cognitive_balance")
    passage_less = article_results(entry)
    for a in passage_less[:4]:
        a.abstract = ""  # injected: the passage gate is the only remaining server drop
    replay_service(monkeypatch, lambda c, i: passage_less)
    retriever = PubMedEvidenceRetriever()
    found = await retriever.retrieve(query_of(entry))
    row = _summary(retriever, entry["query"]["query_id"])
    assert row["retrieved_count"] == 10 and row["kept_count"] == len(found) == 6
    assert row["dropped_by_reason"] == {"no_abstract_passage": 4} and row["dropped_count"] == 4
    assert row["evidence_source"] == "pubmed" and row["empty_reason"] == ""

    for a in passage_less:
        a.abstract = ""
    retriever = PubMedEvidenceRetriever()
    assert await retriever.retrieve(query_of(entry)) == []
    row = _summary(retriever, entry["query"]["query_id"])
    assert row["empty_reason"] == "retrieved_then_dropped"
    assert row["dropped_by_reason"] == {"no_abstract_passage": 20}
    assert len(row["forms_searched"]) == 2, "both targeted and condition-only forms returned unusable passages"


@pytest.mark.asyncio
async def test_nothing_returned_lists_every_form_searched(monkeypatch):
    entry = recorded("aa715cc2", "post_stroke_spasticity_rehabilitation")
    replay_service(monkeypatch, lambda c, i: [])
    retriever = PubMedEvidenceRetriever()
    assert await retriever.retrieve(query_of(entry)) == []
    row = _summary(retriever, entry["query"]["query_id"])
    assert row["empty_reason"] == "nothing_returned"
    assert row["retrieved_count"] == 0 and row["dropped_count"] == 0
    forms = [f["query_form"] for f in row["forms_searched"]]
    assert forms[0] == "assessor_search_terms" and forms[-1] == "intervention_dropped"
    assert any(form.endswith("drug_qualifier_dropped") for form in forms)
    assert all(f["ncbi_returned"] == 0 for f in row["forms_searched"])
    # every audit row of this retrieval names its question at top level
    assert all(r.get("query_id") == entry["query"]["query_id"] for r in retriever.query_audit
               if r.get("kind") in {"pubmed_search", "retrieval_summary"})


@pytest.mark.asyncio
async def test_memo_sharing_question_gets_its_own_funnel_row(monkeypatch):
    entry = recorded("ee0ddc9a", "q3")
    seen = replay_service(monkeypatch, lambda c, i: article_results(entry))
    retriever = PubMedEvidenceRetriever()
    query = query_of(entry)
    await asyncio.gather(retriever.retrieve(query), retriever.retrieve(replace(query, query_id="q3-twin")))
    assert len(seen) == 1
    for qid in ("q3", "q3-twin"):
        row = _summary(retriever, qid)
        assert row["retrieved_count"] == 10 and row["kept_count"] == 10


@pytest.mark.asyncio
async def test_unsearchable_question_is_reported_as_such(monkeypatch):
    replay_service(monkeypatch, lambda c, i: [])
    retriever = PubMedEvidenceRetriever()
    query = EvidenceQuery(condition="Ишемик инсульт", query_id="cyr", intervention="rehabilitation")
    assert await retriever.retrieve(query) == []
    assert _summary(retriever, "cyr")["empty_reason"] == "not_searchable"

from tests.unit.retrieval_permission_fixture import retrieval_authority_store, reviewed_pubmed_transport  # noqa: F401,E402
