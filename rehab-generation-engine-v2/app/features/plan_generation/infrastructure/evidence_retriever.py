"""Evidence retriever adapter — V4 hybrid layer (Slice 1).

Concrete `EvidenceRetriever` wrapping the production PubMed service. When the
internal registry does not cover a condition, the use case calls this to GROUND
the generated plan in real, graded external evidence.

Sources, in order:
    0. Local evidence cache (optional; PubMed answers stored earlier, wired
       when a db session is given). A hit is served; a miss or an unreadable
       cache goes to PubMed.
    1. PubMed (NCBI E-utilities, via PubMedService.search) — the only external
       source.

Contract (enforced by the port):
  * Never fabricates. Every EvidenceArticle carries a real PMID + URL returned by
    NCBI; these are validated again before the plan is saved (hard PMID gate).
  * Sources are internal-only. This adapter returns evidence for grounding +
    audit; the caller MUST NOT surface PMIDs/URLs to the doctor or patient.
  * Raises EvidenceUnavailable when PubMed fails (not when it answers with
    nothing), so the use case can fail closed (never emit an ungrounded plan
    on a registry miss) and an outage never reads as a literature gap.
"""

from __future__ import annotations

import asyncio
import inspect
from contextlib import contextmanager, nullcontext
from contextvars import ContextVar
from typing import Iterator
import logging
import time
import unicodedata
from copy import deepcopy
from dataclasses import asdict, is_dataclass, replace
from typing import Any, Awaitable, Callable, Sequence

from app.features.plan_generation.application.ports import (
    DrugLabelLookup,
    DrugLabelLookupCancelled,
    EvidenceArticle,
    EvidenceQuery,
)
from app.features.plan_generation.domain.errors import EvidenceSourceUnreachable
from app.services.rehab.retraction_metadata import is_retraction
from .source_permission_repo import PermissionAuthorityError

# One definition of "PubMed did not answer", shared with the offline ingest that
# writes the cache this retriever reads. Two copies of this set is how a row
# written from a 429 came back to the retriever as a clinical zero.
# `_make_lookup_key` comes from the same place for the same reason: a miss is
# reported by the key the row would be filed under, and a second implementation
# of that key would name rows that do not exist.
from app.services.cached_evidence_store import PUBMED_FAILURE_SOURCES, _make_lookup_key

logger = logging.getLogger(__name__)


_MIN_SEARCH_TERM_LEN = 2


def has_searchable_terms(text: str) -> bool:
    """Can PubMed actually READ this condition, or will it silently ignore it?

    THE DEFECT THIS GUARDS. Measured live against the real NCBI API on
    2026-07-27, through this very retriever:

        "Ишемик инсульт, ... гемипарез"  (uz-cyrl)  -> 10 articles
        "Хроническая обструктивная ..."  (ru)       -> 10, IDENTICAL PMIDs
        "зжщхэюя ъьы"              (keyboard mash)  -> 10, IDENTICAL PMIDs
        "Ischemic stroke spastic hemiparesis"       -> 10, ZERO overlap

    Three different inputs, one of them gibberish, returned the byte-identical
    pack. PubMed's term mapping DISCARDS non-Latin tokens, so the query collapses
    to the bare domain term ("rehabilitation", a table since removed) and NCBI returns
    ten generic rehabilitation reviews — ACL reconstruction, rotator cuff repair,
    dyspareunia — for a stroke patient.

    That is worse than retrieving nothing. The plan reports `evidence_retrieved=10`
    and looks healthy; `evidence_retrieval_empty` never fires because the list is
    not empty; and 4 AI-invented exercises were measured in production being
    grounded against that generic pack. A silent degraded tier, on the primary
    language of an Uzbek/Russian-first platform.

    Uzbek LATIN is deliberately NOT blocked: PubMed ANDs its unmatched Latin words
    and returns an honest 0, so blocking it would suppress a correct answer to fix
    a different bug.

    STRUCTURAL BY CHARTER: this cannot name a disease, a drug or a body region.
    It asks one question — does the
    text contain a token PubMed's Latin term index can match at all?
    """
    text = text or ""
    # ANY letter of a non-Latin script disqualifies the whole condition, not
    # just its own token. A mixed-script diagnosis is the trap: measured live
    # 2026-07-27, "Церебрал фалаж, спастик диплегия, GMFCS II" contains the
    # Latin acronym GMFCS, so an "at least one Latin token" rule passed it
    # through — and PubMed still discarded the Cyrillic carrying the actual
    # meaning and returned the generic pack (10/10 overlap). The clinical
    # content, not a stray acronym, has to be indexable.
    #
    # The test is the letter's SCRIPT, not ASCII. "Any non-ASCII letter" also
    # refused the Latin diacritics of Guillain-Barré, Ménière, Sjögren and
    # Behçet (C5-1), so a schema-valid diagnosis returned an empty pack before
    # its plain-ASCII search terms were tried. Outbound terms are folded to
    # their ASCII letters (`_outbound_term`), so PubMed receives the same
    # letters either way.
    if any(ch.isalpha() and not _is_latin_letter(ch) for ch in text):
        return False
    for raw in text.replace(",", " ").replace(";", " ").split():
        token = "".join(ch for ch in raw if ch.isalpha())
        if len(token) >= _MIN_SEARCH_TERM_LEN:
            return True
    return False


def _is_latin_letter(ch: str) -> bool:
    """Structural: the Unicode character name says which script a letter is in."""
    if ch.isascii():
        return True
    return unicodedata.name(ch, "").startswith("LATIN ")


def _outbound_term(text: str) -> str:
    """The question text as PubMed receives it: Latin diacritics folded to ASCII.

    Compatibility decomposition splits "é" into "e" plus a combining accent,
    and the accent is dropped. No word is added, removed or reordered.
    """
    decomposed = unicodedata.normalize("NFKD", text or "")
    folded = "".join(ch for ch in decomposed if not unicodedata.combining(ch))
    return " ".join(folded.split())


class EvidenceUnavailable(EvidenceSourceUnreachable, RuntimeError):
    """Raised when every evidence source failed (not 'no results' — actual failure).

    'No results found' is an empty list (a real, grounded answer: nothing exists).
    This exception means we could not reach the evidence at all, which on a
    registry miss must trigger fail-closed in the use case.
    """


# THE DOMAIN IS A LABEL, NEVER A SEARCH WORD (HX A#14-15, A§4.3b, F4a, CC).
#
# A domain -> intervention table used to weld "rehabilitation", "drug
# interaction", "dietary supplement", "diet therapy" or "clinical practice
# guideline" onto every question that arrived without its own intervention, and
# a domain-only exercise question was searched under PubMedService's
# "(rehabilitation OR physical therapy)" clause. That is clinical search
# vocabulary written in code: it decided what literature a patient's question
# could reach. Every question is searched as written (its condition, its
# intervention, its drugs); the domain only labels the answer.

# Maximum PubMed answers threaded into the author prompt (EV-7: chosen by
# `select_by_relevance_rank`). The merged pack reached 2-49 full abstracts per
# job on staging 2026-09-29 (up to 124k chars, 9.3% of them cited).
_MAX_EVIDENCE_FOR_PROMPT = 12


def select_by_relevance_rank(
    answers: Sequence[Sequence[Any]], top_n: int | None = _MAX_EVIDENCE_FOR_PROMPT
) -> list[str]:
    """The PMIDs the prompt keeps, chosen rank by rank in PubMed's own relevance order (EV-7).

    `answers` holds one ranked answer per distinct question, in the order the
    questions were planned, each in the order the source returned it (PubMed
    esearch `sort=relevance`, pubmed_service.py). Rank 1 of every question is
    kept first, whatever the cap: a question that returned anything is never
    left without its most relevant article. Then rank 2 of every question,
    rank 3, ... until `top_n` PMIDs are kept (None or <= 0: no cap). An article
    two questions returned occupies one slot.

    The strength order it replaced (publication type, then year) discarded
    the source's relevance order inside each question. Measured on
    the 8 recorded staging packs that were never capped (2026-10-04; the full
    retrieved answer is visible), re-capped at 1..11: rank order kept every
    cited article from a cap of 9, the strength order from 10, and rank order
    kept at least as many cited articles at every cap from 6 up. Each article
    still reaches the model with its own type flags (is_systematic_review,
    is_rct, ...), so strength is read, not hidden.

    Deterministic: same answers, same result. No term, topic or source is
    named here.
    """
    ranked = [list(dict.fromkeys(str(getattr(a, "pmid", "") or "").strip() for a in answer)) for answer in answers]
    ranked = [[pmid for pmid in answer if pmid] for answer in ranked]
    cap = top_n if top_n and top_n > 0 else None
    kept: list[str] = []
    seen: set[str] = set()
    for rank in range(max((len(answer) for answer in ranked), default=0)):
        for answer in ranked:
            if rank >= len(answer) or answer[rank] in seen:
                continue
            if rank and cap is not None and len(kept) >= cap:
                continue
            seen.add(answer[rank])
            kept.append(answer[rank])
    return kept


def _drug_or_group(query: EvidenceQuery) -> str:
    """`(a OR b OR c)` for the question's drugs, or `""`.

    OR, not AND: a patient on three drugs has evidence about any one of them and
    almost never about all three together. Parentheses are stripped from the
    names because they are structural in a PubMed term — a name carrying one
    would corrupt the grammar.
    """
    names = [
        " ".join(str(d).replace("(", " ").replace(")", " ").split())
        for d in (query.drugs or ())
        if isinstance(d, str) and str(d).strip()
    ]
    # ONE DRUG SET, ONE SEARCH. OR is commutative, so the order Call 1 listed
    # the drugs in names no different question; the memo key already sorted
    # them while this clause did not, so the same set in another order was a
    # second key and a second NCBI search (HX A§4.2 class).
    unique = sorted({n for n in names if n}, key=lambda n: (n.casefold(), n))
    return f"({' OR '.join(unique)})" if unique else ""


def _fixture_answered_stack() -> bool:
    """True only where every generation stage is answered from local fixtures.

    `LLM_FIXTURE_MODE` is the one flag in this process that cannot be true in
    production: `Settings.validate_fixture_mode` refuses to construct a
    configuration carrying it unless ENVIRONMENT is development or test, so the
    process does not start rather than starting and logging more than it should.
    It gates the single line here that carries a patient's clinical concept in
    plaintext, for a seeding harvester that only ever runs locally.
    """
    try:
        from app.core.config import settings

        return bool(getattr(settings, "LLM_FIXTURE_MODE", False))
    except Exception:  # noqa: BLE001 — a config read must never break retrieval
        return False


def _intervention_for(query: EvidenceQuery, *, qualifiers: bool = True) -> str:
    """The intervention clause this query searches under, drugs included.

    `qualifiers=False` drops the population and rehabilitation-phase phrases
    and keeps the question's topic (condition, intervention, drugs). PubMed
    ANDs every word of a free-text phrase, so "Adults 9 days after primary
    total knee arthroplasty" AND "Early postoperative rehabilitation" made a
    routine TKA question return nothing (production job bab41339, 2026-09-06:
    five questions, one article; the same topics without the qualifiers: 19,
    4, 2 — measured live against esearch).
    """
    # An empty intervention is schema-valid (a question about the condition
    # itself). It used to raise an untyped ValueError while the memo key was
    # built, outside every handler, and cancel all sibling searches (C5-2).
    # The question as written is searched: its condition, and its drugs.
    clauses = [query.intervention.strip()] if query.intervention.strip() else []
    if qualifiers:
        clauses.extend(
            value.strip()
            for value in (query.population, query.rehabilitation_phase)
            if value and value.strip()
        )
    drugs = _drug_or_group(query)
    if drugs:
        clauses.append(drugs)
    return " AND ".join(f"({clause})" for clause in clauses)


# A STRUCTURED QUESTION'S RESULTS ARE NOT RE-SCREENED BY WORD OVERLAP (EV-2).
#
# Relevance to the question is decided twice, by the two parties that can
# decide it: PubMed, whose automatic term mapping and MeSH indexing answered
# the exact terms searched, and the model verifier, which judges every claim
# against the article's passage. A literal-prefix screen between them could do
# neither. Replayed on the recorded staging rows
# (tests/fixtures/staging_evidence_replay_20261004.json):
#   df81cf0a  "neurorehabilitation"  0 of 10 kept — PubMed searched
#             "neurological rehabilitation"[MeSH]; the job stopped as
#             EVIDENCE_NOT_FOUND after paid Call 1 with ten sources in hand.
#   cb795dc4  "speech therapy"       5 of 10 kept — dropped "Melodic intonation
#             therapy in post-stroke nonfluent aphasia", kept "Liraglutide in
#             acute minor ischemic stroke".
# It also screened with the long-form question words while the search had used
# the short assessor terms, and it needed a hand-kept vocabulary
# (`_RELEVANCE_NOISE`: "rehabilitation", "exercise", "chronic", ...) to work at
# all — a clinical word list, which this engine may not carry. The legacy
# domain-only path that still used that screen (and a narrative-trimming
# vocabulary) is deleted: production builds structured questions only
# (candidate_pipeline `_retrieve`), and no question is screened by a word list.


def _pubmed_query_forms(query: EvidenceQuery) -> list[tuple[str, str, str]]:
    """The outbound forms of one question, most faithful first.

    1. The assessor's index terms (search_condition/search_intervention), with
       the question's drugs.
    2. The question's own condition and intervention, with its drugs.
       Population and phase prose is never sent: it stays in the question for
       the verifier. AND-ing those sentences produced 19/20 empty first
       searches in the four-case staging run.
    3. Only when the question carries drugs: forms 1 and 2 without them
       (`drug_qualifier_dropped`). PubMed ANDs every clause, so a drug the
       model attached to an exercise question emptied it: staging aa715cc2,
       "(stretching) AND ((baclofen))" returned 0 and stopped the job (EV-3).
       The drug is a qualifier, like population and phase; the form that
       answered is recorded on the search row, and the verifier still judges
       every claim against the passages it was given.

    Each form is tried only if the previous one found nothing. A form whose
    text PubMed cannot read (a non-Latin script) is skipped, never sent and
    never raised (C5-2). No synonym, term or word list is involved.
    """
    drugs = _drug_or_group(query)
    question_intervention = _outbound_term(query.intervention)
    bases: list[tuple[str, str, str]] = []
    core_condition = _outbound_term(query.search_condition or "")
    core_intervention = _outbound_term(query.search_intervention or "")
    # The core intervention may be empty only when the question itself names no
    # intervention; otherwise an empty core would broaden the topic.
    if (
        core_condition
        and has_searchable_terms(core_condition)
        and (has_searchable_terms(core_intervention) if core_intervention else not question_intervention)
    ):
        bases.append((core_condition, core_intervention, "assessor_search_terms"))
    question_condition = _outbound_term(query.condition)
    if has_searchable_terms(question_condition) and (
        not question_intervention or has_searchable_terms(question_intervention)
    ):
        dropped = bool(query.population.strip() or query.rehabilitation_phase.strip())
        bases.append(
            (
                question_condition,
                question_intervention,
                "population_phase_qualifiers_dropped" if dropped else "question_topic",
            )
        )

    def clause(intervention: str, with_drugs: bool) -> str:
        parts = [intervention] if intervention else []
        if with_drugs and drugs:
            parts.append(drugs)
        return " AND ".join(f"({part})" for part in parts)

    forms: list[tuple[str, str, str]] = []
    seen: set[tuple[str, str]] = set()
    passes = [(True, "")] + ([(False, "+drug_qualifier_dropped")] if drugs else [])
    for with_drugs, suffix in passes:
        for condition, intervention, label in bases:
            form = (condition, clause(intervention, with_drugs))
            if form in seen:
                continue
            seen.add(form)
            forms.append((*form, label + suffix))
    # 4. The intervention wording dropped. PubMed ANDs every word of the
    #    question's intervention phrase, and the model's wording of a question
    #    ("acute postoperative red flags", "exercise stop criteria") is its label
    #    for a concept, not index vocabulary: staging job 99b33e08 (2026-10-16)
    #    answered four required total-hip-arthroplasty questions with 0 sources,
    #    measured live as 0 for the phrase and for its widened form while the
    #    condition under the rehabilitation scope gave 548. A drug question keeps
    #    its drugs (the question IS the drug) and no rehabilitation scope (EV5);
    #    any other question is searched as its condition under the product's
    #    rehabilitation scope (`_search_pubmed`). The verifier judges every claim
    #    against the passages it is given (EV-2); the form that answered is on
    #    the search row. Never a word list: the scope is the product's own.
    if question_intervention or core_intervention:
        for condition in dict.fromkeys(c for c, _, _ in bases):
            form = (condition, clause("", True))
            if form not in seen:
                seen.add(form)
                forms.append((*form, "intervention_dropped"))
    return forms


def build_pubmed_term(query: EvidenceQuery) -> str:
    """The first actual outbound form, sharing composition with retrieval ("" if none)."""
    forms = _pubmed_query_forms(query)
    if not forms:
        return ""
    condition, intervention, _ = forms[0]
    return f"({condition}) AND ({intervention})" if intervention else f"({condition})"


def _source0_identity(query: EvidenceQuery) -> tuple[str, str]:
    """(condition, intervention) under which the local evidence cache files this question.

    The key must name everything that determines the search (C5-5): the
    question's intervention clause and drugs, the assessor terms actually
    searched first, and the result count. Two questions that differ only in
    their search terms used to share one row, as the job memo once did.
    """
    condition = (query.condition or "").strip()
    intervention = _intervention_for(query)
    return condition, (
        f"{intervention} | search: {(query.search_condition or '').strip()}"
        f" / {(query.search_intervention or '').strip()} | n={query.max_results}"
        + (f" | scope={query.publication_scope}" if _lifted(query) else "")
    )


def _lifted(query: EvidenceQuery) -> bool:
    """A question searched with every publication type and no date window (SPEC-SOURCES)."""
    return getattr(query, "publication_scope", "systematic_recent") == "all_publication_types"


# EVERY AUDIT ROW ONE RETRIEVAL RECORDS, AND NOTHING ELSE'S.
#
# `asyncio` copies the context into each Task, so a basket set inside one
# retrieval is invisible to the others running beside it. That makes the
# isolation a property of the runtime rather than of arithmetic on a shared
# list — which is what failed: the checkpoint wrapper sliced a cumulative list
# from a length captured before an `await`, and with
# `CandidatePipeline._RETRIEVAL_CONCURRENCY = 3` each retrieval carried away the
# rows of every retrieval that had finished before it. Live jobs 9294000b,
# 678e7d78 and 2a7c16da all reported roughly three times the search rows they
# had searches, in the exact x3/x2/x1 shape three racing coroutines produce.
_CALL_AUDIT: ContextVar[list[dict[str, Any]] | None] = ContextVar(
    "evidence_call_audit", default=None
)


# WHAT HAPPENED TO ONE QUESTION'S EVIDENCE, BETWEEN THE INDEX AND THE PACK.
#
# The pipeline could not tell "PubMed returned nothing" from "returned, then
# dropped": staging df81cf0a's audit held 10 retrieved, 0 kept, with no
# per-question account. The shared retrieval task fills one funnel per memo
# key (the task copies this context at creation), and every caller's
# `retrieval_summary` row carries it under its own query_id.
_FUNNEL: ContextVar[dict[str, Any] | None] = ContextVar("evidence_funnel", default=None)


def _funnel() -> dict[str, Any]:
    funnel = _FUNNEL.get()
    return funnel if funnel is not None else {}


def record_call_audit(row: dict[str, Any]) -> None:
    """Put one audit row into the retrieval currently being captured, if any.

    THE CONTRACT, in one function. A retriever records through here (directly or
    via `PubMedEvidenceRetriever._record_query_audit`) so the checkpoint wrapper
    can take exactly its own rows instead of slicing a list three concurrent
    retrievals are appending to.
    """
    basket = _CALL_AUDIT.get()
    if basket is not None:
        basket.append(row)


@contextmanager
def capture_call_audit() -> Iterator[list[dict[str, Any]]]:
    """Collect exactly the audit rows recorded inside this block."""
    rows: list[dict[str, Any]] = []
    token = _CALL_AUDIT.set(rows)
    try:
        yield rows
    finally:
        _CALL_AUDIT.reset(token)


# How long a live answer's cache write may take before it is abandoned. It runs
# inside the pipeline's evidence deadline, and a starved app pool waits up to its
# 30 s pool_timeout for a connection.
_WRITE_THROUGH_TIMEOUT_S = 2.0

# How long a cache READ may take before retrieval asks the source instead. Its
# own constant: the exact-cache read used to borrow the write timeout above, and
# the Source-0 read had none. Either way an expiry or error STOPPED the job
# after paid Call 1, although PubMed (free) was reachable (C5-3). A cache is an
# optimisation: an unreadable one is recorded and treated as a miss.
_CACHE_READ_TIMEOUT_S = 2.0

# ONE LIVE SEARCH PER EXACT REQUEST IN THIS PROCESS (UA-5).
#
# The job memo shares work inside one generation; a worker process runs several
# generations on one event loop, and two of them missing the same exact request
# at the same moment each dispatched it. The task is registered here under the
# request's exact identity (the key of the exact-request cache) until it
# finishes; a second generation awaits it, ledgers it as shared and screens the
# answer itself. Keyed by event loop as well, because a task belongs to its loop.
_INFLIGHT_SEARCHES: dict[tuple[int, str], "asyncio.Task[Any]"] = {}
# Readers per shared task, across every generation awaiting it: the last reader
# leaving cancels the work, never one generation's departure alone.
_TASK_READERS: dict["asyncio.Future[Any]", int] = {}


class PubMedEvidenceRetriever:
    """EvidenceRetriever backed by PubMedService (the only external source), with
    an optional local cache of PubMed answers in front of it. Satisfies the
    EvidenceRetriever Protocol structurally."""

    def __init__(
        self,
        *,
        cache_lookup: Callable[[str, str], Awaitable[list[EvidenceArticle]]] | None = None,
        cache_store: Callable[[str, str, list[EvidenceArticle]], Awaitable[None]] | None = None,
        exact_cache_lookup: Callable[..., Any] | None = None,
        exact_cache_store: Callable[..., Any] | None = None,
        retraction_lookup: Callable[[list[str]], Awaitable[set[str] | None]] | None = None,
        publication_type_refresh: Callable[[list[str]], Awaitable[dict[str, list[str]]]] | None = None,
        label_source: Any | None = None,
        before_source: Callable[[], Awaitable[None]] | None = None,
        after_source: Callable[[Any], Awaitable[None]] | None = None,
        source_network: Callable[..., Any] | None = None,
    ) -> None:
        """Injected callables keep this adapter free of SQLAlchemy and unit-testable:

        * ``cache_lookup`` — async ``(condition, intervention) -> [EvidenceArticle]``
          reading the local evidence cache (the offline-first hot path). A hit
          short-circuits the live NCBI call. When omitted, the cache tier is off.
        * ``cache_store`` — async (condition, intervention, articles) filing a successful live answer under the lookup key.
        """
        self._cache_lookup = cache_lookup
        self._cache_store = cache_store
        self._exact_cache_lookup = exact_cache_lookup
        self._exact_cache_store = exact_cache_store
        self._retraction_lookup = retraction_lookup
        # Re-reads NCBI's current publication types for sources that were not
        # fetched in this job (EV-1); wired by `build_evidence_retriever`.
        self._publication_type_refresh = publication_type_refresh
        # The regulatory drug labels (drug_label_source; SPEC-SOURCES), read for
        # the label domains' questions that name drugs. None: not wired.
        self._label_source = label_source
        self._before_source = before_source
        self._after_source = after_source
        self._source_network = source_network
        # SAME QUESTION, ASKED ONCE.
        #
        # Four independent paths retrieve evidence in one generation -- the
        # safety pass, the registry-gap pass, per-phase needs and per-claim
        # needs -- and each issued its own NCBI round trip. Measured live on a
        # grade-I ankle sprain, 2026-09-02: 24 NCBI calls of which 12 were exact
        # repeats. The same query and the same PMID set were fetched FOUR times:
        #     esearch  "(lateral ankle sprain rehabilitation) AND ..."  x4
        #     esummary  same 8 pmids                                    x4
        #     efetch    same 8 pmids                                    x4
        #
        # The `evidence_cache` tier above does not prevent it: that table is
        # filled by the weekly ingest job, and a live retrieval never writes
        # back, so repeat lookups inside a single run all miss and all go to the
        # network.
        #
        # This memo is JOB-SCOPED by construction -- `build_evidence_retriever`
        # is called once per generation in the worker -- so nothing is shared
        # between patients, clinics or runs, and the process holds it only for
        # the life of that job. Identical query in, identical documents out;
        # applicability and claim ownership are decided downstream per claim and
        # are untouched.
        self._run_memo: dict[tuple, list[EvidenceArticle]] = {}
        self._query_audit: list[dict[str, Any]] = []

    @property
    def query_audit(self) -> list[dict[str, Any]]:
        """Job-local search provenance, including empty and failed searches.

        This contains clinical query text: persist with the governed case audit,
        never dump it to application logs. Return a copy so callers cannot alter
        the record or couple later retrievals to an already frozen snapshot.
        """
        return deepcopy(getattr(self, "_query_audit", []))

    def _record_query_audit(self, query: EvidenceQuery, **details: Any) -> None:
        if not hasattr(self, "_query_audit"):
            self._query_audit = []
        row = {"query": asdict(query), "query_id": query.query_id, **details}
        self._query_audit.append(row)
        # AND INTO THIS CALL'S OWN BASKET, when a caller opened one. The
        # checkpoint wrapper used to take its rows by slicing this cumulative
        # list from a length captured before an `await`, while three retrievals
        # ran concurrently and appended to it — so each one carried away the
        # rows of everything that finished before it. See
        # `capture_call_audit` and
        # `tests/unit/test_each_retrieval_records_only_its_own_audit.py`.
        record_call_audit(row)

    async def _write_through(
        self, condition: str, intervention: str, lookup_key: str, articles: list[EvidenceArticle]
    ) -> None:
        """A live answer is filed under the key the next lookup asks (A-CALL-4).

        Best-effort and bounded: a write that fails or outlasts
        `_WRITE_THROUGH_TIMEOUT_S` is logged and abandoned, never a failed
        generation. Only a SUCCESSFUL, non-empty search reaches here, so an outage
        is never cached as an answer.
        """
        # getattr: an adapter built without __init__ (see `retrieve`) has no
        # store, and this runs inside the PubMed try, where an AttributeError
        # would turn a successful search into a failed one.
        store = getattr(self, "_cache_store", None)
        if store is None:
            return
        try:
            # ponytail: the timeout frees this search, not the executor thread;
            # a starved pool keeps it waiting up to pool_timeout (30 s). Give
            # this write a bounded checkout (its own small engine, pool_timeout
            # ~2 s) if pool waits show.
            await asyncio.wait_for(
                store(condition, intervention, articles), _WRITE_THROUGH_TIMEOUT_S
            )
        except Exception as exc:  # noqa: BLE001 - the cache is an optimisation
            logger.warning(
                "evidence_cache_write_through_failed lookup_key=%s reason=%s",
                lookup_key,
                type(exc).__name__,
            )

    async def retrieve(self, query: EvidenceQuery) -> list[EvidenceArticle]:
        """Retrieve for one domain, stamping every article with which one.

        Stamped HERE rather than in the three constructors below, because this is
        the only place that knows the query, and a future fourth constructor
        cannot forget. Without the stamp the prompt cap is domain-blind and the
        third domain a case raises gets zero slots.
        """
        # Lazily created: subclasses and test doubles construct this adapter
        # without calling __init__, and a missing memo must degrade to "no
        # memo", never to an AttributeError on the evidence path.
        memo = getattr(self, "_run_memo", None)
        if memo is None:
            memo = {}
            self._run_memo = memo
        # THE KEY IS WHAT DETERMINES THE SEARCH, AND `domain` DOES NOT.
        #
        # `domain` is a LABEL layer 1 attaches to its own question — "exercise",
        # "safety", "progression". It never reaches the query string, and the
        # return path below says so in as many words: "two domains may
        # legitimately ask the same question and each needs its own domain on
        # the articles", which is why the stamp is applied per call AFTER the
        # memo. Keeping it in the key meant the same clinical question asked
        # under three labels was three paid searches, and the memo could never
        # hit at all.
        #
        # MEASURED, staging job 9294000b (English, build cb234ea, 2026-09-07),
        # the four-language benchmark: `retrieve() calls: 12, memo hits: 0`,
        # 20 PubMed searches for 8 distinct query strings, five of those strings
        # issued exactly three times. Removing the label from the key is what
        # makes the memo — and therefore the task-sharing above — actually work.
        key = (
            (query.condition or "").strip().lower(),
            query.icd10_code,
            query.max_results,
            tuple(sorted(query.drugs or ())),
            query.intervention.strip(),
            query.population.strip(),
            query.rehabilitation_phase.strip(),
            _intervention_for(query),
            (query.search_condition or "").strip(),
            (query.search_intervention or "").strip(),
        ) + ((query.publication_scope,) if _lifted(query) else ())
        started = time.monotonic()
        memo_hit = key in memo
        # THE MEMO HOLDS THE WORK, NOT THE ANSWER. It used to hold the answer,
        # with an `await` between the miss and the write — and `_retrieve`
        # dispatches these under `asyncio.gather` with
        # `CandidatePipeline._RETRIEVAL_CONCURRENCY = 3`. Three identical
        # questions entered that window together, all three found the memo
        # empty, and all three searched.
        #
        # MEASURED, staging job d51540bf (Uzbek Cyrillic, build c2c7133,
        # 2026-09-07): 23 PubMed searches for 9 distinct queries, most repeated
        # exactly three times. The repeat count IS the concurrency; that is the
        # defect's signature, not a coincidence. Three of those nine questions
        # return nothing at all and were asked nine times between them.
        #
        # Holding the task means the second caller awaits the first caller's
        # search instead of starting its own. Nothing clinical is decided here:
        # one question is asked once.
        funnels = getattr(self, "_funnels", None)
        if funnels is None:
            funnels = self._funnels = {}
        if not memo_hit:
            funnels[key] = {"source": "none", "forms": [], "retrieved": 0, "dropped": {}}
            token = _FUNNEL.set(funnels[key])
            try:
                memo[key] = asyncio.ensure_future(self._retrieve_for(query))
            finally:
                _FUNNEL.reset(token)
        else:
            logger.info(
                "evidence_retrieval_memo_hit domain=%s condition_len=%d",
                query.domain,
                len(key[0]),
            )
        pending = memo[key]
        try:
            # A test double may seed the memo with the articles themselves; a
            # live run always holds the task. Both are answered the same way.
            articles = await self._await_shared_work(memo, key, pending)
        except Exception as exc:
            # A FAILURE IS NOT AN ANSWER. Left in the memo it would make one
            # unreachable provider permanent for the rest of the generation.
            if memo.get(key) is pending:
                memo.pop(key, None)
            self._record_query_audit(
                query,
                kind="retrieval_summary",
                outcome="failed",
                error_class=type(exc).__name__,
                memo_hit=memo_hit,
                duration_ms=round((time.monotonic() - started) * 1000, 3),
                pmids=[],
                estimated_cost_usd=None,
            )
            from app.features.plan_generation.application.evidence_gaps import (
                classify_source_failure,
                source_gap_row,
            )

            # ONE SOURCE THAT CANNOT BE READ IS ONE GAP, NOT A STOPPED PLAN
            # (owner order 2026-10-09, staging 05d9d0e9). The literature
            # source refused this use (its grant decision) or stayed down after
            # its own bounded retries: that is recorded as this question's
            # explicit gap - never an empty literature answer - and the
            # question's OTHER source, the medicines' regulatory labels, is
            # still read. A database outage, a lost claim or any other
            # authority failure is not a source gap and is raised.
            failure = classify_source_failure(exc)
            if failure is None:
                raise
            self._record_query_audit(query, **source_gap_row(query, failure, stage="literature_search"))
            return [
                replace(article, domain=query.domain,
                        query_ids=tuple(dict.fromkeys((*article.query_ids, *((query.query_id,) if query.query_id else ())))))
                for article in await self._label_articles(query)
            ]
        memo[key] = articles
        # Recheck after every source/cache tier. A cached article can have been
        # retracted since ingestion; caching a prior absence is not clearance.
        articles, rejected = await self._retraction_checked(query, articles)
        funnel = deepcopy(funnels.get(key) or {})
        dropped = dict(funnel.get("dropped") or {})
        retracted_here = sum(1 for pmid in rejected if pmid)
        if retracted_here:
            dropped["retraction_check"] = dropped.get("retraction_check", 0) + retracted_here
        retrieved = int(funnel.get("retrieved") or 0)
        if articles:
            empty_reason = ""
        elif funnel.get("source") == "unsearchable":
            empty_reason = "not_searchable"
        elif retrieved or any(f.get("ncbi_returned") for f in funnel.get("forms") or ()):
            empty_reason = "retrieved_then_dropped"
        else:
            empty_reason = "nothing_returned"
        self._record_query_audit(
            query,
            kind="retrieval_summary",
            outcome="returned" if articles else "empty",
            memo_hit=memo_hit,
            duration_ms=round((time.monotonic() - started) * 1000, 3),
            pmids=[a.pmid for a in articles],
            estimated_cost_usd=None,
            # Per-question account (requested by W2 for the coverage finding).
            evidence_source=funnel.get("source", "none"),
            forms_searched=funnel.get("forms", []),
            retrieved_count=retrieved,
            kept_count=len(articles),
            dropped_count=sum(dropped.values()),
            dropped_by_reason=dropped,
            empty_reason=empty_reason,
            # SPEC-SOURCES: the filter this question was searched under.
            publication_scope=getattr(query, "publication_scope", "systematic_recent"),
        )
        # THE MEDICINE'S OWN LABEL FIRST, for the label domains (SPEC-SOURCES):
        # the regulatory text an interaction / precaution / adverse-reaction
        # question rests on, cited by set id and version, ahead of the
        # literature in this question's ranked answer.
        articles = await self._label_articles(query) + list(articles)
        # Stamped per call, not stored stamped: two domains may legitimately ask
        # the same question and each needs its own domain on the articles.
        return [
            replace(
                article,
                domain=query.domain,
                query_ids=tuple(
                    dict.fromkeys(
                        (*article.query_ids, *((query.query_id,) if query.query_id else ()))
                    )
                ),
            )
            for article in articles
        ]

    async def _label_articles(self, query: EvidenceQuery) -> list[EvidenceArticle]:
        from app.features.plan_generation.application.safety_domains import (
            LABEL_DOMAINS,
            LABEL_SECTIONS_BY_DOMAIN,
        )

        source = getattr(self, "_label_source", None)
        domain = getattr(query, "safety_domain", "")
        if source is None or domain not in LABEL_DOMAINS or not query.drugs:
            return []
        memo = getattr(self, "_label_memo", None)
        if memo is None:
            memo = self._label_memo = {}
        locks = getattr(self, "_label_locks", None)
        if locks is None:
            locks = self._label_locks = {}
        # ONE LABEL PER MEDICINE PER JOB. A medicine's label does not depend on
        # which question names it. The memo was keyed by the question's ordered
        # medicine list, an identity shaped by the old per-question cap of 4, so
        # every question re-fetched every shared medicine: staging 2026-10-10,
        # four jobs, 35 openFDA requests for 21 distinct medicines (apixaban x3).
        names = list(dict.fromkeys(" ".join(str(d).split()).casefold() for d in query.drugs if str(d).strip()))
        async def one(name: str) -> tuple[DrugLabelLookup, bool]:
            # Under a medicine-local lock: two questions naming the same
            # medicine share one request.
            async with locks.setdefault(name, asyncio.Lock()):
                memo_hit = name in memo
                if not memo_hit:
                    memo[name] = await self._lookup_one_label(source, query, name)
                return memo[name], memo_hit

        def record(lookup: DrugLabelLookup, memo_hit: bool) -> None:
            for receipt in lookup.audit:
                row = {**receipt, "memo_hit": memo_hit}
                if memo_hit:
                    row["physical_request"] = False
                self._record_query_audit(query, **row)

        # A question's medicines are read CONCURRENTLY; the shared openFDA rate
        # limiter paces the requests. One by one, 13 medicines at the measured
        # 0.9-1.8 s each held a question for ~15 s inside a 60 s evidence window
        # that a staging job (bdd24020) had already spent 54 s of.
        #
        # A failure or cancellation first records every lookup that already
        # completed (each was a physical request, and its label is now in the
        # memo, so a later question reads it as a memo hit: unrecorded here, the
        # request would vanish from the call accounting), then cancels and
        # settles the rest before it propagates: no detached task can survive
        # the job deadline. `asyncio.wait`, not `gather`: gather cancels the
        # siblings itself on cancellation, before the completed ones are read.
        tasks = [asyncio.create_task(one(name)) for name in names]

        async def stop(error: BaseException | None) -> None:
            for task in tasks:
                if task.done() and not task.cancelled() and task.exception() is None:
                    record(*task.result())
            for task in tasks:
                if not task.done():
                    task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            if error is not None:
                raise error

        try:
            done, pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_EXCEPTION)
        except BaseException as exc:
            await stop(exc)
            raise
        failed = next((t.exception() for t in tasks if t in done and not t.cancelled()
                       and t.exception() is not None), None)
        if failed is not None or pending:
            await stop(failed or asyncio.CancelledError())
        articles: list[EvidenceArticle] = []
        receipts: list[tuple[str, dict[str, Any]]] = []
        for name, task in zip(names, tasks):
            lookup, memo_hit = task.result()
            record(lookup, memo_hit)
            receipts.extend((name, receipt) for receipt in lookup.audit)
            articles.extend(lookup.articles)
        wanted = LABEL_SECTIONS_BY_DOMAIN.get(domain, ())
        selected = [a for a in articles if str(a.pmid).rsplit(":", 1)[-1] in wanted]
        selected_ids = {a.pmid for a in selected}
        for name, receipt in receipts:
            evidence_ids = [i for i in receipt.get("evidence_ids", []) if i in selected_ids]
            self._record_query_audit(
                query, kind="drug_label_question_coverage", source=receipt.get("source"),
                generic_name=receipt.get("generic_name") or name, physical_request=False,
                lookup_id=receipt.get("lookup_id"),
                lookup_outcome=receipt.get("outcome"), requested_sections=list(wanted),
                retrieved_evidence_ids=list(receipt.get("evidence_ids", [])),
                evidence_ids=evidence_ids,
                outcome="available_for_question" if evidence_ids else (
                    "no_relevant_sections" if receipt.get("outcome") == "returned"
                    else str(receipt.get("outcome") or "unknown")
                ),
            )
        return selected

    async def _lookup_one_label(self, source: Any, query: EvidenceQuery, name: str) -> DrugLabelLookup:
        """One medicine's label, read once; a refusal or failure is its receipt."""
        refused = getattr(self, "_label_refusal", None)
        try:
            if refused is not None:
                # The source's grant decision already refused this job's use:
                # decided once, never asked again (a refusal is a decision, not an outage).
                raise refused
            return await source.lookup([name])
        except DrugLabelLookupCancelled as exc:
            for receipt in exc.audit:
                self._record_query_audit(query, **receipt)
            raise
        except PermissionAuthorityError as exc:
            from app.features.plan_generation.application.evidence_gaps import (
                PERMISSION_REQUIRED,
                classify_source_failure,
            )

            # A REFUSED LABEL SOURCE IS A RECORDED GAP (owner order
            # 2026-10-09). Staging 05d9d0e9: re-raised here, the refusal
            # stopped the whole job. Only the source's own grant decision
            # (SourceUseRefused) is a gap; any other authority failure (lost
            # claim, missing context) is the job's and is raised.
            failure = classify_source_failure(exc)
            if failure is None:
                raise
            self._label_refusal = exc
            return DrugLabelLookup(audit=({
                "kind": "drug_label_lookup", "source": "openfda_drug_label",
                "generic_name": name, "outcome": PERMISSION_REQUIRED,
                "source_dataset": failure["source_dataset"], "permission": failure["permission"],
                "physical_request": False,
            },))
        except Exception as exc:  # noqa: BLE001 - PubMed remains available
            from app.core.db_retry import is_db_outage

            if is_db_outage(exc):
                raise  # the database, not the source: the job's hold
            return DrugLabelLookup(audit=({
                "kind": "drug_label_lookup", "source": "openfda_drug_label",
                "generic_name": name, "outcome": "failed", "error_class": type(exc).__name__,
                "physical_request": False,
            },))

    async def _retraction_checked(
        self, query: EvidenceQuery, articles: list[EvidenceArticle]
    ) -> tuple[list[EvidenceArticle], set[str]]:
        """Exclude retracted sources; stamp each kept one with the check that ran (EV-1).

        Two real sources: NLM's publication types (a retraction is published
        there as "Retracted Publication") and the local retraction log. The
        types of an answer fetched in this job are current; an answer served
        from a cache is re-read from NCBI in one request when the refresh is
        wired (always, in production). What could not be checked is never
        certified:

        * pubmed_current        NCBI's types were read during this job; no retraction.
        * check_unavailable     a check that should have run failed (refresh or
                                local log), or NCBI did not return this PMID.
        * pubmed_at_cache_time  cached types and no refresh wired.
        * not_listed_locally / unknown  provenance unknown to this adapter; only
                                the local log (or nothing) was consulted.
        """
        if not articles:
            self._record_query_audit(query, kind="retraction_check", status="unknown",
                                     statuses=[], pmids_excluded=[], checked_local_log=False,
                                     checked_current_pubmed_types=False)
            return articles, set()
        rejected = {a.pmid for a in articles if is_retraction(a.publication_types)}
        lookup = getattr(self, "_retraction_lookup", None)
        excluded = None
        log_failed = False
        if lookup is not None:
            try:
                excluded = await lookup([a.pmid for a in articles])
            except Exception as exc:
                log_failed = True
                logger.warning("evidence_retraction_lookup_unavailable kind=%s", type(exc).__name__)
        rejected |= set(excluded or ())

        refresh = getattr(self, "_publication_type_refresh", None)
        known = getattr(self, "_current_publication_types", None)
        if known is None:
            known = self._current_publication_types = {}
        stale = list(dict.fromkeys(
            a.pmid for a in articles if a.retraction_status != "pubmed_current" and a.pmid not in rejected
        ))
        refresh_failed = False
        if refresh is not None:
            missing = [pmid for pmid in stale if pmid not in known]
            if missing:
                from app.services.rehab.pubmed_service import capture_ncbi_requests

                started = time.monotonic()
                row: dict[str, Any] = {
                    "kind": "pubmed_retraction_refresh", "physical_request": True,
                    "query": asdict(query), "query_id": query.query_id, "pmids": missing,
                    "outcome": "started",
                }
                if not hasattr(self, "_query_audit"):
                    self._query_audit = []
                self._query_audit.append(row)
                record_call_audit(row)
                try:
                    with capture_ncbi_requests() as requests:
                        row["http_requests"] = requests
                        current = await refresh(missing)
                    row["outcome"] = "completed"
                    for pmid in missing:
                        if pmid in current:
                            known[pmid] = tuple(current[pmid])
                    row["pmids_retracted"] = sorted(
                        pmid for pmid in missing if pmid in known and is_retraction(known[pmid])
                    )
                    row["pmids_not_returned"] = sorted(pmid for pmid in missing if pmid not in known)
                except PermissionAuthorityError as exc:
                    from app.features.plan_generation.application.evidence_gaps import (
                        PERMISSION_REQUIRED,
                        classify_source_failure,
                    )

                    # The current-publication-type check refused by its grant
                    # decision: nothing is certified (refresh_failed discloses
                    # every unchecked source) and the refusal is a recorded gap.
                    failure = classify_source_failure(exc)
                    if failure is None:
                        row.update(outcome="blocked_permission")
                        raise
                    refresh_failed = True
                    row.update(outcome=PERMISSION_REQUIRED, source_dataset=failure["source_dataset"],
                               permission=failure["permission"])
                except Exception as exc:  # noqa: BLE001 - recorded; nothing is certified
                    refresh_failed = True
                    row.update(outcome="failed", error_class=type(exc).__name__)
                    logger.warning("evidence_retraction_refresh_unavailable kind=%s", type(exc).__name__)
                finally:
                    row["duration_ms"] = round((time.monotonic() - started) * 1000, 3)
            rejected |= {pmid for pmid in stale if pmid in known and is_retraction(known[pmid])}

        def status_of(article: EvidenceArticle) -> str:
            if log_failed:
                return "check_unavailable"
            if article.retraction_status == "pubmed_current":
                return "pubmed_current"
            if refresh is not None:
                if refresh_failed or article.pmid not in known:
                    return "check_unavailable"
                return "pubmed_current"
            if article.retraction_status == "pubmed_cached":
                return "pubmed_at_cache_time"
            return "not_listed_locally" if excluded is not None else "unknown"

        kept = [replace(a, retraction_status=status_of(a)) for a in articles if a.pmid not in rejected]
        statuses = sorted({a.retraction_status for a in kept})
        self._record_query_audit(
            query, kind="retraction_check",
            status=statuses[0] if len(statuses) == 1 else ("mixed" if statuses else "unknown"),
            statuses=statuses, pmids_excluded=sorted(rejected),
            checked_local_log=excluded is not None,
            checked_current_pubmed_types=any(a.retraction_status == "pubmed_current" for a in kept),
        )
        return kept, rejected

    async def _retrieve_for(self, query: EvidenceQuery) -> list[EvidenceArticle]:
        condition = (query.condition or "").strip()
        if not condition:
            return []
        # A condition PubMed cannot read must yield NOTHING, never the generic
        # bare-intervention pack. See `has_searchable_terms` for the live
        # measurement. Returned as an honest EMPTY rather than
        # EvidenceUnavailable: "nothing exists for a term we cannot search" is a
        # real grounded answer, and the use case already marks it with
        # `evidence_retrieval_empty`. Raising here would turn a silent wrong
        # answer into a hard outage on every non-Latin diagnosis.
        # A question is unsearchable when none of its outbound forms is
        # readable (population and phase are never sent, so they cannot make
        # it unsearchable). Recorded on the retrieval audit, not only in the
        # log, so the empty answer is attributable in the job record.
        unsearchable = not _pubmed_query_forms(query)
        if unsearchable:
            _funnel()["source"] = "unsearchable"
            self._record_query_audit(
                query, kind="query_unsearchable", physical_request=False,
                reason="no_latin_script_search_form",
            )
            logger.warning(
                "evidence_condition_unsearchable domain=%s condition_len=%d "
                "— PubMed would ignore these terms; returning empty instead",
                query.domain,
                len(condition),
            )
            return []

        intervention = _intervention_for(query)
        cache_condition, cache_intervention = _source0_identity(query)

        # HOW EVERY LINE BELOW NAMES THIS RETRIEVAL, and why none of them prints
        # the condition.
        #
        # `condition` is one patient's clinical concept — diagnosis, comorbidity
        # and the specific drug welded into one string; the live table holds
        # "<diagnosis> ... orthostatic hypotension atrial fibrillation
        # metoprolol" shapes. `deidentify()` upstream strips direct identifiers
        # and leaves the narrative, so this is still a case fingerprint, and
        # application logs ship to aggregators that the encrypted patient tables
        # never reach. Measured 2026-09-04 out of the running container: one
        # 20-minute window held 10 `evidence_cache_hit condition=<concept>`
        # lines, ungated, next to 11 already-redacted miss lines — the hit is the
        # HOT path, so it fired more often than the miss the redaction was
        # written for.
        #
        # `lookup_key` is what an operator actually needs: it selects the row in
        # `evidence_cache` and is byte-identical to the key the writer files it
        # under, so every line here is still fully attributable. It is spelled
        # `lookup_key=` after the column and NOT `key=`, because
        # `app/core/secure_logging.py` redacts `key=<value>` as a secret — the
        # first form of the miss line reached the container log as `key=***` and
        # named nothing at all. `condition_len` is carried alongside because a
        # zero-length or absurd condition is the one property of the text worth
        # seeing without the text.
        #
        # The plaintext exists in exactly one place, `evidence_cache_demand`
        # below, behind the fixture gate, because the seeder genuinely cannot
        # re-ask PubMed a digest. Every line here shares that line's key, so a
        # local operator correlates the two by `lookup_key=`.
        lookup_key = _make_lookup_key(cache_condition, cache_intervention)
        condition_len = len(condition)

        # ---- Source 0: local evidence cache (offline-first, ~0ms) -------------
        # The weekly ingest job pre-caches real, decay-filtered PubMed articles for
        # common conditions. A cache HIT returns immediately WITHOUT touching NCBI
        # — this is the documented hot path. A miss, and an unreadable cache, go
        # to the live source: the read failure is recorded as a technical
        # failure, never as "no evidence", and never stops the job (C5-3).
        if self._cache_lookup is not None:
            cached = None
            try:
                cached = await asyncio.wait_for(
                    self._cache_lookup(cache_condition, cache_intervention),
                    _CACHE_READ_TIMEOUT_S,
                )
            except PermissionAuthorityError:
                self._record_query_audit(query, kind="cache_lookup", source="evidence_cache",
                                         lookup_key=lookup_key, outcome="blocked_permission",
                                         physical_request=False)
                raise
            except Exception as e:  # noqa: BLE001 — recorded; the source is asked
                self._record_query_audit(
                    query,
                    kind="cache_lookup",
                    source="evidence_cache",
                    lookup_key=lookup_key,
                    outcome="technical_failure",
                    error_class=type(e).__name__,
                    physical_request=False,
                )
                logger.warning(
                    "evidence_cache_lookup_failed domain=%s condition_len=%d "
                    "lookup_key=%s reason=%s",
                    query.domain,
                    condition_len,
                    lookup_key,
                    type(e).__name__,
                )
            if cached:
                logger.info(
                    "evidence_cache_hit domain=%s condition_len=%d lookup_key=%s count=%d",
                    query.domain,
                    condition_len,
                    lookup_key,
                    len(cached),
                )
                self._record_query_audit(
                    query,
                    kind="cache_lookup",
                    source="evidence_cache",
                    lookup_key=lookup_key,
                    outcome="hit",
                    pmids=[a.pmid for a in cached],
                )
                _funnel().update(source="evidence_cache", retrieved=len(cached))
                # Publication types as stored, not as NCBI states them now.
                return [replace(a, retraction_status="pubmed_cached") for a in cached]
            if cached is not None:
                # A miss is part of the per-retrieval record too, not only of
                # the log (C5-5): every miss below becomes a live search.
                self._record_query_audit(
                    query,
                    kind="cache_lookup",
                    source="evidence_cache",
                    lookup_key=lookup_key,
                    outcome="miss",
                    physical_request=False,
                )
            # WHAT THE CACHE WAS ASKED FOR AND COULD NOT ANSWER.
            #
            # A hit logs itself; a miss logged nothing, so the only way to learn
            # which (condition, domain) pairs a generation needs was to watch it
            # die on one and re-run. Every miss below goes to NCBI, and a run that
            # misses on most of its pairs earns the 429 that kills it.
            #
            # Named by key and not by text, for the reason stated once where
            # `lookup_key` is bound.
            logger.info(
                "evidence_cache_miss domain=%s condition_len=%d lookup_key=%s",
                query.domain,
                condition_len,
                lookup_key,
            )
            # THE SEEDER NEEDS THE QUESTION, not the key: seeding is asking
            # PubMed the same thing again, and a digest cannot be re-asked. So
            # the plaintext pair is emitted only where fixtures answer the
            # generations — `validate_fixture_mode` refuses to construct a
            # configuration with LLM_FIXTURE_MODE outside development/test, so
            # this line cannot exist in a production log. It carries the
            # INTERVENTION because that is the other half of the key:
            # `_intervention_for` welds the patient's drugs onto the
            # drug-interaction clause, so a harvester that rebuilt the bare
            # clause seeded a row the retriever never asks for and the same miss
            # came back every run. `--from-logs` reads this line.
            if _fixture_answered_stack():
                logger.info(
                    "evidence_cache_demand condition=%s domain=%s intervention=%s",
                    cache_condition,
                    query.domain,
                    cache_intervention,
                )

        # ---- Source 1: PubMed, the only external source ------------------------
        # An empty answer is a real answer (no matching evidence). A failure is
        # not: it raises, so a total NCBI outage can never return the same empty
        # list as "no literature exists on this question". That conflation once
        # proceeded on `evidence_retrieval_empty` and told the doctor "Required
        # safety evidence is unavailable" -- a clinical-sounding verdict for a
        # network fault. An unreadable cache (Source 0) is a recorded miss, not
        # a source that can prove absence, so it never turns an outage into a gap.
        pubmed_failed = False
        try:
            articles = await self._search_pubmed(query, intervention)
            if articles:
                await self._write_through(cache_condition, cache_intervention, lookup_key, articles)
                return articles
        except PermissionAuthorityError:
            raise
        except Exception as e:  # noqa: BLE001 — any PubMed failure is an outage
            from app.core.db_retry import is_db_outage

            if is_db_outage(e):
                # The source-use check's database, not PubMed: the job's hold,
                # never a source gap (EvidenceUnavailable would hide it).
                raise
            pubmed_failed = True
            logger.warning(
                "evidence_pubmed_failed domain=%s condition_len=%d lookup_key=%s reason=%s",
                query.domain,
                condition_len,
                lookup_key,
                type(e).__name__,
            )
        if pubmed_failed:
            # Raised outside the handler so the provider's exception (which can
            # carry a full URL) is not chained onto it. Same reason as the raise
            # in `_search_pubmed`: this message is persisted in the job row, so
            # it names the row rather than the patient. `condition_len` and
            # `lookup_key` are already in scope and are what an operator needs
            # to find the cache entry.
            raise EvidenceUnavailable(
                f"all evidence sources failed for domain={query.domain} "
                f"condition_len={condition_len} lookup_key={lookup_key}"
            )
        return []

    async def _await_shared_work(self, memo: dict, key: tuple, pending: Any) -> Any:
        if not inspect.isawaitable(pending):
            return pending
        # This generation's own readers (introspection), and every
        # generation's readers of the same task (the cancellation decision).
        own = getattr(self, "_shared_readers", None)
        if own is None:
            own = self._shared_readers = {}
        own[pending] = own.get(pending, 0) + 1
        readers = _TASK_READERS
        readers[pending] = readers.get(pending, 0) + 1
        try:
            return await asyncio.shield(pending)
        except asyncio.CancelledError:
            raise
        except BaseException:
            if memo.get(key) is pending:
                memo.pop(key, None)
            raise
        finally:
            own[pending] -= 1
            if not own[pending]:
                own.pop(pending)
            readers[pending] -= 1
            if not readers[pending]:
                readers.pop(pending)
                if not pending.done():
                    pending.cancel()
                    if memo.get(key) is pending:
                        memo.pop(key, None)
                elif pending.cancelled() and memo.get(key) is pending:
                    memo.pop(key, None)

    async def _shared_pubmed_search(
        self,
        service: Any,
        condition: str,
        intervention: str,
        *,
        audit_query: EvidenceQuery | None = None,
        **kwargs: Any,
    ) -> tuple[Any, Any, bool]:
        """Share exact outbound work while retaining per-question screening.

        Dispatch accounting belongs to the outbound task, independently of any
        reader's cancellation. Audit copies isolate question-specific widening.
        """
        # Egress guard in the asking job's own context (audit R7): the outbound
        # task below may be shared process-wide, so the patient identity of
        # THIS job is checked before any memo lookup or dispatch.
        from app.core.outbound_query_guard import OutboundQueryRefused, refusal_reason
        from app.services.rehab.pubmed_service import SearchAuditRecord

        for part in (condition, intervention):
            reason = refusal_reason(part)
            if reason is not None:
                logger.warning("outbound_query_refused source=pubmed reason=%s", reason)
                return [], SearchAuditRecord(
                    condition="", intervention="", full_query_string="",
                    source="egress_refused", egress_refusal_reason=reason,
                ), False
        memo = getattr(self, "_effective_pubmed_searches", None)
        if memo is None:
            memo = self._effective_pubmed_searches = {}
        key = (condition, intervention, tuple(sorted(kwargs.items())))
        shared = key in memo
        exact_identity = None
        if not shared and getattr(service, "db", None) is None:
            from app.services.exact_pubmed_cache import request_identity

            exact_identity = request_identity(condition, intervention, kwargs)
        process_key = (
            (id(asyncio.get_running_loop()), exact_identity[0]) if exact_identity is not None else None
        )
        peer = _INFLIGHT_SEARCHES.get(process_key) if process_key is not None else None
        if not shared and peer is not None and not peer.done():
            # Another generation in this process is asking NCBI exactly this.
            memo[key] = peer
            row = {
                "kind": "pubmed_dispatch_shared",
                "physical_request": False,
                "shared_with": "in_process_generation",
                "query": asdict(audit_query) if audit_query is not None else {},
                "candidate_condition": condition,
                "candidate_intervention": intervention,
                "parameters": dict(kwargs),
                "lookup_key": exact_identity[0],
            }
            if not hasattr(self, "_query_audit"):
                self._query_audit = []
            self._query_audit.append(row)
            record_call_audit(row)
            shared = True
        if not shared:
            lookup = getattr(self, "_exact_cache_lookup", None)
            store = getattr(self, "_exact_cache_store", None)
            if not (lookup or store):
                exact_identity_for_cache = None
            else:
                exact_identity_for_cache = exact_identity

            async def dispatch():
                exact_identity = exact_identity_for_cache
                if lookup is not None and exact_identity is not None:
                    cache_started = time.monotonic()
                    cached = None
                    cache_outcome = "miss"
                    cache_error = None
                    try:
                        cached = await asyncio.wait_for(
                            lookup(exact_identity), _CACHE_READ_TIMEOUT_S
                        )
                        cache_outcome = "hit" if cached is not None else "miss"
                    except PermissionAuthorityError:
                        raise
                    except Exception as exc:
                        cache_outcome = "error"
                        cache_error = exc
                    cache_row = {
                        "kind": "pubmed_exact_cache",
                        "physical_request": False,
                        "query": asdict(audit_query) if audit_query is not None else {},
                        "lookup_key": exact_identity[0],
                        "outcome": cache_outcome,
                        "duration_ms": round((time.monotonic() - cache_started) * 1000, 3),
                    }
                    if cache_error is not None:
                        cache_row["error_class"] = type(cache_error).__name__
                    if not hasattr(self, "_query_audit"):
                        self._query_audit = []
                    self._query_audit.append(cache_row)
                    record_call_audit(cache_row)
                    # An unreadable cache is a recorded miss (C5-3): the free,
                    # reachable source answers instead of the job stopping.
                    if cached is not None:
                        return cached
                started = time.monotonic()
                before_source = getattr(self, "_before_source", None)
                if before_source is not None:
                    await before_source()
                row = {
                    "kind": "pubmed_dispatch",
                    "physical_request": True,
                    "query": asdict(audit_query) if audit_query is not None else {},
                    "candidate_condition": condition,
                    "candidate_intervention": intervention,
                    "parameters": dict(kwargs),
                    "outcome": "started",
                }
                if not hasattr(self, "_query_audit"):
                    self._query_audit = []
                self._query_audit.append(row)
                record_call_audit(row)
                try:
                    from app.services.rehab.pubmed_service import capture_ncbi_requests

                    source_network = getattr(self, "_source_network", None)
                    with capture_ncbi_requests() as requests, (source_network() if source_network else nullcontext()):
                        row["http_requests"] = requests
                        result = await service.search(condition, intervention, **kwargs)
                    after_source = getattr(self, "_after_source", None)
                    if after_source is not None:
                        admitted = await after_source(result[0])
                        if admitted is not None and len(admitted) != len(result[0]):
                            # Excluded records never reach grounding or the
                            # exact cache (owner order 2026-10-10).
                            row["records_excluded"] = len(result[0]) - len(admitted)
                            result = (list(admitted), *tuple(result)[1:])
                    row["outcome"] = "completed"
                    # Record provider time before the optional persistence work.
                    row["duration_ms"] = round((time.monotonic() - started) * 1000, 3)
                    if store is not None and exact_identity is not None:
                        try:
                            await asyncio.wait_for(
                                store(exact_identity, *result), _WRITE_THROUGH_TIMEOUT_S
                            )
                        except Exception:
                            logger.warning(
                                "exact_pubmed_cache_write_failed key=%s", exact_identity[0]
                            )
                    return result
                except asyncio.CancelledError:
                    if row["outcome"] != "completed":
                        row["outcome"] = "cancelled"
                    raise
                except BaseException as exc:
                    row.update(outcome="failed", error_class=type(exc).__name__)
                    raise
                finally:
                    row.setdefault("duration_ms", round((time.monotonic() - started) * 1000, 3))

            task = memo[key] = asyncio.create_task(dispatch())
            if process_key is not None:
                _INFLIGHT_SEARCHES[process_key] = task

                def _release(done: "asyncio.Task[Any]", slot=process_key) -> None:
                    if _INFLIGHT_SEARCHES.get(slot) is done:
                        _INFLIGHT_SEARCHES.pop(slot, None)

                task.add_done_callback(_release)
        pending = memo[key]
        articles, audit = await self._await_shared_work(memo, key, pending)
        if getattr(audit, "source", None) in PUBMED_FAILURE_SOURCES:
            if memo.get(key) is pending:
                memo.pop(key, None)
        return list(articles), deepcopy(audit), shared

    async def _search_pubmed(
        self, query: EvidenceQuery, intervention: str
    ) -> list[EvidenceArticle]:
        # Imported lazily so this module has no import-time dependency on the
        # NCBI stack (keeps unit tests light, matches existing live callers).
        from app.services.rehab.pubmed_service import PubMedService

        svc = PubMedService()

        articles: list[EvidenceArticle] = []
        usable: list[EvidenceArticle] = []
        retrieved_total = 0
        _audit = None
        dropped = _funnel().setdefault("dropped", {})

        def drop(reason: str) -> None:
            dropped[reason] = dropped.get(reason, 0) + 1

        attempts = _pubmed_query_forms(query)
        for idx, (cand, attempt_intervention, relaxation) in enumerate(attempts):
            articles, _audit, shared_search = await self._shared_pubmed_search(
                svc,
                cand,
                attempt_intervention,
                audit_query=query,
                max_results=query.max_results,
                # Rehabilitation scoping is correct ONLY for exercise evidence.
                # Intersecting a medication-safety or guideline query with
                # "(rehabilitation OR physical therapy)" structurally empties it
                # (EV5 'enoxaparin celecoxib bleeding': 0 results with the
                # clause at every relaxation step, live 2026-08-30).
                # The intervention-dropped rung is searched unscoped like every
                # other form (the reader carries no scope list); PubMed's
                # relevance ranking and the verifier's per-claim judgement
                # select, and the form that answered is on the search row.
                restrict_to_rehab=False,
                allow_widening=False,
                # Passed only when lifted, so every default request keeps its
                # exact-cache identity (a lifted one has its own).
                **({"publication_scope": query.publication_scope} if _lifted(query) else {}),
            )
            # WHICH FORM ANSWERED is the retriever's fact and sits on its own
            # row. It used to be written into PubMed's audit as
            # `widening_applied=True`, which is PubMed's date-window widening —
            # so 69 of 69 staging searches reported a widening that never
            # happened, and the exact-cache replay rebuilt a widened query
            # string from it (DPB-4).
            self._record_query_audit(
                query,
                kind="pubmed_search",
                memo_hit=shared_search,
                physical_request=False,  # counted once by the pubmed_dispatch ledger
                candidate_condition=cand,
                candidate_intervention=attempt_intervention,
                query_form=relaxation,
                audit=asdict(_audit)
                if is_dataclass(_audit)
                else {
                    name: getattr(_audit, name, None)
                    for name in (
                        "source",
                        "full_query_string",
                        "search_duration_ms",
                        "widening_applied",
                        "pmids_returned",
                        "pmids_final",
                    )
                },
            )
            _funnel().setdefault("forms", []).append({
                "query_form": relaxation,
                "source": getattr(_audit, "source", None),
                "ncbi_returned": len(getattr(_audit, "pmids_returned", None) or ()),
                "service_kept": len(articles or ()),
                # The PubMed service's own drops for this form, by reason.
                "service_dropped": {
                    reason: len(getattr(_audit, name, None) or ())
                    for reason, name in (
                        ("retracted", "pmids_retracted_filtered"),
                        ("decay_excluded", "pmids_decayed"),
                        ("lower_evidence_suppressed", "pmids_suppressed"),
                    )
                    if getattr(_audit, name, None)
                },
            })
            # A FORM ANSWERS ONLY WITH USABLE EVIDENCE (W3-1). Articles without a
            # passage, or suppressed/retracted/decayed, cannot ground a claim; a
            # form that returned only those used to end the search empty while a
            # later form could have answered.
            retrieved_total += len(articles or ())
            usable = self._usable_pubmed_articles(articles or [], drop)
            if usable:
                if idx > 0:
                    # Record that specificity had to be traded for coverage, so a
                    # thin or over-broad pack is attributable later.
                    logger.info(
                        "evidence_condition_relaxed domain=%s step=%d/%d terms=%d relaxation=%s",
                        query.domain,
                        idx + 1,
                        len(attempts),
                        len(cand.split()),
                        relaxation or "condition_form",
                    )
                break
            # A genuine transport failure must not be masked by trying the next
            # candidate — surface it immediately so the caller can fail closed.
            if getattr(_audit, "source", None) in PUBMED_FAILURE_SOURCES:
                break
        # PubMedService.search NEVER raises — a network outage / timeout / parse
        # error returns ([], audit) with audit.source marking the failure. If we
        # ignore that marker an OUTAGE is indistinguishable from a genuine
        # "reached NCBI, found nothing" (pubmed_live_empty), so the retriever's
        # fail-closed decision (no_working_source -> EvidenceUnavailable) never
        # fires and the plan proceeds ungrounded. Re-raise on a failure source so
        # the caller records pubmed_failed and can fail closed.
        if getattr(_audit, "source", None) in PUBMED_FAILURE_SOURCES:
            # NAMED BY KEY, NOT BY CONCEPT. The caller renders this message
            # into `evidence_pubmed_failed reason=%s`, and the worker persists
            # it in `plan_generation_jobs.error_detail` — so a condition in this
            # string is the patient's clinical concept in a production log AND
            # in a database column, which is how nine rows on this stack came to
            # read "for condition='poststroke dysphagia aspiration'". The
            # redaction of the log line did not reach it, because the leak
            # travels inside the exception rather than beside it.
            raise EvidenceUnavailable(
                f"PubMed source unavailable (audit.source={getattr(_audit, 'source', None)!r}) "
                f"for domain={query.domain} lookup_key={_make_lookup_key(*_source0_identity(query))}"
            )
        funnel = _funnel()
        funnel["source"] = "pubmed"
        funnel["retrieved"] = retrieved_total
        # Types read from NCBI during this search are current; an exact-cache
        # answer carries the types it was stored with (EV-1).
        current = getattr(_audit, "source", None) == "pubmed_live"
        return [
            replace(a, retraction_status="pubmed_current" if current else "pubmed_cached")
            for a in usable
        ]

    @staticmethod
    def _usable_pubmed_articles(articles, drop) -> list[EvidenceArticle]:
        """The articles that can ground a claim: not suppressed, retracted or decayed, with PMID, URL and passage."""
        out: list[EvidenceArticle] = []
        for a in articles:
            pmid = (getattr(a, "pmid", "") or "").strip()
            url = (getattr(a, "url", "") or "").strip()
            passage = str(getattr(a, "abstract", "") or "").strip()
            rejection = _grounding_rejection(
                suppressed=getattr(a, "suppressed", False),
                publication_types=getattr(a, "publication_types", ()),
                decay_status=getattr(a, "decay_status", "current"),
                pmid=pmid, url=url, passage=passage,
            )
            if rejection:
                drop(rejection)
                continue
            out.append(
                EvidenceArticle(
                    pmid=pmid,
                    title=getattr(a, "title", "") or "",
                    journal=getattr(a, "journal", "") or "",
                    year=str(getattr(a, "year", "") or ""),
                    url=url,
                    is_systematic_review=bool(getattr(a, "is_systematic_review", False)),
                    is_rct=bool(getattr(a, "is_rct", False)),
                    is_meta_analysis=bool(getattr(a, "is_meta_analysis", False)),
                    is_guideline=bool(getattr(a, "is_guideline", False)),
                    source="pubmed",
                    passage=passage,
                    publication_types=tuple(getattr(a, "publication_types", ()) or ()),
                )
            )
        return out


def _grounding_rejection(
    *, suppressed: Any, publication_types: Any, decay_status: Any, pmid: str, url: str, passage: str
) -> str:
    """Why a source cannot ground a claim, or "" when it can.

    THE ONE GROUNDING FILTER, for the live answer and for every cache row. The
    cache reader used to carry its own copy that omitted `suppressed`, so a
    row a writer had marked as lower evidence was served as grounding while
    the live path dropped the same article (A06-4).
    """
    if suppressed:
        return "lower_evidence_suppressed"
    if is_retraction(publication_types):
        return "retracted"
    if str(decay_status or "current") == "excluded":
        return "decay_excluded"
    if not pmid or not url or not passage:
        # A PMID/title proves provenance, not the clinical claim. Without the
        # actual abstract passage the verifier has nothing to compare detailed
        # dosage/progression/safety content against.
        return "no_abstract_passage" if pmid and url else "no_pmid_or_url"
    return ""


def _cache_results_to_articles(results: list[dict[str, Any]]) -> list[EvidenceArticle]:
    """Map cached evidence rows (``evidence_cache.results_json`` — each a PubMed
    ``article.to_dict()``) to EvidenceArticle through the SAME grounding filter
    as the live PubMed path, so a cache hit is exactly as trustworthy as a fresh
    fetch."""
    out: list[EvidenceArticle] = []
    for r in results or []:
        if not isinstance(r, dict):
            continue
        pmid = str(r.get("pmid", "") or "").strip()
        url = str(r.get("url", "") or "").strip()
        passage = str(r.get("abstract", "") or r.get("summary", "") or "").strip()
        if _grounding_rejection(
            suppressed=r.get("suppressed", False),
            publication_types=r.get("publication_types"),
            decay_status=r.get("decay_status", "current"),
            pmid=pmid, url=url, passage=passage,
        ):
            continue
        out.append(
            EvidenceArticle(
                pmid=pmid,
                title=str(r.get("title", "") or ""),
                journal=str(r.get("journal", "") or ""),
                year=str(r.get("year", "") or ""),
                url=url,
                is_systematic_review=bool(r.get("is_systematic_review", False)),
                is_rct=bool(r.get("is_rct", False)),
                is_meta_analysis=bool(r.get("is_meta_analysis", False)),
                is_guideline=bool(r.get("is_guideline", False)),
                source="evidence_cache",
                passage=passage,
                publication_types=tuple(r.get("publication_types") or ()),
            )
        )
    return out


def _articles_to_cache_results(articles: list[EvidenceArticle]) -> list[dict[str, Any]]:
    """The inverse of `_cache_results_to_articles`: the rows a cache hit reads back."""
    return [
        {
            "pmid": a.pmid,
            "title": a.title,
            "journal": a.journal,
            "year": a.year,
            "url": a.url,
            "abstract": a.passage,
            "is_systematic_review": a.is_systematic_review,
            "is_rct": a.is_rct,
            "is_meta_analysis": a.is_meta_analysis,
            "is_guideline": a.is_guideline,
            "publication_types": list(a.publication_types),
        }
        for a in articles
        if a.pmid and a.url and a.passage
    ]


def build_evidence_retriever(db: Any | None = None, *, write_through: bool = False, permission_use=None) -> Any:
    """Compose the production evidence retriever: local evidence cache first, then
    live PubMed. A non-None `db` wires the cache tier; each lookup opens its own
    session. With `db` None only PubMed is wired. All are real sources — no
    fabrication; a cache hit serves the same decay-filtered PubMed articles the
    weekly ingest job or an earlier live search stored. Sources stay internal-only.

    `write_through` files each successful live answer back under its lookup key.
    Only the worker asks for it: the write is part of the three-call pipeline."""
    if _fixture_answered_stack():
        # LLM_FIXTURE_MODE answers every stage locally; evidence too, so a local
        # or Playwright run makes no network call at all (tests-deploy §4).
        from app.features.plan_generation.infrastructure.fixture_provider import (
            FixtureEvidenceRetriever,
        )

        return FixtureEvidenceRetriever()
    from app.core.db_thread import db_in_thread
    from .retrieval_permissions import (
        require_source_use, PermissionedEvidenceRetriever, ACCESS, STORAGE,
        PUBMED_SEARCH, PUBMED_CURRENT_TYPES, OPENFDA_LABEL_SEARCH,
        exact_answer_identity,
        source_network_scope,
    )

    async def admit(identity):
        authority = require_source_use(permission_use)
        await db_in_thread(lambda: authority.check(identity, ACCESS, stage="provider-access"))

    async def check_records(articles, *, storage=False):
        """The admitted articles. A record failing evidence identity is
        EXCLUDED (logged by code), never a whole-job failure (owner order
        2026-10-10); grant and job authority failures still raise."""
        authority = require_source_use(permission_use)
        articles = list(articles)
        records = [asdict(article) for article in articles]
        from .retrieval_permissions import GROUNDING
        admitted = await db_in_thread(
            lambda: authority.admit_evidence(records, actions=STORAGE if storage else GROUNDING)
        )
        return [articles[i] for i in admitted]

    async def before_source():
        await admit(PUBMED_SEARCH)

    async def after_source(articles):
        return await check_records(articles)
    cache_lookup = None
    cache_store = None
    exact_cache_lookup = None
    exact_cache_store = None
    retraction_lookup = None
    if db is not None:

        async def retraction_lookup(pmids: list[str]) -> set[str]:
            from app.core.db_thread import db_in_thread
            from app.db.database import SessionLocal
            from app.models.evidence_retraction_log import EvidenceRetractionLog

            def read():
                with SessionLocal() as session:
                    rows = session.query(EvidenceRetractionLog.pmid).filter(
                        EvidenceRetractionLog.pmid.in_(pmids),
                        # A reviewed use does not unretract the source. Only an
                        # explicitly dismissed record is no longer a finding.
                        (EvidenceRetractionLog.status != "DISMISSED") | EvidenceRetractionLog.status.is_(None),
                    ).all()
                    return {str(row.pmid) for row in rows}

            return await db_in_thread(read)

        async def exact_cache_lookup(identity):
            from app.core.db_thread import db_in_thread
            from app.db.database import SessionLocal
            from app.services.exact_pubmed_cache import read_exact

            def read():
                def authorize_stored(records, audit):
                    source, content = exact_answer_identity(identity, records, audit)
                    require_source_use(permission_use).check(source, STORAGE, content=content, stage="exact-cache-read")
                with SessionLocal() as session:
                    return read_exact(session, identity, authorize_stored=authorize_stored)

            result = await db_in_thread(read)
            if result is not None:
                result = (await check_records(result[0]), *tuple(result)[1:])
            return result

        async def cache_lookup(condition: str, intervention: str) -> list[EvidenceArticle]:
            # Lazy import + off-thread DB read (get_cached_evidence is sync): keeps
            # the event loop unblocked and the adapter free of import-time coupling.
            from app.core.db_thread import db_in_thread
            from app.db.database import SessionLocal
            from app.services.cached_evidence_store import get_cached_evidence

            def read():
                # A SESSION PER LOOKUP. The pipeline runs three of these at
                # once under asyncio.gather; one Session shared across those
                # threads is unsupported by SQLAlchemy and could leave the
                # job's own session unusable for its ledger and terminal writes
                # (review F2).
                with SessionLocal() as session:
                    return get_cached_evidence(session, condition, intervention, permission_use=permission_use)

            cached = await db_in_thread(read)
            if not cached:
                return []
            return _cache_results_to_articles(cached.get("results") or [])

        if write_through:

            async def exact_cache_store(identity, articles, audit):
                from app.core.db_thread import db_in_thread
                from app.db.database import SessionLocal
                from app.services.exact_pubmed_cache import write_exact

                source, content = exact_answer_identity(identity, [asdict(a) for a in articles], asdict(audit))
                authority = require_source_use(permission_use)
                await db_in_thread(lambda: authority.check(source, STORAGE, content=content, stage="exact-cache-write"))
                def write():
                    with SessionLocal() as session:
                        write_exact(session, identity, articles, audit)

                await db_in_thread(write)

            async def cache_store(
                condition: str, intervention: str, articles: list[EvidenceArticle]
            ) -> None:
                from app.core.db_thread import db_in_thread
                from app.db.database import SessionLocal
                from app.services.cached_evidence_store import store_evidence_rows

                authority = require_source_use(permission_use)
                rows = await db_in_thread(
                    lambda: authority.check_evidence(_articles_to_cache_results(articles), actions=STORAGE)
                )
                if not rows:
                    return

                def _write() -> None:
                    session = SessionLocal()  # its own transaction; never the job's session
                    try:
                        store_evidence_rows(
                            session,
                            condition,
                            intervention,
                            rows,
                            source="live",
                            store_text=False,
                        )
                    finally:
                        session.close()

                await db_in_thread(_write)

    from app.features.plan_generation.settings import get_plan_v2_settings
    from app.services.rehab.pubmed_service import current_publication_types

    async def checked_publication_types(pmids):
        await admit(PUBMED_CURRENT_TYPES)
        with source_network_scope(permission_use, PUBMED_CURRENT_TYPES):
            return await current_publication_types(pmids)

    settings = get_plan_v2_settings()
    label_source = None
    if getattr(settings, "PLAN_V2_DRUG_LABEL_SOURCE_ENABLED", False):
        from app.features.plan_generation.infrastructure.drug_label_source import OpenFDADrugLabelSource

        raw_label_source = OpenFDADrugLabelSource(api_key=getattr(settings, "OPENFDA_API_KEY", None))
        class CheckedLabels:
            async def lookup(self, drugs):
                await admit(OPENFDA_LABEL_SEARCH)
                with source_network_scope(permission_use, OPENFDA_LABEL_SEARCH):
                    result = await raw_label_source.lookup(drugs)
                admitted = await check_records(result.articles)
                if len(admitted) != len(result.articles):
                    from dataclasses import replace as _replace
                    result = _replace(result, articles=tuple(admitted))
                return result
        label_source = CheckedLabels()
    return PermissionedEvidenceRetriever(PubMedEvidenceRetriever(
        cache_lookup=cache_lookup,
        cache_store=cache_store,
        exact_cache_lookup=exact_cache_lookup,
        exact_cache_store=exact_cache_store,
        retraction_lookup=retraction_lookup,
        publication_type_refresh=checked_publication_types,
        label_source=label_source,
        before_source=before_source,
        after_source=after_source,
        source_network=lambda: source_network_scope(permission_use, PUBMED_SEARCH),
    ), permission_use)
