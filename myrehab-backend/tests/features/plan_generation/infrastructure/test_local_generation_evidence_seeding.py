"""The seeded evidence cache must answer the question the retriever asks.

Every generation started from the local UI failed, and the cause was not a wrong
key. Measured 2026-09-04 on condition 'poststroke dysphagia aspiration',
intervention 'clinical practice guideline': the key the failing lookup built and
the key in `evidence_cache` were byte-identical (653e24cf...), and the row held
zero articles. An empty row is a miss, the miss went to live NCBI, NCBI answered
429, and the retriever fail-closed with EvidenceUnavailable.

The row was empty because the seeding asked PubMed a DIFFERENT question and
stored the answer on the retriever's key. Against live NCBI that day:

    restrict_to_rehab=True  -> 0 results   (what ingest_from_pubmed sent)
    restrict_to_rehab=False -> 1 result    (what the retriever sends for
                                            every domain except exercise)

These pin the three ways that divergence happened, so the cache cannot silently
go back to answering a question nobody asked.
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from datetime import datetime, timezone

import pytest

from app.features.plan_generation.application.ports import EvidenceArticle, EvidenceQuery
from app.features.plan_generation.infrastructure.evidence_retriever import (
    _DOMAIN_INTERVENTION,
    PUBMED_FAILURE_SOURCES,
    EvidenceUnavailable,
    PubMedEvidenceRetriever,
    _cache_results_to_articles,
    _intervention_for,
)
from app.services import cached_evidence_store
from app.services.cached_evidence_store import _make_lookup_key, rehab_scope_for
from ops.seed_local_evidence_cache import (
    DOMAINS,
    _article_to_cache_row,
    pairs_from_patients,
    require_local_database,
    seed_pair,
)


def _run(coro):
    return asyncio.new_event_loop().run_until_complete(coro)


@dataclass
class _Audit:
    source: str = "pubmed_live"


class _SearchSpy:
    """Stands in for PubMedService.search, recording the scope it was asked for."""

    def __init__(self, *, articles=(), audit_source="pubmed_live"):
        self.calls: list[dict] = []
        self._articles = list(articles)
        self._audit_source = audit_source

    async def search(self, condition, intervention="rehabilitation", **kwargs):
        self.calls.append({"condition": condition, "intervention": intervention, **kwargs})
        return list(self._articles), _Audit(source=self._audit_source)


class _StubArticle:
    def __init__(self, pmid):
        self.pmid = pmid

    def to_dict(self):
        return {
            "pmid": self.pmid,
            "title": "Guideline",
            "journal": "J",
            "year": "2024",
            "url": f"https://pubmed.ncbi.nlm.nih.gov/{self.pmid}/",
            "abstract": "passage text",
        }


@pytest.fixture
def spy_pubmed(monkeypatch):
    """Bind a search spy into the lazily-imported PubMedService both paths use."""
    spy = _SearchSpy()

    def _install(**kwargs):
        replacement = _SearchSpy(**kwargs)
        spy.__dict__.update(replacement.__dict__)

        class _Svc:
            def __init__(self, *a, **k):
                pass

            async def search(self, *a, **k):
                return await spy.search(*a, **k)

        monkeypatch.setattr("app.services.rehab.pubmed_service.PubMedService", _Svc, raising=True)
        return spy

    return _install


class _FakeDb:
    """Enough Session for store_evidence_rows' insert path."""

    def __init__(self):
        self.added: list = []
        self.committed = False

    def query(self, *a, **k):
        class _Q:
            def filter(self, *a, **k):
                return self

            def first(self):
                return None

        return _Q()

    def add(self, obj):
        self.added.append(obj)

    def commit(self):
        self.committed = True

    def rollback(self):
        pass


def test_ingest_sends_the_scope_the_reader_will_search_under(spy_pubmed, monkeypatch):
    """The lookup key does not encode scope, so the seeder has to be told it.

    Before this argument existed the default welded
    `(rehabilitation OR physical therapy) AND` onto every seeded query, including
    the four domains the retriever explicitly unscopes."""
    spy = spy_pubmed(articles=[_StubArticle("111")])
    db = _FakeDb()

    _run(
        cached_evidence_store.ingest_from_pubmed(
            db,
            "poststroke dysphagia aspiration",
            "clinical practice guideline",
            restrict_to_rehab=False,
        )
    )

    assert spy.calls[0]["restrict_to_rehab"] is False


def test_a_failed_pubmed_call_stores_nothing(spy_pubmed):
    """A 429 is not a clinical zero.

    PubMedService never raises: an outage comes back as ([], audit) with a
    failure marker. Storing that wrote a row asserting no literature exists, on
    the key of a question that has literature, and it stayed active for the whole
    freshness window."""
    for failure_source in sorted(PUBMED_FAILURE_SOURCES):
        spy = spy_pubmed(articles=[], audit_source=failure_source)
        db = _FakeDb()

        result = _run(
            cached_evidence_store.ingest_from_pubmed(db, "any condition", "rehabilitation")
        )

        assert result is None, failure_source
        assert db.added == [], failure_source
        assert db.committed is False, failure_source
        assert spy.calls, "the search must still have been attempted"


def test_an_empty_but_successful_search_is_stored_as_the_answer_it_is(spy_pubmed):
    """The other side of the same distinction: 'asked, found nothing' is a result."""
    spy_pubmed(articles=[], audit_source="pubmed_live_empty")
    db = _FakeDb()

    result = _run(cached_evidence_store.ingest_from_pubmed(db, "any condition", "rehabilitation"))

    assert result is not None
    assert result["results"] == 0
    assert len(db.added) == 1


def test_what_the_seeder_writes_is_what_the_retriever_reads():
    """The seeder stores EvidenceArticles; the retriever reads PubMed dict shapes.

    `_cache_results_to_articles` drops any row missing pmid, url or a passage, so
    a serialisation that loses `passage` produces rows that look seeded in SQL and
    vanish on read — a miss that no count would reveal."""
    article = EvidenceArticle(
        pmid="40708460",
        title="Gaps in Guidelines on Long-Term Management",
        journal="Journal",
        year="2025",
        url="https://pubmed.ncbi.nlm.nih.gov/40708460/",
        is_guideline=True,
        source="pubmed",
        passage="a real abstract passage",
        domain="safety_policy",
    )

    read_back = _cache_results_to_articles([_article_to_cache_row(article)])

    assert len(read_back) == 1
    assert read_back[0].pmid == article.pmid
    assert read_back[0].passage == article.passage
    assert read_back[0].url == article.url
    assert read_back[0].is_guideline is True
    assert read_back[0].source == "evidence_cache"


def _fixture_mode(monkeypatch: pytest.MonkeyPatch, value: bool) -> None:
    """Turn the fixture gate on, on the settings object that is live RIGHT NOW.

    `tests/unit/test_env_file_is_hermetic.py` and
    `tests/unit/test_rate_limiter_condition.py` both `importlib.reload` the
    config module, which rebinds `app.core.config.settings` to a NEW instance.
    A test that captured the old object at import time then patches something
    nothing reads: these two passed alone and failed in the full suite, which is
    the worst way for a privacy test to fail — silently, and only sometimes.

    `_fixture_answered_stack` re-imports the module on every call, so resolving
    it the same way here is what makes the patch land where the gate looks.
    """
    import app.core.config as config

    monkeypatch.setattr(config.settings, "LLM_FIXTURE_MODE", value, raising=False)


def _miss_once(caplog, query: EvidenceQuery) -> None:
    """Drive one retrieval that misses the cache and finds nothing live."""

    async def _empty_cache(condition, intervention):
        return []

    async def _no_pubmed(_query, _intervention):
        return []

    retriever = PubMedEvidenceRetriever(cache_lookup=_empty_cache)
    retriever._search_pubmed = _no_pubmed  # type: ignore[method-assign]
    with caplog.at_level(logging.INFO):
        _run(retriever.retrieve(query))


def test_the_miss_line_a_production_log_keeps_carries_no_clinical_text(
    monkeypatch: pytest.MonkeyPatch, caplog
):
    """A condition is one patient's case, not a generic diagnosis.

    The values in the live table are `<diagnosis> ... orthostatic hypotension
    atrial fibrillation metoprolol` shapes -- diagnosis plus comorbidity plus the
    specific drug for one individual. `deidentify()` upstream removes direct
    identifiers and leaves the narrative, and application logs ship to
    aggregators that the encrypted patient tables never reach. So the line every
    environment emits names the row by the key it is filed under, and says how
    long the text was, which is what the same file already does twice within
    seventy lines.
    """
    _fixture_mode(monkeypatch, False)
    condition = "Empagliflozin dehydration orthostatic hypotension chronic kidney disease"
    _miss_once(caplog, EvidenceQuery(condition=condition, domain="safety_policy"))

    misses = [line for line in caplog.text.splitlines() if "evidence_cache_miss" in line]
    assert len(misses) == 1, caplog.text
    for word in ("Empagliflozin", "hypotension", "kidney"):
        assert word not in caplog.text, f"{word!r} reached the log: {caplog.text}"
    # And it still says which row, precisely: the key is the one the writer files
    # the row under, so `select * from evidence_cache where lookup_key = ...`
    # answers the operator's actual question.
    assert f"lookup_key={_make_lookup_key(condition, 'clinical practice guideline')}" in misses[0]
    assert f"condition_len={len(condition)}" in misses[0]
    # Named `lookup_key`, not `key`: `app/core/secure_logging.py` redacts
    # `key=<value>` as a secret, and the first form of this line arrived in the
    # container log as `key=***`, which identifies no row at all.
    assert "key=***" not in misses[0]
    # The plaintext demand line is the seeder's, and it is not in this log.
    assert "evidence_cache_demand" not in caplog.text


# The condition shape the live table actually holds: diagnosis, comorbidity and
# the specific drug for one individual, welded into one string by the
# interpretation stage. Every word of it is a case fingerprint.
_ONE_PATIENTS_CONCEPT = "Empagliflozin dehydration orthostatic hypotension chronic kidney disease"
_CLINICAL_WORDS = ("Empagliflozin", "dehydration", "orthostatic", "hypotension", "kidney")


def _drive_retrieval(caplog, *, query, cache_lookup=None, guideline_fallback=None, search=None):
    """One retrieval, with whichever tier is under test wired to fail."""
    retriever = PubMedEvidenceRetriever(
        cache_lookup=cache_lookup, guideline_fallback=guideline_fallback
    )
    if search is not None:
        retriever._search_pubmed = search  # type: ignore[method-assign]
    with caplog.at_level(logging.INFO):
        try:
            _run(retriever.retrieve(query))
        except EvidenceUnavailable:
            # The fail-closed path logs before it raises; the raise is not what
            # this test is about.
            pass


@pytest.mark.parametrize(
    "marker,wiring",
    [
        # The cache tier reports its own failure and falls through.
        ("evidence_cache_lookup_failed", "cache_error"),
        # The HOT path: a warm cache fires this on every successful lookup, so in
        # production it carries the concept more often than the miss line does.
        ("evidence_cache_hit", "cache_hit"),
        ("evidence_pubmed_failed", "pubmed_error"),
        ("evidence_guideline_failed", "guideline_error"),
        ("evidence_partial_source_failure", "guideline_error"),
    ],
)
def test_no_line_a_production_log_keeps_carries_the_patients_concept(
    monkeypatch: pytest.MonkeyPatch, caplog, marker, wiring
):
    """The redaction is a property of the file, not of one line in it.

    The miss line was redacted and the five around it were not, which is both an
    unchanged exposure -- read out of the running container on 2026-09-04, a
    20-minute window held 10 `evidence_cache_hit condition=<concept>` lines
    ungated by LLM_FIXTURE_MODE -- and the state that gets the plaintext form
    restored by the next author who needs the condition for a tool.

    `deidentify()` upstream strips direct identifiers and leaves the narrative,
    and application logs ship to aggregators the encrypted patient tables never
    reach. So every line names the row by `lookup_key`, which selects it in
    `evidence_cache` and is byte-identical to the key the writer files it under.
    """
    _fixture_mode(monkeypatch, False)
    condition = _ONE_PATIENTS_CONCEPT
    domain = "drug_interaction" if wiring == "cache_hit" else "safety_policy"
    query = EvidenceQuery(condition=condition, domain=domain)

    async def _raising_cache(_condition, _intervention):
        raise RuntimeError("evidence_cache unreachable")

    async def _hit_cache(_condition, _intervention):
        return [
            EvidenceArticle(
                pmid="40708460",
                title="Empagliflozin dehydration in chronic kidney disease",
                journal="Journal",
                year="2025",
                url="https://pubmed.ncbi.nlm.nih.gov/40708460/",
                source="evidence_cache",
                passage="a real abstract passage",
                domain=domain,
            )
        ]

    async def _no_pubmed(_query, _intervention):
        return []

    async def _raising_pubmed(_query, _intervention):
        raise RuntimeError("NCBI unreachable")

    async def _raising_guideline(_condition):
        raise RuntimeError("vector store unreachable")

    wirings = {
        "cache_error": {"cache_lookup": _raising_cache, "search": _no_pubmed},
        "cache_hit": {"cache_lookup": _hit_cache},
        "pubmed_error": {"search": _raising_pubmed},
        "guideline_error": {"search": _no_pubmed, "guideline_fallback": _raising_guideline},
    }
    _drive_retrieval(caplog, query=query, **wirings[wiring])

    lines = [line for line in caplog.text.splitlines() if marker in line]
    assert len(lines) == 1, f"{marker} fired {len(lines)} times: {caplog.text}"
    for word in _CLINICAL_WORDS:
        assert word not in caplog.text, f"{word!r} reached the log: {caplog.text}"
    # Still fully attributable: the key selects the row in `evidence_cache`.
    assert f"lookup_key={_make_lookup_key(condition, _intervention_for(query))}" in lines[0]
    assert f"condition_len={len(condition)}" in lines[0]
    # Named `lookup_key` and not `key`: `app/core/secure_logging.py` redacts
    # `key=<value>` as a secret, so the short form names no row at all.
    assert "key=***" not in lines[0]


# -- The scope the writer sends is the scope the reader will ask for --------


def test_the_two_lists_of_unscoped_domains_agree():
    """One rule, stated in two layers that cannot import each other.

    `app/services` does not depend on `app/features`, so the store keeps its own
    copy of which interventions the retriever reads unrestricted. A copy that
    drifts writes a real answer to the wrong question onto the right key, which
    is invisible in SQL -- the row looks seeded. This is the check that makes the
    copy safe.
    """
    for domain, intervention in _DOMAIN_INTERVENTION.items():
        assert rehab_scope_for(intervention) is (domain == "exercise"), domain
    # And with the patient's drugs welded on, which is what the retriever
    # actually reads for a medicated patient.
    assert rehab_scope_for("drug interaction AND (apixaban OR atorvastatin)") is False


@pytest.mark.parametrize(
    "intervention,expected_scope",
    [
        ("rehabilitation", True),
        ("clinical practice guideline", False),
        ("drug interaction", False),
        ("dietary supplement", False),
        ("diet therapy", False),
    ],
)
def test_the_admin_ingest_endpoint_sends_the_readers_scope(
    spy_pubmed, intervention, expected_scope
):
    """Through the endpoint, not through the function behind it.

    `POST /api/admin/evidence-cache/ingest` is the only API that can seed a row
    for the four non-exercise domains, and it is one of the two writers that had
    the scope wrong. Calling `ingest_from_pubmed` here instead asserted the
    derived DEFAULT and nothing about the call site: with
    `admin_evidence_cache.py:54` changed back to `restrict_to_rehab=True` — the
    exact defect — a test written that way stayed green. So the coroutine is
    driven with the request model and a stub session, which is the line itself.
    """
    from app.api.endpoints.admin_evidence_cache import IngestRequest, ingest_single

    spy = spy_pubmed(articles=[_StubArticle("111")])
    condition = "poststroke dysphagia aspiration"

    stored = _run(
        ingest_single(
            IngestRequest(condition=condition, intervention=intervention),
            db=_FakeDb(),
            current_user=None,
        )
    )

    assert spy.calls[0]["restrict_to_rehab"] is expected_scope
    assert spy.calls[0]["intervention"] == intervention
    # And the row it reports is filed on the key the retriever reads, so the
    # scope above is the scope of THIS key rather than of some other search.
    assert stored["lookup_key"] == _make_lookup_key(condition, intervention)


def test_the_weekly_bulk_writer_states_no_scope_and_lets_the_intervention_decide(
    spy_pubmed, monkeypatch
):
    """The other production writer, and the half of it a scope assertion misses.

    Every pair in `CONDITIONS` today names a rehabilitation intervention, so
    asserting the scope that reaches PubMedService can only ever see True and a
    hardcoded `restrict_to_rehab=True` at `cached_evidence_store.py:496` would
    satisfy it unchanged. The property that has to hold is that this writer
    states no scope at all, so the day one of the four unscoped terms joins the
    list it gets the reader's scope without anyone remembering to.
    """
    spy = spy_pubmed(articles=[_StubArticle("111")])

    _run(cached_evidence_store.bulk_ingest_common_conditions(_FakeDb()))

    assert spy.calls, "no search reached PubMedService"
    for call in spy.calls:
        assert call["restrict_to_rehab"] is rehab_scope_for(call["intervention"]), call

    kwargs_seen: list[dict] = []
    real = cached_evidence_store.ingest_from_pubmed

    async def _record(db, condition, intervention="rehabilitation", **kwargs):
        kwargs_seen.append(kwargs)
        return await real(db, condition, intervention, **kwargs)

    monkeypatch.setattr(cached_evidence_store, "ingest_from_pubmed", _record)
    _run(cached_evidence_store.bulk_ingest_common_conditions(_FakeDb()))

    assert kwargs_seen, "bulk_ingest_common_conditions ingested nothing"
    assert all("restrict_to_rehab" not in seen for seen in kwargs_seen), kwargs_seen


def test_an_explicit_scope_still_wins(spy_pubmed):
    """A caller writing rows the plan retriever does not read keeps its say."""
    spy = spy_pubmed(articles=[_StubArticle("111")])

    _run(
        cached_evidence_store.ingest_from_pubmed(
            _FakeDb(), "any condition", "drug interaction", restrict_to_rehab=True
        )
    )

    assert spy.calls[0]["restrict_to_rehab"] is True


# -- The seeder writes nothing it cannot stand behind -----------------------


class _UnavailableRetriever:
    async def retrieve(self, query):
        raise EvidenceUnavailable("PubMed source unavailable (audit.source='pubmed_error')")


def test_a_gap_writes_no_row_at_all():
    """The branch every 429 takes, and the whole reason this script exists.

    `EvidenceUnavailable` means NCBI was never successfully asked. Storing that
    as an empty row is what filled the cache with clinical zeros written from
    HTTP errors, and an empty row is a miss, so the next run asks NCBI again and
    earns the next 429. The invariant was pinned only on `ingest_from_pubmed`,
    which the seeder never calls.
    """
    db = _FakeDb()

    outcome, count = _run(
        seed_pair(db, _UnavailableRetriever(), "poststroke dysphagia", "safety_policy")
    )

    assert (outcome, count) == ("gap", 0)
    assert db.added == [], "a network fault was written to the cache as a clinical zero"
    assert db.committed is False


class _OneArticle:
    async def retrieve(self, query):
        return [
            EvidenceArticle(
                pmid="40708460",
                title="Guideline",
                journal="Journal",
                year="2025",
                url="https://pubmed.ncbi.nlm.nih.gov/40708460/",
                source="pubmed",
                passage="a real abstract passage",
                domain=query.domain,
            )
        ]


def test_a_seeded_pair_is_filed_under_the_key_the_retriever_reads():
    """The other half of the same branch: what a successful pair writes."""
    db = _FakeDb()
    outcome, count = _run(
        seed_pair(db, _OneArticle(), "poststroke dysphagia aspiration", "safety_policy")
    )

    assert (outcome, count) == ("seeded", 1)
    assert len(db.added) == 1
    assert db.added[0].lookup_key == _make_lookup_key(
        "poststroke dysphagia aspiration", "clinical practice guideline"
    )
    # A decay verdict the source never gave is not written. `EvidenceArticle`
    # carries no decay state, and the reader defaults an absent one to current.
    assert "decay_status" not in db.added[0].results_json[0]


def test_a_drug_qualified_pair_is_filed_under_the_clause_it_was_harvested_with():
    """The key `seed_pair`'s `intervention` argument exists to write.

    `_intervention_for` welds the patient's medications onto the drug-interaction
    clause, so a medicated patient looks the row up under
    "drug interaction AND (apixaban OR atorvastatin)". Both other `seed_pair`
    calls in this file pass the 4-argument form, so the argument was never
    exercised: with `seed_local_evidence_cache.py:275` changed back to
    `intervention = _intervention_for(query)` — the harvested clause discarded —
    the whole targeted suite stayed green while the row went to the bare key the
    retriever never asks for, which is the same miss on every subsequent run.
    """
    db = _FakeDb()
    condition = "total knee replacement"
    harvested = "drug interaction AND (apixaban OR atorvastatin)"

    outcome, count = _run(seed_pair(db, _OneArticle(), condition, "drug_interaction", harvested))

    assert (outcome, count) == ("seeded", 1)
    assert db.added[0].intervention == harvested
    assert db.added[0].lookup_key == _make_lookup_key(condition, harvested)
    # The key it must NOT be: the bare clause, which is what rebuilding the
    # intervention from the domain produces for a query carrying no drugs.
    assert db.added[0].lookup_key != _make_lookup_key(condition, "drug interaction")


# -- Where it is allowed to write at all ------------------------------------


def test_the_seeder_refuses_a_production_environment(monkeypatch: pytest.MonkeyPatch):
    """`evidence_cache` is global, unencrypted and shared by every clinic.

    The sibling probe refuses a non-loopback `--base-url`; this is the script
    that WRITES, and it had no guard at all. Pointed at a shared database it
    writes patient-derived condition text into every clinic's cache and drives a
    live NCBI burst from a production process.
    """
    monkeypatch.setenv("ENVIRONMENT", "production")

    with pytest.raises(SystemExit) as refusal:
        require_local_database()

    assert "refusing to run" in str(refusal.value)


def test_the_seeder_refuses_a_database_that_is_not_this_machine(
    monkeypatch: pytest.MonkeyPatch,
):
    """A dev ENVIRONMENT with an inherited DATABASE_URL is the realistic mistake."""
    from types import SimpleNamespace

    import app.db.database as database

    monkeypatch.setenv("ENVIRONMENT", "development")
    monkeypatch.setattr(
        database,
        "app_engine",
        SimpleNamespace(
            url=SimpleNamespace(host="myrehab-prod.postgres.database.azure.com", database="prod")
        ),
        raising=True,
    )

    with pytest.raises(SystemExit) as refusal:
        require_local_database()

    assert "postgres.database.azure.com" in str(refusal.value)


def test_the_local_stack_is_allowed(monkeypatch: pytest.MonkeyPatch):
    """The runbook runs this INSIDE the container, where the host is `postgres`.

    A literal loopback rule would refuse the documented procedure, so the guard
    accepts a single-label container alias and refuses every dotted name.
    """
    from types import SimpleNamespace

    import app.db.database as database

    monkeypatch.setenv("ENVIRONMENT", "development")
    monkeypatch.setattr(
        database,
        "app_engine",
        SimpleNamespace(url=SimpleNamespace(host="postgres", database="myrehab_local")),
        raising=True,
    )

    assert require_local_database() == "postgres/myrehab_local"


# -- Where the first pairs come from when the cache is empty ----------------


class _PatientsDb:
    """A db whose only query is the one `pairs_from_patients` makes."""

    def __init__(self, diagnoses):
        self._rows = [(d,) for d in diagnoses]

    def query(self, *_columns):
        rows = self._rows

        class _Q:
            def all(self):
                return rows

        return _Q()

    def close(self):
        pass


def test_the_bootstrap_pairs_are_the_ones_a_run_will_ask_for():
    """`--from-cache` cannot start a rebuilt database: it reads the table it fills.

    A hardcoded condition list would not have started it either, because the key
    a run looks up is built from the condition the interpretation stage emits,
    and on this stack that is the patient's diagnosis cut by
    `fixture_provider._subject_terms`. Measured live on 2026-09-04, the demand
    line for patient 4 read `condition=Rotator cuff repair six` — so the
    bootstrap is computed from the same source rather than guessed, or it seeds
    keys nothing looks up.
    """
    pairs = pairs_from_patients(
        _PatientsDb(
            [
                "Rotator cuff repair six months ago, left shoulder",
                "Ischaemic stroke with right-sided hemiparesis",
                None,
                "",
            ]
        )
    )

    conditions = sorted({condition for condition, _domain, _intervention in pairs})
    assert conditions == ["Ischaemic stroke with right-sided", "Rotator cuff repair six"]
    # Five domains for each, and no intervention: a drug clause carries the
    # patient's medications, and those come from the run, not from this table.
    assert len(pairs) == 2 * len(DOMAINS)
    assert {intervention for _c, _d, intervention in pairs} == {""}


def test_a_database_with_no_patients_seeds_nothing_rather_than_guessing():
    assert pairs_from_patients(_PatientsDb([])) == []


# -- The guard has to run before the session exists -------------------------


def test_the_guard_refuses_before_a_session_is_ever_opened(monkeypatch: pytest.MonkeyPatch):
    """Not that the guard works — that `run()` calls it, and calls it first.

    The three tests above drive `require_local_database()` directly and cover its
    logic in both directions. None of them touches its WIRING: with
    `seed_local_evidence_cache.py:292` replaced by `where = 'unguarded'`,
    restoring the unguarded `SessionLocal()` at :297 that the guard exists to
    prevent, the whole targeted suite stayed green. A guard nothing calls is the
    same defect class as the `restrict_to_rehab` parameter no caller passed.

    So this drives `run()` itself against a dotted database host and asserts both
    halves: it exits, and it exits with no session open — because a session is
    the thing that reaches the wrong database.
    """
    import argparse
    from types import SimpleNamespace

    import app.db.database as database
    from ops.seed_local_evidence_cache import run

    monkeypatch.setenv("ENVIRONMENT", "development")
    monkeypatch.setattr(
        database,
        "app_engine",
        SimpleNamespace(
            url=SimpleNamespace(host="myrehab-prod.postgres.database.azure.com", database="prod")
        ),
        raising=True,
    )
    opened: list[int] = []

    def _session():
        opened.append(1)
        return _PatientsDb([])

    monkeypatch.setattr(database, "SessionLocal", _session, raising=True)

    with pytest.raises(SystemExit) as refusal:
        _run(
            run(
                argparse.Namespace(
                    from_cache=False,
                    from_patients=True,
                    condition=None,
                    domain=None,
                    pause=0.0,
                    apply=False,
                )
            )
        )

    assert "postgres.database.azure.com" in str(refusal.value)
    assert opened == [], "SessionLocal() was reached on a database the guard refuses"


# -- The rows the fixed writer never touched --------------------------------


def _evidence_cache_only(rows):
    """A database holding nothing but `evidence_cache`, with these rows in it."""
    from sqlalchemy import create_engine
    from sqlalchemy.orm import Session as _Session

    from app.models.evidence_cache import EvidenceCache

    engine = create_engine("sqlite://")
    EvidenceCache.__table__.create(bind=engine)
    connection = engine.connect()
    session = _Session(bind=connection)
    for index, (condition, intervention, result_count) in enumerate(rows):
        session.add(
            EvidenceCache(
                condition=condition,
                intervention=intervention,
                lookup_key=f"{index:032d}",
                results_json=[{"pmid": "1"}] * result_count,
                result_count=result_count,
                refreshed_at=datetime(2026, 9, 1, tzinfo=timezone.utc),
                is_active=True,
            )
        )
    session.commit()
    return connection, session


def test_the_migration_retires_the_rows_the_writer_fix_left_answering():
    """Fixing `ingest_from_pubmed` fixed no row that was already written.

    A wrong-scope row is a real, PMID-bearing answer to
    `(rehabilitation OR physical therapy) AND <query>` sitting on the key of the
    unrestricted question the retriever asks. Nothing retires one:
    `store_evidence_rows` only ever upserts and only ever sets `is_active=True`,
    and `bulk_ingest_common_conditions` refreshes only its own
    rehabilitation-intervention list, so the non-exercise rows are never
    rewritten -- they keep answering until the 30-day freshness gate ages them
    out. This drives the migration itself, not the function under it, because
    the previous round's fix was to the writer and the rows were the half that
    stayed open.
    """
    import importlib.util

    from alembic.migration import MigrationContext
    from alembic.operations import Operations

    from app.models.evidence_cache import EvidenceCache

    connection, session = _evidence_cache_only(
        [
            # Written by the old writer under the rehabilitation scope, on the key
            # of the unscoped question. Non-empty, so it reaches the doctor.
            ("poststroke dysphagia aspiration", "clinical practice guideline", 2),
            # The drug clause carries the patient's medications; the head term is
            # what decides the scope.
            ("total knee replacement", "drug interaction AND (apixaban OR atorvastatin)", 3),
            # The reader asks THIS one under the rehabilitation scope, so the old
            # writer was right about it and it must survive.
            ("stroke", "rehabilitation", 5),
            # Empty and unscoped: already a miss at retrieval time, so retiring it
            # changes no read and costs a write.
            ("fall prevention elderly", "diet therapy", 0),
        ]
    )
    spec = importlib.util.spec_from_file_location(
        "v1101", "alembic/versions/v1101_retire_wrong_scope_evidence_rows.py"
    )
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)

    context = MigrationContext.configure(connection)
    with Operations.context(Operations(context)):
        migration.upgrade()

    session.expire_all()
    state = {
        row.intervention: row.is_active
        for row in session.query(EvidenceCache).order_by(EvidenceCache.id)
    }
    connection.close()

    assert state["clinical practice guideline"] is False
    assert state["drug interaction AND (apixaban OR atorvastatin)"] is False
    assert state["rehabilitation"] is True, (
        "the exercise domain IS read under the rehabilitation scope, so its rows "
        "were never wrong and retiring them is a self-inflicted cache miss"
    )
    assert state["diet therapy"] is True
