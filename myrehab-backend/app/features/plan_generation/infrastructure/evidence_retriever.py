"""Evidence retriever adapter — V4 hybrid layer (Slice 1).

Concrete `EvidenceRetriever` wrapping the production PubMed service. When the
internal registry does not cover a condition, the use case calls this to GROUND
the generated plan in real, graded external evidence.

Source chain (fail-over, mirrors the LLM fallback philosophy):
    1. PubMed (NCBI E-utilities, via PubMedService.search)
    2. Clinical-guideline vector store (optional; wired when a db session is given)
    -> future sources slot in here.

Contract (enforced by the port):
  * Never fabricates. Every EvidenceArticle carries a real PMID + URL returned by
    NCBI; these are validated again before the plan is saved (hard PMID gate).
  * Sources are internal-only. This adapter returns evidence for grounding +
    audit; the caller MUST NOT surface PMIDs/URLs to the doctor or patient.
  * Raises EvidenceUnavailable only when ALL sources fail, so the use case can
    fail closed (never emit an ungrounded plan on a registry miss).
"""

from __future__ import annotations

import asyncio
import inspect
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Iterator
import logging
import re
import time
from copy import deepcopy
from dataclasses import asdict, is_dataclass, replace
from typing import Any, Awaitable, Callable

from app.features.plan_generation.application.ports import (
    EvidenceArticle,
    EvidenceQuery,
)
from app.features.plan_generation.domain.errors import EvidenceSourceUnreachable
from app.services.rehab.retraction_metadata import is_retraction

# One definition of "PubMed did not answer", shared with the offline ingest that
# writes the cache this retriever reads. Two copies of this set is how a row
# written from a 429 came back to the retriever as a clinical zero.
# `_make_lookup_key` comes from the same place for the same reason: a miss is
# reported by the key the row would be filed under, and a second implementation
# of that key would name rows that do not exist.
from app.services.cached_evidence_store import PUBMED_FAILURE_SOURCES, _make_lookup_key

logger = logging.getLogger(__name__)


# ── Condition normalisation for literature search ──────────────────────────
#
# PubMed free-text search ANDs every token inside the `(condition)` group, so a
# clinical NARRATIVE can only ever narrow toward zero. The `condition` reaching
# this adapter is `patient.diagnosis` (unconstrained free text, max_length=500)
# or, when that is empty, the ENTIRE case history — neither is a search term.
#
# Measured against live NCBI, 5 realistic narratives across 5 specialties:
#   narrative (150-243 chars) -> 0 hits, every one
#   clinical term             -> 169-952 hits
# Same query template, same day. This is the whole class, not one bad query.
#
# The normalisation below is STRUCTURAL and carries no clinical knowledge: it
# cannot name a disease, a drug, or a body region, and it must not learn to.
# A keyword->condition table here would be a hardcoded disease-specific rule,
# which the charter forbids and which the `_specialties_for` removal already
# established as the wrong shape for this system.
#
# NOTE ON THE REAL FIX: `pubmed_service.py` already has a MeSH-qualified query
# path (build_enhanced_query) that produces properly-indexed terms. It is gated
# on `icd10_code`, which `POST /api/patients` never populates, so it is dead for
# API-created patients. THAT is the durable fix; this normaliser is the fallback
# path made correct, not a replacement for it.
_NARRATIVE_STOPWORDS = frozenset(
    {
        # English function words and narrative scaffolding only. No clinical term
        # appears here, and none may be added.
        "with",
        "and",
        "or",
        "on",
        "of",
        "the",
        "a",
        "an",
        "in",
        "at",
        "for",
        "to",
        "ago",
        "day",
        "days",
        "week",
        "weeks",
        "month",
        "months",
        "year",
        "years",
        "old",
        "history",
        "comorbid",
        "comorbidity",
        "comorbidities",
        "current",
        "currently",
        "prior",
        "recent",
        "recently",
        "presents",
        "presenting",
        "patient",
        "male",
        "female",
        "since",
        "status",
        "predicted",
        # Laterality. Positional qualifiers, not conditions — the literature is
        # not indexed by side, so each one spends a term of the AND budget
        # without narrowing anything clinically. Measured: dropping "Bilateral"
        # took knee osteoarthritis from 2 articles to 18.
        "bilateral",
        "unilateral",
        "left",
        "right",
    }
)

# Upper bound on terms in a generated candidate. Beyond ~4 ANDed tokens a
# free-text PubMed query is empirically dead.
_CONDITION_MAX_TERMS = 4

# Lower bound. Relaxing to a SINGLE token is deliberately NOT done: measured
# live, "Traumatic incomplete SCI" returns 1 article while "Traumatic" alone
# returns 155 — of general trauma rehabilitation, not spinal cord injury.
# Abundant-but-irrelevant evidence is worse than thin-but-topical, because the
# plan is grounded in whatever comes back. Two tokens is the floor.
_CONDITION_MIN_TERMS = 2


def normalise_condition(text: str, max_terms: int = _CONDITION_MAX_TERMS) -> str:
    """Reduce a clinical narrative to a bounded, searchable term string.

    Structural only — clause boundary, bracket removal, digit-bearing token
    removal, function-word removal, length cap. Returns "" when nothing
    searchable survives, which the caller treats as "do not query".
    """
    if not text:
        return ""
    s = text.strip()
    # Leading clause: a clinical narrative front-loads the primary diagnosis;
    # everything after the first sentence or semicolon is comorbidity and
    # context, which only narrows the AND.
    s = re.split(r"[.;]", s, maxsplit=1)[0]
    # Bracketed content: lab values and staging asides. Also removes UNBALANCED
    # brackets — "(eGFR 24)" nested inside the query's own "(...)" corrupts the
    # PubMed query grammar independently of length.
    s = re.sub(r"\([^)]*\)?", " ", s)
    s = re.sub(r"\[[^\]]*\]?", " ", s)
    # First comma-clause is the diagnosis proper.
    s = s.split(",")[0]
    terms: list[str] = []
    for raw in s.split():
        tok = raw.strip().strip("-–—:+/\\()[]")
        if not tok or len(tok) < 2:
            continue
        # Any digit-bearing token is a dose, grade, score, percentage or stage —
        # never an indexed concept.
        if any(ch.isdigit() for ch in tok):
            continue
        if tok.lower() in _NARRATIVE_STOPWORDS:
            continue
        terms.append(tok)
        if len(terms) >= max_terms:
            break
    return " ".join(terms)


def condition_candidates(text: str) -> list[str]:
    """Search candidates, MOST SPECIFIC FIRST.

    The caller tries these in order and stops at the first that returns
    evidence, so a precise query wins when it works and only degrades as far as
    it must. Measured live: 0/5 narratives returned evidence before, 5/5 after,
    with the specific form retained where it succeeds ("Ischemic stroke", 71
    articles) rather than collapsing everything to a generic token.
    """
    out: list[str] = []
    for n in range(_CONDITION_MAX_TERMS, _CONDITION_MIN_TERMS - 1, -1):
        cand = normalise_condition(text, max_terms=n)
        if cand and cand not in out:
            out.append(cand)
    return out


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
    to the bare `_DOMAIN_INTERVENTION` term ("rehabilitation") and NCBI returns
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

    STRUCTURAL BY CHARTER: this cannot name a disease, a drug or a body region,
    exactly like `normalise_condition` above it. It asks one question — does the
    text contain a token PubMed's Latin term index can match at all?
    """
    text = text or ""
    # ANY non-ASCII letter disqualifies the whole condition, not just its own
    # token. A mixed-script diagnosis is the trap: measured live 2026-07-27,
    # "Церебрал фалаж, спастик диплегия, GMFCS II" contains the Latin acronym
    # GMFCS, so an "at least one Latin token" rule passed it through — and PubMed
    # still discarded the Cyrillic carrying the actual meaning and returned the
    # generic pack (10/10 overlap). The clinical content, not a stray acronym,
    # has to be indexable.
    if any(ch.isalpha() and not ch.isascii() for ch in text):
        return False
    for raw in text.replace(",", " ").replace(";", " ").split():
        token = "".join(ch for ch in raw if ch.isalpha())
        if len(token) >= _MIN_SEARCH_TERM_LEN and token.isascii():
            return True
    return False


class EvidenceUnavailable(EvidenceSourceUnreachable, RuntimeError):
    """Raised when every evidence source failed (not 'no results' — actual failure).

    'No results found' is an empty list (a real, grounded answer: nothing exists).
    This exception means we could not reach the evidence at all, which on a
    registry miss must trigger fail-closed in the use case.
    """


class EvidenceCacheUnavailable(EvidenceUnavailable):
    """Cache coverage could not be measured; no external work is authorized."""


# Domain -> PubMed intervention term. One retriever serves every plan element;
# each domain maps to the query shape PubMed needs. Exercises use the rehab
# default; the others get their own clinical framing (extended in later slices).
_DOMAIN_INTERVENTION: dict[str, str] = {
    "exercise": "rehabilitation",
    "drug_interaction": "drug interaction",
    "supplement": "dietary supplement",
    "diet": "diet therapy",
    "safety_policy": "clinical practice guideline",
}

_RELEVANCE_NOISE = frozenset(
    {
        "clinical",
        "patient",
        "patients",
        "rehabilitation",
        "therapy",
        "treatment",
        "review",
        # SEVERITY AND CHRONICITY DECIDE NOTHING ON THEIR OWN.
        #
        # These words appear in every specialty, so a query whose only
        # comparable token is one of them matched a different disease entirely.
        # Executed against HEAD, 2026-09-03: "chronic low back pain" admitted
        # "Chronic kidney disease: exercise capacity in dialysis patients" and
        # "Chronic obstructive pulmonary disease and pulmonary rehabilitation";
        # "severe knee osteoarthritis" admitted "Severe traumatic brain injury
        # outcomes". Excluding them from the decisive set costs nothing: no
        # clinical concept is identified by its severity adjective.
        "chronic",
        "acute",
        "severe",
        "moderate",
        "mild",
        "primary",
        "secondary",
        "bilateral",
        "unilateral",
        "early",
        "late",
        "recent",
        "persistent",
        "recurrent",
        "postoperative",
        "preoperative",
        "adult",
        "adults",
        "elderly",
        "older",
        "randomised",
        "randomized",
        "controlled",
        "trial",
        "study",
        "systematic",
        "meta",
        "analysis",
        "guideline",
        "guidelines",
        "outcomes",
        "outcome",
        "management",
        "exercise",
        "training",
        "program",
        "programme",
    }
)

# Very short words carry no clinical identity and match everything.
_RELEVANCE_STOPWORDS = frozenset(
    {
        "and",
        "the",
        "for",
        "with",
        "without",
        "after",
        "before",
        "into",
        "from",
        "not",
        "non",
        "per",
        "via",
        "any",
        "all",
        "one",
        "two",
        "day",
        "week",
        "vs",
        "or",
        "of",
        "in",
        "on",
        "to",
        "at",
        "by",
        "is",
        "are",
        "no",
    }
)

# The minimum length of a comparable token.
#
# It was FIVE, which silently removed the identity of most rehabilitation
# conditions. Executed against HEAD, 2026-09-03: "low back pain", "knee pain",
# "neck pain", "hip pain" and "foot drop" each produced an EMPTY comparable set,
# and the filter below then rejected every retrieved article for them — 100% of
# a live PubMed pack for the most-studied conditions in the specialty, thrown
# away after being fetched, indistinguishable downstream from "no literature
# exists". Three characters admits `hip`, `arm`, `leg`, `gait`, `knee`, `pain`
# and `drop`; the stopword set above removes the connectives that a three-letter
# floor would otherwise let in.
_RELEVANCE_MIN_TOKEN = 3


def _relevance_tokens(text: str, *, drop_noise: bool) -> set[str]:
    """Split clinical text into comparable tokens.

    Hyphens are SEPARATORS, not word characters. Treating them as part of a token
    made the model's own preferred spelling unmatchable: the query term
    ``low-molecular-weight`` could never equal the title's ``low molecular
    weight``, because one is a single token and the other is three.
    """

    import re

    tokens = {
        token.casefold()
        for token in re.findall(r"[A-Za-z][A-Za-z0-9]+", (text or "").replace("-", " "))
        if len(token) >= _RELEVANCE_MIN_TOKEN
    }
    tokens -= _RELEVANCE_STOPWORDS
    if drop_noise:
        tokens -= _RELEVANCE_NOISE
    return tokens


def evidence_title_matches_query(article: EvidenceArticle, query_text: str) -> bool:
    """Reject obviously cross-population evidence using query/title provenance.

    This is lexical validation, not clinical routing: the terms come entirely
    from the model-authored evidence query and the externally returned title.

    Matching is by shared PREFIX, not by exact equality. Exact equality is the
    wrong test for clinical vocabulary, where the query carries a drug CLASS and
    the literature carries its morphological variants: ``heparin``/``heparins``,
    ``NSAID``/``NSAIDs``, ``bleed``/``bleeding``. Measured on the celecoxib +
    enoxaparin interaction need (live job 59ad5022, 2026-08-30), the old rule
    discarded four of five on-target titles, and at the last relaxation step
    discarded ALL of them - including "Low molecular weight heparin
    thromboprophylaxis after knee replacement", which is precisely the evidence
    being searched for. Every article was retrieved and then thrown away, so the
    stage reported `required_safety_evidence_unavailable` and the whole
    generation died claiming no evidence existed.

    Same architectural condition as RC-11, one filter later: retrieval admits an
    article, a downstream lexical rule rejects it by a different standard, and
    the gate blames the evidence. Cross-population rejection is unchanged - two
    unrelated clinical vocabularies still share no prefix.
    """

    query_terms = _relevance_tokens(query_text, drop_noise=True)
    if not query_terms:
        # UNDECIDABLE IS NOT REJECT.
        #
        # With no comparable term this filter has no basis for a verdict, and
        # encoding that as "reject everything" is how a full, on-target PubMed
        # pack was fetched and then silently discarded — the retriever returned
        # nothing and the run was indistinguishable from "no literature exists".
        # The filter's whole purpose is to catch an obviously cross-population
        # article; it cannot claim one when it cannot compare. Retrieval already
        # targeted this query, and every consequential claim still has to be
        # grounded in an actual passage downstream, so admitting here cannot put
        # an unsupported claim in front of a doctor. It is logged so the
        # condition is visible rather than assumed.
        logger.info(
            "evidence_relevance_undecidable query_chars=%d title_chars=%d admitted=True",
            len(query_text or ""),
            len(article.title or ""),
        )
        return True
    title_terms = _relevance_tokens(article.title or "", drop_noise=False)
    if not title_terms:
        return True
    return any(
        title_term.startswith(query_term) or query_term.startswith(title_term)
        for query_term in query_terms
        for title_term in title_terms
    )


# Evidence-strength tiers, mirroring the GRADE logic the pipeline already trusts
# (PubMedService.grade_evidence treats systematic reviews and meta-analyses as the
# same top stratum, then RCTs, then guidelines). Lower tier number == stronger.
_TIER_META_OR_SR = 0  # meta-analysis or systematic review (GRADE A drivers)
_TIER_RCT = 1  # randomized controlled trial (GRADE B/C driver)
_TIER_GUIDELINE = 2  # clinical practice guideline
_TIER_UNCLASSIFIED = 3  # background / observational / unclassified


def _evidence_tier(article: Any) -> int:
    """Map an EvidenceArticle to its strength tier (0 = strongest).

    Meta-analysis and systematic review are co-equal at the top, exactly as
    PubMedService.grade_evidence counts them together. An article flagged with
    several types takes its strongest applicable tier."""
    if getattr(article, "is_meta_analysis", False) or getattr(
        article, "is_systematic_review", False
    ):
        return _TIER_META_OR_SR
    if getattr(article, "is_rct", False):
        return _TIER_RCT
    if getattr(article, "is_guideline", False):
        return _TIER_GUIDELINE
    return _TIER_UNCLASSIFIED


def _year_key(article: Any) -> int:
    """Publication year as an int for recency ordering; unparseable -> 0 (oldest).

    Deterministic: a missing or malformed year sorts last within its tier rather
    than raising."""
    raw = str(getattr(article, "year", "") or "").strip()
    digits = raw[:4]
    return int(digits) if digits.isdigit() else 0


# Maximum evidence articles threaded into the prompt after reranking. The merged
# pack can reach ~30 (three domains x the per-domain max_results of 10); emitting
# all of them costs ~2k prompt tokens per generation and dilutes the strongest
# signal.
#
# 12 > the per-domain max of 10 was once read as "no single domain can be
# starved". It does not follow. Sorting by publication type is domain-blind, and
# exercise rehabilitation is far richer in systematic reviews than drug-exercise
# interaction work, so with three domains competing the THIRD one reliably gets
# zero slots — demonstrated in test_evidence_cap_keeps_every_domain. A supplement
# or drug question the case actually raises then reaches the model with no
# evidence behind it, and every claim in that area is correctly withheld as
# ungrounded.
_MAX_EVIDENCE_FOR_PROMPT = 12

# Slots each requested domain keeps before the rest are filled by strength. Small
# on purpose: it guarantees a voice, not a quota. With three domains that reserves
# 6 of 12 and leaves half the pack to the strongest evidence regardless of domain.
_PER_DOMAIN_FLOOR = 2


def rerank_evidence_by_strength(
    articles: list[Any], top_n: int | None = _MAX_EVIDENCE_FOR_PROMPT
) -> list[Any]:
    """Order an evidence pack strongest-first, deterministically, then cap to top_n.

    The pack reaches the LLM in PubMed *relevance* order, which is not the same as
    evidence *strength*: a meta-analysis ranked low on relevance would otherwise
    sit below a merely-relevant RCT, and the LLM grounds on what it sees first.
    This reorders by the signals the pipeline already computes:

        1. evidence tier   — meta-analysis/SR > RCT > guideline > unclassified
        2. recency         — newer year first (a fresher SR outranks an older one)
        3. PMID (ascending)— final stable tiebreaker so the order is FULLY
                             deterministic regardless of input order

    After ordering, the list is capped to the strongest `top_n` articles (None or
    a non-positive value disables the cap). Because the ordering runs first, the
    cap keeps the strongest evidence and drops only the weakest — never random.
    Capping here covers BOTH the prompt and the PMID gate's valid set (they read
    the same returned list), so the LLM can only cite what it is shown and the
    gate validates against exactly that set: no starvation, full consistency.

    Pure and deterministic: same input list -> identical output list every call
    (required for reproducible audit ids). Returns a NEW list; never mutates the
    frozen EvidenceArticle items. Empty/singleton packs are returned unchanged."""
    ordered = sorted(
        articles,
        key=lambda a: (
            _evidence_tier(a),
            -_year_key(a),
            (getattr(a, "pmid", "") or ""),
        ),
    )

    # A PMID can be returned by several safety questions.  Flattening the
    # per-query result graph used to duplicate the article while discarding the
    # query ids; the later cap then kept two arbitrary ``safety_policy`` rows and
    # silently erased evidence for the other questions.  Deduplicate the content
    # while unioning the machine-facing need ids so one passage can cover several
    # questions without being transmitted several times.
    unique: list[Any] = []
    by_pmid: dict[str, int] = {}
    for article in ordered:
        pmid = str(getattr(article, "pmid", "") or "").strip()
        if not pmid or pmid not in by_pmid:
            if pmid:
                by_pmid[pmid] = len(unique)
            unique.append(article)
            continue
        index = by_pmid[pmid]
        previous = unique[index]
        query_ids = tuple(
            dict.fromkeys(
                (
                    *tuple(getattr(previous, "query_ids", ()) or ()),
                    *tuple(getattr(article, "query_ids", ()) or ()),
                )
            )
        )
        passage = getattr(previous, "passage", "") or getattr(article, "passage", "") or ""
        try:
            unique[index] = replace(previous, query_ids=query_ids, passage=passage)
        except TypeError:
            # Non-dataclass test/adapter objects retain their first occurrence;
            # production EvidenceArticle is frozen and always follows the branch
            # above.  Never mutate an injected object as a hidden side effect.
            pass
    ordered = unique
    if len(ordered) < 2:
        return list(ordered)
    if top_n is None or top_n <= 0:
        return ordered

    # Preserve each exact evidence need, not merely each broad domain.  Seven
    # different safety questions all carry ``domain=safety_policy``; a domain
    # floor cannot distinguish infection, VTE, falls, vital-sign and glycaemia
    # evidence.  Legacy/domain-only articles still get a domain coverage key.
    def _coverage_keys(article: Any) -> tuple[str, ...]:
        query_ids = tuple(getattr(article, "query_ids", ()) or ())
        if query_ids:
            return tuple(f"query:{value}" for value in query_ids if value)
        domain = str(getattr(article, "domain", "") or "").strip()
        return (f"domain:{domain}",) if domain else ()

    needs = list(dict.fromkeys(key for article in ordered for key in _coverage_keys(article)))
    if len(needs) < 2:
        return ordered[:top_n]

    reserved: set[int] = set()
    for need in needs:
        for index, article in enumerate(ordered):
            if need not in _coverage_keys(article):
                continue
            reserved.add(index)
            break

    # Coverage is a clinical invariant, not an optimization.  If the configured
    # cap is smaller than the minimum set needed to retain all requested
    # questions, expand only to that minimum instead of silently dropping a
    # question.  A multi-query PMID occupies one slot and naturally limits cost.
    effective_cap = max(top_n, len(reserved))

    chosen = set(reserved)
    for index in range(len(ordered)):
        if len(chosen) >= effective_cap:
            break
        chosen.add(index)

    # Rebuilt in the ordered sequence, so the result stays strongest-first and
    # byte-identical for the same input.
    return [ordered[i] for i in sorted(chosen)]


def _drug_or_group(query: EvidenceQuery) -> str:
    """`(a OR b OR c)` for the drug domain, or `""`.

    OR, not AND: a patient on three drugs has evidence about any one of them and
    almost never about all three together. Parentheses are stripped from the
    names because they are structural in a PubMed term — a name carrying one
    would corrupt the grammar, which is the same class of failure that made
    normalise_condition strip brackets in the first place.
    """
    # The domain key is "drug_interaction"; "drug" is only the label in logs.
    if query.domain != "drug_interaction" and not _structured_query(query):
        return ""
    names = [
        " ".join(str(d).replace("(", " ").replace(")", " ").split())
        for d in (query.drugs or ())
        if isinstance(d, str) and str(d).strip()
    ]
    unique = [n for i, n in enumerate(names) if n and n not in names[:i]]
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
    if _structured_query(query):
        if not query.intervention.strip():
            raise ValueError("structured evidence query requires an explicit intervention")
        clauses = [query.intervention.strip()]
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
    if query.domain not in _DOMAIN_INTERVENTION:
        # A silent rehabilitation default here rehab-intersected drug-safety
        # searches when the interpreter emitted free-text domains, making them
        # structurally empty (job 4cd7f2db, 2026-08-30). The authoring schema is
        # enum-constrained only on the legacy path. Explicit candidate questions
        # use their own intervention above; any other unknown domain is an
        # invalid request, not permission to replace its topic.
        logger.warning(
            "evidence_domain_unrecognized domain=%r rejected=True",
            str(query.domain)[:80],
        )
        raise ValueError("unknown evidence domain requires an explicit intervention")
    intervention = _DOMAIN_INTERVENTION[query.domain]
    drugs = _drug_or_group(query)
    return f"{intervention} AND {drugs}" if drugs else intervention


def _structured_query(query: EvidenceQuery) -> bool:
    """Candidate questions carry intent, rather than a legacy domain shortcut."""
    return bool(
        query.query_id
        or query.intervention
        or query.population
        or query.rehabilitation_phase
        or query.status
        or query.origin_ids
    )


def _condition_forms(query: EvidenceQuery) -> list[str]:
    if _structured_query(query) or query.icd10_code:
        # Removing the final token changed a swallowing question into general
        # stroke evidence in job 0bcee740. A structured question is indivisible;
        # an empty result is auditable and must not be made to look like coverage.
        return [query.condition.strip()]
    return condition_candidates(query.condition) or [query.condition]


def evidence_matches_query(article: Any, query: EvidenceQuery) -> bool:
    """Lexical topic screening, never an assertion of clinical applicability.

    Structured retrieval must match its intervention as well as its disease.
    Where condition and intervention share a topic, the passage must contain
    that topic. This derives terms only from the question; it adds no clinical
    keyword map. Complete source passages still require independent verification.
    """
    if not _structured_query(query):
        return evidence_title_matches_query(article, query.condition)
    content = " ".join(
        (
            str(getattr(article, "title", "") or ""),
            str(getattr(article, "passage", "") or getattr(article, "abstract", "") or ""),
        )
    )
    content_terms = _relevance_tokens(content, drop_noise=False)
    condition_terms = _relevance_tokens(query.condition, drop_noise=True)
    intervention_terms = _relevance_tokens(query.intervention, drop_noise=True)
    # Query-writing scaffolding is not a clinical topic.
    condition_terms -= {"planning", "related", "symptoms"}
    intervention_terms -= {"planning", "related", "symptoms"}

    def matches(terms: set[str]) -> bool:
        return bool(terms) and any(
            actual.startswith(term) or term.startswith(actual)
            for term in terms
            for actual in content_terms
        )

    if not matches(condition_terms):
        return False
    # An intervention made only of scaffolding words ("Postoperative
    # rehabilitation") has no topic of its own to screen on; the condition
    # already carried the screening. `matches()` on an empty set is False, and
    # that False vetoed EVERY article for such a question (production job
    # bab41339, 2026-09-06): the condition passed, the intervention could not.
    if intervention_terms and not matches(intervention_terms):
        return False
    focus = condition_terms & intervention_terms
    return not focus or matches(focus)


def _pubmed_query_forms(query: EvidenceQuery) -> list[tuple[str, str, str]]:
    """Search the assessor's index terms first, preserving topic and drugs.

    Population/phase prose remains in the full question for applicability
    verification. AND-ing those sentences into retrieval produced 19/20 empty
    first searches in the four-case staging run. No clinical synonym is added.
    """
    if not _structured_query(query):
        return [(condition, _intervention_for(query), "") for condition in _condition_forms(query)]
    forms: list[tuple[str, str, str]] = []
    core_condition = (query.search_condition or "").strip()
    core_intervention = (query.search_intervention or "").strip()
    if core_condition and core_intervention and has_searchable_terms(core_condition) and has_searchable_terms(core_intervention):
        clauses = [core_intervention]
        drugs = _drug_or_group(query)
        if drugs:
            clauses.append(drugs)
        core = " AND ".join(f"({clause})" for clause in clauses)
        forms.append((core_condition, core, "assessor_search_terms"))
    topic = _intervention_for(query, qualifiers=False)
    if (query.condition.strip(), topic) not in {(c, i) for c, i, _ in forms}:
        reason = "population_phase_qualifiers_dropped" if topic != _intervention_for(query) else ""
        forms.append((query.condition.strip(), topic, reason))
    return forms


def build_pubmed_term(query: EvidenceQuery) -> str:
    """The first actual outbound form, sharing composition with retrieval."""
    condition, intervention, _ = _pubmed_query_forms(query)[0]
    return f"({condition}) AND ({intervention})"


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


class PubMedEvidenceRetriever:
    """EvidenceRetriever backed by PubMedService, with an optional guideline-vector
    fallback. Satisfies the EvidenceRetriever Protocol structurally."""

    def __init__(
        self,
        *,
        cache_lookup: Callable[[str, str], Awaitable[list[EvidenceArticle]]] | None = None,
        guideline_fallback: Callable[[str], Awaitable[list[dict[str, Any]]]] | None = None,
        cache_store: Callable[[str, str, list[EvidenceArticle]], Awaitable[None]] | None = None,
        exact_cache_lookup: Callable[..., Any] | None = None,
        exact_cache_store: Callable[..., Any] | None = None,
        retraction_lookup: Callable[[list[str]], Awaitable[set[str] | None]] | None = None,
    ) -> None:
        """Injected callables keep this adapter free of SQLAlchemy and unit-testable:

        * ``cache_lookup`` — async ``(condition, intervention) -> [EvidenceArticle]``
          reading the local evidence cache (the offline-first hot path). A hit
          short-circuits the live NCBI call. When omitted, the cache tier is off.
        * ``guideline_fallback`` — async ``(condition) -> [chunk dict]`` from the
          clinical-guideline vector store (the caller binds the db session).
        * ``cache_store`` — async (condition, intervention, articles) filing a successful live answer under the lookup key.
        """
        self._cache_lookup = cache_lookup
        self._guideline_fallback = guideline_fallback
        self._cache_store = cache_store
        self._exact_cache_lookup = exact_cache_lookup
        self._exact_cache_store = exact_cache_store
        self._retraction_lookup = retraction_lookup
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
        row = {"query": asdict(query), **details}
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
            _structured_query(query),
            _intervention_for(query),
            (query.search_condition or "").strip(),
            (query.search_intervention or "").strip(),
        )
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
        if not memo_hit:
            memo[key] = asyncio.ensure_future(self._retrieve_for(query))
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
            raise
        memo[key] = articles
        # Recheck after every source/cache tier. A cached article can have been
        # retracted since ingestion; caching a prior absence is not clearance.
        metadata_retracted = {a.pmid for a in articles if is_retraction(a.publication_types)}
        lookup = getattr(self, "_retraction_lookup", None)
        excluded = None
        status = "unknown"
        if lookup is not None and articles:
            try:
                excluded = await lookup([a.pmid for a in articles])
                status = "not_listed_locally" if excluded is not None else "unknown"
            except Exception as exc:
                status = "check_unavailable"
                logger.warning("evidence_retraction_lookup_unavailable kind=%s", type(exc).__name__)
        rejected = metadata_retracted | set(excluded or ())
        self._record_query_audit(query, kind="retraction_check", status=status,
            pmids_excluded=sorted(rejected), checked_local_log=excluded is not None)
        articles = [replace(a, retraction_status=status) for a in articles if a.pmid not in rejected]
        self._record_query_audit(
            query,
            kind="retrieval_summary",
            outcome="returned" if articles else "empty",
            memo_hit=memo_hit,
            duration_ms=round((time.monotonic() - started) * 1000, 3),
            pmids=[a.pmid for a in articles],
            estimated_cost_usd=None,
        )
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
        if not has_searchable_terms(condition):
            logger.warning(
                "evidence_condition_unsearchable domain=%s condition_len=%d "
                "— PubMed would ignore these terms and return the generic "
                "'%s' pack; returning empty instead",
                query.domain,
                len(condition),
                _DOMAIN_INTERVENTION.get(query.domain, "rehabilitation"),
            )
            return []

        if _structured_query(query):
            # Do not send mixed-script or empty question dimensions that PubMed
            # could discard while still returning a plausible generic pack.
            for value in (query.intervention, query.population, query.rehabilitation_phase):
                if value and not has_searchable_terms(value):
                    raise ValueError("structured evidence query contains unsearchable intent")

        intervention = _intervention_for(query)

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
        lookup_key = _make_lookup_key(condition, intervention)
        condition_len = len(condition)

        # ---- Source 0: local evidence cache (offline-first, ~0ms) -------------
        # The weekly ingest job pre-caches real, decay-filtered PubMed articles for
        # common conditions. A cache HIT returns immediately WITHOUT touching NCBI
        # — this is the documented hot path. Only a measured miss admits live
        # retrieval. An unreadable cache is a technical failure, not proof that
        # completed evidence work is absent or permission to purchase it again.
        if self._cache_lookup is not None:
            try:
                cached = await self._cache_lookup(condition, intervention)
            except Exception as e:  # noqa: BLE001 — preserve the technical failure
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
                raise EvidenceCacheUnavailable("evidence cache lookup unavailable") from e
            if cached:
                cached = [a for a in cached if evidence_matches_query(a, query)]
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
                return cached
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
                    condition,
                    query.domain,
                    intervention,
                )

        # ---- Source 1: PubMed -------------------------------------------------
        pubmed_failed = False
        try:
            articles = await self._search_pubmed(query, intervention)
            if articles:
                await self._write_through(condition, intervention, lookup_key, articles)
                return articles
            # Empty (not failed) -> a real answer (no matching evidence). Fall
            # through to the guideline source in case it has coverage PubMed lacked.
        except EvidenceCacheUnavailable:
            # A cache outage cannot authorize another source or query relaxation.
            raise
        except Exception as e:  # noqa: BLE001 — any PubMed failure -> try next source
            pubmed_failed = True
            logger.warning(
                "evidence_pubmed_failed domain=%s condition_len=%d lookup_key=%s reason=%s",
                query.domain,
                condition_len,
                lookup_key,
                type(e).__name__,
            )

        # ---- Source 2: guideline vector store (optional) ----------------------
        guideline_failed = False
        # Bound unconditionally: the decision below asks whether this tier
        # PRODUCED anything, so the name must exist even when the tier is not
        # wired or raised before assigning.
        mapped: list = []
        if self._guideline_fallback is not None:
            try:
                # Semantic retrieval can use the full patient applicability
                # context; only PubMed's Boolean index query drops prose.
                fallback_text = f"({query.condition}) AND ({_intervention_for(query)})" if _structured_query(query) else condition
                chunks = await self._guideline_fallback(fallback_text)
                mapped = [
                    article
                    for article in self._chunks_to_articles(chunks)
                    if evidence_matches_query(article, query)
                ]
                if mapped:
                    return mapped
            except Exception as e:  # noqa: BLE001
                guideline_failed = True
                logger.warning(
                    "evidence_guideline_failed domain=%s condition_len=%d lookup_key=%s reason=%s",
                    query.domain,
                    condition_len,
                    lookup_key,
                    type(e).__name__,
                )

        # ---- Decide: empty answer vs total failure ----------------------------
        # If PubMed actually reached NCBI and simply returned nothing (no failure),
        # and the guideline source likewise did not fail, this is a genuine
        # "no evidence found" -> empty list (caller may still fail closed on a miss,
        # but that's a different signal than 'sources unreachable').
        # A SOURCE THAT CANNOT REPORT ITS OWN FAILURE IS NOT A WORKING SOURCE.
        #
        # `guideline_failed` could only ever be True if the fallback RAISED --
        # and `search_guideline_chunks` catches every exception and returns []
        # ("Search failed (non-fatal)"). So in production, where the tier IS
        # wired (worker.py -> build_evidence_retriever), `guideline_failed` was
        # permanently False, `no_working_source` was permanently False, and
        # `EvidenceUnavailable` could NEVER be raised.
        #
        # The effect is the one distinction this whole path exists to preserve:
        # a total NCBI outage returned an empty list, indistinguishable from
        # "no literature exists on this question". The generation then proceeded
        # on `evidence_retrieval_empty` and the doctor was eventually told
        # "Required safety evidence is unavailable" -- a clinical-sounding
        # verdict for a network fault.
        #
        # The fix does not depend on the fallback learning to report failure.
        # It asks the question that is actually answerable: did any source
        # PRODUCE anything? If PubMed is down and the guideline tier returned
        # nothing, we cannot tell "the guideline store has no coverage" from
        # "the guideline store is down" -- and with the primary already failed,
        # that is exactly when to fail closed.
        any_source_failed = pubmed_failed or guideline_failed
        guideline_produced_nothing = not mapped
        no_working_source = pubmed_failed and (
            self._guideline_fallback is None or guideline_failed or guideline_produced_nothing
        )
        if no_working_source:
            # Same reason as the raise in `_search_pubmed`: this message is
            # persisted in the job row, so it names the row rather than the
            # patient. `condition_len` and `lookup_key` are already in scope and
            # are what an operator needs to find the cache entry.
            raise EvidenceUnavailable(
                f"all evidence sources failed for domain={query.domain} "
                f"condition_len={condition_len} lookup_key={lookup_key}"
            )
        if any_source_failed:
            logger.info(
                "evidence_partial_source_failure domain=%s condition_len=%d "
                "lookup_key=%s — returning empty (a reachable source found nothing)",
                query.domain,
                condition_len,
                lookup_key,
            )
        return []

    async def _await_shared_work(self, memo: dict, key: tuple, pending: Any) -> Any:
        if not inspect.isawaitable(pending):
            return pending
        readers = getattr(self, "_shared_readers", None)
        if readers is None:
            readers = self._shared_readers = {}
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
        memo = getattr(self, "_effective_pubmed_searches", None)
        if memo is None:
            memo = self._effective_pubmed_searches = {}
        key = (condition, intervention, tuple(sorted(kwargs.items())))
        shared = key in memo
        if not shared:

            async def dispatch():
                exact_identity = None
                lookup = getattr(self, "_exact_cache_lookup", None)
                store = getattr(self, "_exact_cache_store", None)
                if (lookup or store) and getattr(service, "db", None) is None:
                    from app.services.exact_pubmed_cache import request_identity

                    exact_identity = request_identity(condition, intervention, kwargs)
                if lookup is not None and exact_identity is not None:
                    cache_started = time.monotonic()
                    cached = None
                    cache_outcome = "miss"
                    cache_error = None
                    try:
                        cached = await asyncio.wait_for(
                            lookup(exact_identity), _WRITE_THROUGH_TIMEOUT_S
                        )
                        cache_outcome = "hit" if cached is not None else "miss"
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
                    if not hasattr(self, "_query_audit"):
                        self._query_audit = []
                    self._query_audit.append(cache_row)
                    record_call_audit(cache_row)
                    if cache_error is not None:
                        raise EvidenceCacheUnavailable(
                            "exact evidence cache lookup unavailable"
                        ) from cache_error
                    if cached is not None:
                        return cached
                started = time.monotonic()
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

                    with capture_ncbi_requests() as requests:
                        row["http_requests"] = requests
                        result = await service.search(condition, intervention, **kwargs)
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

            memo[key] = asyncio.create_task(dispatch())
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
        _audit = None
        attempts = _pubmed_query_forms(query)
        for idx, (cand, attempt_intervention, relaxation) in enumerate(attempts):
            articles, _audit, shared_search = await self._shared_pubmed_search(
                svc,
                cand,
                attempt_intervention,
                audit_query=query,
                max_results=query.max_results,
                # A MeSH replacement must not discard the additional concepts
                # in an explicit candidate question.
                icd10_code=None if _structured_query(query) else query.icd10_code,
                # Rehabilitation scoping is correct ONLY for exercise evidence.
                # Intersecting a medication-safety or guideline query with
                # "(rehabilitation OR physical therapy)" structurally empties it
                # (EV5 'enoxaparin celecoxib bleeding': 0 results with the
                # clause at every relaxation step, live 2026-08-30).
                restrict_to_rehab=(query.domain == "exercise" and not _structured_query(query)),
                **({"allow_widening": False} if _structured_query(query) else {}),
            )
            if relaxation and _audit is not None:
                # On the search's own audit row, so a pack built from the
                # topic-only query is attributable as such.
                try:
                    _audit.widening_applied = True
                    _audit.widening_reason = relaxation
                except Exception:  # noqa: BLE001 - a frozen test double
                    pass
            self._record_query_audit(
                query,
                kind="pubmed_search",
                memo_hit=shared_search,
                physical_request=False,  # counted once by the pubmed_dispatch ledger
                candidate_condition=cand,
                candidate_intervention=attempt_intervention,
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
            if articles:
                articles = [
                    a
                    for a in articles
                    if (
                        evidence_matches_query(a, query)
                        if _structured_query(query)
                        else evidence_title_matches_query(a, cand)
                    )
                ]
            if articles:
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
                f"for domain={query.domain} lookup_key={_make_lookup_key(query.condition, _intervention_for(query))}"
            )
        out: list[EvidenceArticle] = []
        for a in articles:
            # Skip anything the pipeline flagged as suppressed/excluded so only
            # usable evidence grounds the plan.
            if getattr(a, "suppressed", False):
                continue
            if is_retraction(getattr(a, "publication_types", ())):
                continue
            if getattr(a, "decay_status", "current") == "excluded":
                continue
            pmid = (getattr(a, "pmid", "") or "").strip()
            url = (getattr(a, "url", "") or "").strip()
            passage = str(getattr(a, "abstract", "") or "").strip()
            if not pmid or not url or not passage:
                # A PMID/title proves provenance, not the clinical claim.  Without
                # the actual abstract passage the verifier has nothing to compare
                # detailed dosage/progression/safety content against.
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

    @staticmethod
    def _chunks_to_articles(chunks: list[dict[str, Any]]) -> list[EvidenceArticle]:
        """Map guideline-vector chunks to EvidenceArticle. Only chunks carrying a
        real PMID + URL are usable for grounding (the hard PMID gate applies to
        every source); others are dropped."""
        out: list[EvidenceArticle] = []
        for c in chunks or []:
            if is_retraction(c.get("publication_types")):
                continue
            pmid = str(c.get("pmid", "") or "").strip()
            url = str(c.get("url", "") or "").strip()
            passage = str(c.get("content", "") or c.get("text", "") or "").strip()
            # AN ARTICLE THE MODEL MAY NOT CITE MUST NOT BE SHOWN TO IT.
            #
            # The other two sources already drop passage-less rows; this one
            # checked pmid and url only. A guideline chunk with empty content
            # therefore reached RETRIEVED_EVIDENCE, where the prompt enumerates
            # its PMID and instructs "using ONLY PMIDs listed in
            # RETRIEVED_EVIDENCE" - while claim_provenance_failure builds its
            # `allowed` set from articles WITH a passage. Two rules that cannot
            # both hold: the model obeys the instruction exactly, cites a listed
            # PMID, and the plan is destroyed as
            # CLAIM_EVIDENCE_BLOCKED:claim_provenance_unverified, which reads as
            # a fabricated citation.
            #
            # Live jobs e0f779f7 and 6e24aa25 (ru/uz, 2026-09-02) both died this
            # way, after authoring a complete plan.
            #
            # Nothing is lost by dropping it: a passage-less row carries no
            # evidence to verify against, which is exactly why the gate refuses
            # it. The presented set and the citable set are now the same set.
            if not pmid or not url or not passage:
                continue
            out.append(
                EvidenceArticle(
                    pmid=pmid,
                    title=str(c.get("pack_title", "") or c.get("title", "") or ""),
                    journal=str(c.get("source_org", "") or ""),
                    year=str(c.get("version_date", "") or ""),
                    url=url,
                    is_guideline=True,
                    source="guideline_vector",
                    passage=passage,
                    publication_types=tuple(c.get("publication_types") or ()),
                )
            )
        return out


def _cache_results_to_articles(results: list[dict[str, Any]]) -> list[EvidenceArticle]:
    """Map cached evidence rows (``evidence_cache.results_json`` — each a PubMed
    ``article.to_dict()``) to EvidenceArticle. Applies the SAME grounding filter as
    the live PubMed path: drop anything excluded by decay or missing a real
    PMID/URL, so a cache hit is exactly as trustworthy as a fresh fetch."""
    out: list[EvidenceArticle] = []
    for r in results or []:
        if not isinstance(r, dict):
            continue
        if is_retraction(r.get("publication_types")):
            continue
        if str(r.get("decay_status", "current") or "current") == "excluded":
            continue
        pmid = str(r.get("pmid", "") or "").strip()
        url = str(r.get("url", "") or "").strip()
        passage = str(r.get("abstract", "") or r.get("summary", "") or "").strip()
        if not pmid or not url or not passage:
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


def build_evidence_retriever(db: Any | None = None, *, write_through: bool = False) -> Any:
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
    # THE GUIDELINE VECTOR TIER IS NOT WIRED. Its OpenAI embeddings call goes to
    # the SDK directly (vector_evidence_search._get_embedding), outside the
    # provider chain and the usage ledger, and production's table is empty
    # ("[VectorSearch] No embedded chunks found in DB", 80 times in 14 days;
    # P2-T11 quieted that log but did not retire this tier or its endpoint).
    # ponytail: the tier's code stays for its five tests; delete it with them
    # when a task retires `app/api/endpoints/admin_vector_search.py` (the admin
    # vector endpoint this tier backs) -- no such task exists yet.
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
                with SessionLocal() as session:
                    return read_exact(session, identity)

            return await db_in_thread(read)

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
                    return get_cached_evidence(session, condition, intervention)

            cached = await db_in_thread(read)
            if not cached:
                return []
            return _cache_results_to_articles(cached.get("results") or [])

        if write_through:

            async def exact_cache_store(identity, articles, audit):
                from app.core.db_thread import db_in_thread
                from app.db.database import SessionLocal
                from app.services.exact_pubmed_cache import write_exact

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

                def _write() -> None:
                    session = SessionLocal()  # its own transaction; never the job's session
                    try:
                        store_evidence_rows(
                            session,
                            condition,
                            intervention,
                            _articles_to_cache_results(articles),
                            source="live",
                            store_text=False,
                        )
                    finally:
                        session.close()

                await db_in_thread(_write)

    return PubMedEvidenceRetriever(
        cache_lookup=cache_lookup,
        cache_store=cache_store,
        exact_cache_lookup=exact_cache_lookup,
        exact_cache_store=exact_cache_store,
        retraction_lookup=retraction_lookup,
    )
