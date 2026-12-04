"""
Unified PubMed Service - v3.0 Evidence Layer L3c
=================================================
Single source of truth for ALL PubMed interactions.
All consumers (llm_tools, cached_evidence_store, service_hub) use this service.

Features:
  - Async HTTP via httpx.AsyncClient (never blocks event loop)
  - Evidence grading from pubtype METADATA (not title strings)
  - Retraction inline filtering (checks evidence_retraction_log)
  - Population filtering (age group, pediatric/geriatric)
  - Evidence decay monitoring (>7yr warn, >12yr exclude)
  - Lower-evidence suppression (hide Grade C when A/B available)
  - Full SearchAuditRecord for every query

Evidence: NCBI E-utilities API, GRADE Handbook 2013,
  Cochrane Handbook Section 10.11, AGREE II guideline currency
"""

import logging
import time
import uuid
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from datetime import datetime
from typing import Dict, List, Optional, Tuple
from urllib.parse import urlsplit
from xml.etree import ElementTree

from app.core.db_thread import db_in_thread, db_in_thread_released

logger = logging.getLogger(__name__)

PUBMED_API = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils"
SERVICE_VERSION = "3.0.0"
_ABSTRACT_MAX_CHARS = 4000


def _log_failure(operation: str, exc: Exception) -> None:
    """Report technical failure identity without provider prose or request data."""
    import httpx

    endpoint = "unknown"
    status = None
    if isinstance(exc, httpx.HTTPError):
        try:
            name = exc.request.url.path.rsplit("/", 1)[-1]
            if name in {"esearch.fcgi", "esummary.fcgi", "efetch.fcgi"}:
                endpoint = name
        except RuntimeError:  # HTTP exceptions may not carry a request.
            pass
    if isinstance(exc, httpx.HTTPStatusError):
        status = exc.response.status_code
    logger.warning(
        "pubmed_failure operation=%s error_class=%s endpoint=%s status=%s",
        operation, type(exc).__name__, endpoint, status,
    )


# P1-2 FIX: NCBI E-utilities compliance params (required by NCBI usage policy)
# Without api_key: 3 req/s shared across the server IP → silent 429 failures
# With api_key: 10 req/s per key, NCBI TOS-compliant
def _ncbi_params(**extra) -> dict:
    """Build NCBI params with api_key/tool/email (P1-2 FIX)."""
    from app.core.config import settings

    base = {"db": "pubmed"}
    if settings.NCBI_API_KEY:
        base["api_key"] = settings.NCBI_API_KEY
    if settings.NCBI_TOOL:
        base["tool"] = settings.NCBI_TOOL
    if settings.NCBI_EMAIL:
        base["email"] = settings.NCBI_EMAIL
    base.update(extra)
    return base


# ── Transient-failure retry for NCBI E-utilities ────────────────────────────
# NCBI returns transient 429 (rate limit) / 5xx / connection timeouts. Retry
# ONLY transient conditions with backoff; 4xx and parse errors are NOT retried.
# What happens after the last attempt is the caller's: the plan-generation
# retriever records the source as unreachable and the job stops (it is NOT
# fail-open there), so giving up early costs the paid calls already made.
#
# A 429 IS A PACE, NOT AN OUTAGE. Without an API key NCBI allows 3 requests per
# second per IP, and staging, production and host-side evaluation share one IP
# while each paces itself against its own budget, so throttle bursts are normal
# under load (39 of 346 recorded requests, audit D, 2026-10-01). Three attempts
# inside ~3.5 s ended a search on a burst that would have lifted a few seconds
# later (evaluation run proof-policy-simple-uz died at 23.2 s after its paid
# assess call). A throttle is therefore waited out inside a time budget,
# honouring Retry-After; other transient statuses keep three attempts.
_NCBI_RETRY_ATTEMPTS = 3
_NCBI_RETRY_BASE_DELAY = 0.5  # seconds; delay = base * 2**attempt (monkeypatched to 0 in tests)
_NCBI_TRANSIENT_STATUS = frozenset({429, 500, 502, 503, 504})
_NCBI_THROTTLE_BUDGET_S = 12.0  # total wait spent on one request's 429s
_NCBI_THROTTLE_MAX_ATTEMPTS = 8
_NCBI_THROTTLE_BACKOFF_CAP_EXPONENT = 3  # backoff grows to base * 2**3 = 4 s, Retry-After may ask for more

_NCBI_HTTP_OBSERVATIONS: ContextVar[list | None] = ContextVar("ncbi_http_observations", default=None)


@contextmanager
def capture_ncbi_requests():
    """One outbound search's actual HTTP attempts; cache hits never enter here."""
    rows = []
    token = _NCBI_HTTP_OBSERVATIONS.set(rows)
    try:
        yield rows
    finally:
        _NCBI_HTTP_OBSERVATIONS.reset(token)


@contextmanager
def _ncbi_http_attempt(url, attempt):
    # No query strings, API keys, patient text, or provider error prose.
    row = {"request_id": uuid.uuid4().hex, "endpoint": urlsplit(str(url)).path.rsplit("/", 1)[-1],
           "attempt": attempt + 1, "outcome": "started"}
    rows = _NCBI_HTTP_OBSERVATIONS.get()
    if rows is not None:
        rows.append(row)
    started = time.monotonic()
    try:
        yield row
        row["outcome"] = "completed"
    except BaseException as exc:
        row.update(outcome="cancelled" if type(exc).__name__ == "CancelledError" else "failed",
                   error_class=type(exc).__name__)
        raise
    finally:
        row["duration_ms"] = round((time.monotonic() - started) * 1000, 3)


def _ncbi_retry_delay(response, attempt: int) -> float:
    """Provider Retry-After is a lower bound, not a replacement for backoff."""
    import math
    from email.utils import parsedate_to_datetime

    fallback = _NCBI_RETRY_BASE_DELAY * (2**attempt)
    raw = getattr(response, "headers", {}).get("retry-after")
    if not raw:
        return fallback
    try:
        delay = float(raw)
    except (TypeError, ValueError):
        try:
            delay = parsedate_to_datetime(raw).timestamp() - time.time()
        except (TypeError, ValueError, OverflowError):
            return fallback
    return max(fallback, delay) if math.isfinite(delay) else fallback


def _ncbi_next_wait(response, attempt: int, throttle_waited: float) -> float | None:
    """Seconds to wait before attempt `attempt + 1`, or None to stop and return `response`.

    One rule for the async and sync paths. A 429 is retried while the throttle
    budget lasts; any other transient status keeps `_NCBI_RETRY_ATTEMPTS`.
    """
    status = getattr(response, "status_code", None)
    if status == 429:
        delay = _ncbi_retry_delay(response, min(attempt, _NCBI_THROTTLE_BACKOFF_CAP_EXPONENT))
        if (
            attempt + 1 < _NCBI_THROTTLE_MAX_ATTEMPTS
            and throttle_waited + delay <= _NCBI_THROTTLE_BUDGET_S
        ):
            return delay
        return None
    if status in _NCBI_TRANSIENT_STATUS and attempt + 1 < _NCBI_RETRY_ATTEMPTS:
        return _ncbi_retry_delay(response, attempt)
    return None


def _ncbi_transient_exc_types():
    import httpx

    # Timeouts and connection/transport errors are transient; HTTPStatusError is
    # raised by the caller's raise_for_status(), handled via status check instead.
    return (httpx.TimeoutException, httpx.TransportError)


async def _aget_with_retry(client, url, *, params):
    """Async NCBI GET with retry on transient status/exception. Returns the
    final httpx.Response (caller still calls raise_for_status())."""
    import asyncio

    from app.services.rehab.ncbi_rate_limiter import get_ncbi_rate_limiter

    transient = _ncbi_transient_exc_types()
    attempt = 0
    throttle_waited = 0.0
    while True:
        try:
            # Respect NCBI's per-IP rate cap (3/s no key, 10/s with key) — every
            # request, including retries, draws from the shared budget.
            limiter = get_ncbi_rate_limiter()
            await limiter.acquire_async()
            with _ncbi_http_attempt(url, attempt) as observation:
                resp = await client.get(url, params=params)
                observation["http_status"] = resp.status_code
        except transient as e:
            if attempt + 1 >= _NCBI_RETRY_ATTEMPTS:
                raise
            logger.warning("ncbi_transient_exc attempt=%s err=%s", attempt, type(e).__name__)
            await asyncio.sleep(_NCBI_RETRY_BASE_DELAY * (2**attempt))
            attempt += 1
            continue
        wait = _ncbi_next_wait(resp, attempt, throttle_waited)
        if resp.status_code == 429:
            # The limit belongs to the shared IP/key, not just this query.
            # Publish even on the final attempt so peers stop dispatching.
            await limiter.defer_async(_ncbi_retry_delay(resp, min(attempt, _NCBI_THROTTLE_BACKOFF_CAP_EXPONENT)))
        if wait is None:
            return resp
        logger.warning("ncbi_transient_status status=%s attempt=%s", resp.status_code, attempt)
        await asyncio.sleep(wait)
        if resp.status_code == 429:
            throttle_waited += wait
        attempt += 1


def _get_with_retry(client, url, *, params):
    """Sync NCBI GET with retry on transient status/exception."""
    from app.services.rehab.ncbi_rate_limiter import get_ncbi_rate_limiter

    transient = _ncbi_transient_exc_types()
    attempt = 0
    throttle_waited = 0.0
    while True:
        try:
            # Shared NCBI rate budget (same limiter as the async path).
            limiter = get_ncbi_rate_limiter()
            limiter.acquire_sync()
            with _ncbi_http_attempt(url, attempt) as observation:
                resp = client.get(url, params=params)
                observation["http_status"] = resp.status_code
        except transient as e:
            if attempt + 1 >= _NCBI_RETRY_ATTEMPTS:
                raise
            logger.warning("ncbi_transient_exc attempt=%s err=%s", attempt, type(e).__name__)
            time.sleep(_NCBI_RETRY_BASE_DELAY * (2**attempt))
            attempt += 1
            continue
        wait = _ncbi_next_wait(resp, attempt, throttle_waited)
        if resp.status_code == 429:
            limiter.defer_sync(_ncbi_retry_delay(resp, min(attempt, _NCBI_THROTTLE_BACKOFF_CAP_EXPONENT)))
        if wait is None:
            return resp
        logger.warning("ncbi_transient_status status=%s attempt=%s", resp.status_code, attempt)
        time.sleep(wait)
        if resp.status_code == 429:
            throttle_waited += wait
        attempt += 1


# Publication type classification sets
SR_TYPES = {"Systematic Review", "Meta-Analysis"}
RCT_TYPES = {"Randomized Controlled Trial", "Controlled Clinical Trial"}
GUIDELINE_TYPES = {"Practice Guideline", "Guideline", "Consensus Development Conference"}
WEAK_TYPES = {"Case Reports", "Letter", "Editorial", "Comment", "News"}


# ============================================================================
# POPULATION FILTERING (P1-03 GAP-3)
# ============================================================================
# MeSH age-group terms for search query refinement
# Source: NLM MeSH Vocabulary (2024), NCBI Age Group Filters

_AGE_GROUP_MESH = {
    "neonate": {"mesh": "infant, newborn[MeSH]", "range": (0, 0.08)},
    "infant": {"mesh": "infant[MeSH]", "range": (0, 1)},
    "child": {"mesh": "child[MeSH]", "range": (2, 12)},
    "adolescent": {"mesh": "adolescent[MeSH]", "range": (13, 17)},
    "adult": {"mesh": "adult[MeSH]", "range": (18, 64)},
    "aged": {"mesh": "aged[MeSH]", "range": (65, 79)},
    "aged_80": {"mesh": "aged, 80 and over[MeSH]", "range": (80, 120)},
}

# Keywords indicating wrong-population articles (for post-retrieval filter)
_PEDIATRIC_KEYWORDS = {
    "pediatric",
    "paediatric",
    "children",
    "childhood",
    "neonatal",
    "neonates",
    "infant",
    "infants",
    "adolescent",
    "adolescents",
    "newborn",
    "congenital",
    "school-age",
    "toddler",
}
_GERIATRIC_KEYWORDS = {
    "geriatric",
    "elderly",
    "aged",
    "older adults",
    "nursing home",
    "centenarian",
    "nonagenarian",
    "octogenarian",
    "frail elderly",
    "dementia",
    "alzheimer",
}
_ANIMAL_KEYWORDS = {
    "rat",
    "rats",
    "mouse",
    "mice",
    "murine",
    "canine",
    "porcine",
    "bovine",
    "rabbit",
    "animal model",
    "in vitro",
    "cell culture",
}


def build_population_mesh_terms(patient_age: int) -> str:
    """
    Generate age-appropriate MeSH filter terms for PubMed query.

    Args:
        patient_age: Patient age in years

    Returns:
        MeSH term string to AND into query (e.g., "adult[MeSH]")
        Empty string if age is ambiguous or no filter needed.
    """
    if patient_age is None or patient_age < 0:
        return ""

    # Find matching age groups (may overlap at boundaries)
    matched = []
    for group_name, info in _AGE_GROUP_MESH.items():
        low, high = info["range"]
        if low <= patient_age <= high:
            matched.append(info["mesh"])

    if not matched:
        return ""

    # Return OR'd MeSH terms
    if len(matched) == 1:
        return matched[0]
    return "(" + " OR ".join(matched) + ")"


def filter_by_population(
    articles: list,
    patient_age: int = None,
) -> tuple:
    """
    Post-retrieval population relevance filter.
    Marks articles as population_relevant=False if they study a clearly
    different population than the patient.

    Rules:
      - Adult patient (18-64): flag pediatric-only and geriatric-only articles
      - Pediatric patient (<18): flag geriatric-only articles
      - Geriatric patient (65+): flag pediatric-only articles
      - All patients: flag animal/in-vitro studies that slipped past humans[MeSH]

    Does NOT remove articles — sets population_relevant=False and returns
    flagged PMIDs for audit trail. Caller decides whether to exclude.

    Returns:
        (articles, flagged_pmids) tuple
    """
    if not articles:
        return articles, []

    flagged = []

    for article in articles:
        title_lower = article.title.lower() if hasattr(article, "title") else ""

        # Animal study check (applies to all patients)
        if any(kw in title_lower for kw in _ANIMAL_KEYWORDS):
            article.population_relevant = False
            flagged.append(article.pmid)
            continue

        if patient_age is None:
            continue

        # Pediatric patient: flag geriatric studies
        if patient_age < 18:
            if any(kw in title_lower for kw in _GERIATRIC_KEYWORDS):
                # But don't flag if also has pediatric keywords (cross-age study)
                if not any(kw in title_lower for kw in _PEDIATRIC_KEYWORDS):
                    article.population_relevant = False
                    flagged.append(article.pmid)

        # Adult patient (18-64): flag pediatric-only and geriatric-only
        elif 18 <= patient_age <= 64:
            is_ped = any(kw in title_lower for kw in _PEDIATRIC_KEYWORDS)
            is_ger = any(kw in title_lower for kw in _GERIATRIC_KEYWORDS)
            # Flag if exclusively one population (not a cross-age study)
            if is_ped and not is_ger:
                article.population_relevant = False
                flagged.append(article.pmid)
            elif is_ger and not is_ped:
                # Geriatric studies can still be relevant for 55-64 range
                if patient_age < 55:
                    article.population_relevant = False
                    flagged.append(article.pmid)

        # Geriatric patient (65+): flag pediatric studies
        elif patient_age >= 65:
            if any(kw in title_lower for kw in _PEDIATRIC_KEYWORDS):
                if not any(kw in title_lower for kw in _GERIATRIC_KEYWORDS):
                    article.population_relevant = False
                    flagged.append(article.pmid)

    if flagged:
        logger.info(
            f"[PopulationFilter] Flagged {len(flagged)} articles as "
            f"population-irrelevant for age={patient_age}: {flagged}"
        )

    return articles, flagged


@dataclass
class ArticleResult:
    pmid: str
    title: str
    authors: List[str]
    journal: str
    year: str
    url: str
    # The actual evidence passage.  ESummary contains metadata only; this is
    # populated from EFetch and is the text the downstream claim verifier sees.
    abstract: str = ""
    publication_types: List[str] = field(default_factory=list)
    is_systematic_review: bool = False
    is_rct: bool = False
    is_meta_analysis: bool = False
    is_guideline: bool = False
    is_decayed: bool = False
    decay_status: str = "current"  # current, warn, downgraded, excluded
    population_relevant: bool = True
    suppressed: bool = False

    def to_dict(self) -> dict:
        return {
            "pmid": self.pmid,
            "title": self.title,
            "authors": self.authors,
            "journal": self.journal,
            "year": self.year,
            "url": self.url,
            "abstract": self.abstract,
            "publication_types": self.publication_types,
            "is_systematic_review": self.is_systematic_review,
            "is_rct": self.is_rct,
            "is_meta_analysis": self.is_meta_analysis,
            "is_guideline": self.is_guideline,
            "is_decayed": self.is_decayed,
            "decay_status": self.decay_status,
        }


@dataclass
class EvidenceGrade:
    level: str  # A, B, C, U
    confidence: str  # Strong, Moderate, Limited, Insufficient
    sr_count: int = 0
    rct_count: int = 0
    meta_analysis_count: int = 0
    guideline_count: int = 0
    unknown_type_count: int = 0
    decayed_count: int = 0
    suppressed_count: int = 0
    grading_method: str = "pubtype_metadata"


@dataclass
class SearchAuditRecord:
    condition: str
    intervention: str
    full_query_string: str
    pmids_returned: List[str] = field(default_factory=list)
    pmids_retracted_filtered: List[str] = field(default_factory=list)
    pmids_decayed: List[str] = field(default_factory=list)
    pmids_final: List[str] = field(default_factory=list)
    pmids_suppressed: List[str] = field(default_factory=list)
    pmids_population_filtered: List[str] = field(default_factory=list)  # P1-03
    population_mesh_applied: str = ""  # P1-03
    evidence_grade: Optional[EvidenceGrade] = None
    widening_applied: bool = False
    widening_reason: str = ""
    search_duration_ms: float = 0.0
    source: str = "none"
    mesh_query_used: bool = False
    mesh_icd10_code: str = ""
    mesh_term_matched: str = ""
    service_version: str = SERVICE_VERSION


def _classify_article(article_data: dict, pmid: str) -> ArticleResult:
    """Classify a PubMed article using publication_types metadata (NOT title)."""
    pub_types_raw = article_data.get("pubtype", [])
    if isinstance(pub_types_raw, str):
        pub_types_raw = [pub_types_raw]
    pub_types = set(pub_types_raw)

    is_sr = bool(pub_types & SR_TYPES)
    is_rct = bool(pub_types & RCT_TYPES)
    is_meta = "Meta-Analysis" in pub_types
    is_guideline = bool(pub_types & GUIDELINE_TYPES)

    year_str = article_data.get("pubdate", "")[:4]

    return ArticleResult(
        pmid=pmid,
        title=article_data.get("title", ""),
        authors=[
            a.get("name", "")
            for a in (article_data.get("authors", []) or [])[:5]
            if isinstance(a, dict)
        ],
        journal=article_data.get("source", ""),
        year=year_str,
        url=f"https://pubmed.ncbi.nlm.nih.gov/{pmid}/",
        publication_types=list(pub_types),
        is_systematic_review=is_sr,
        is_rct=is_rct,
        is_meta_analysis=is_meta,
        is_guideline=is_guideline,
    )


def _abstracts_from_pubmed_xml(xml_text: str) -> Dict[str, str]:
    """Return PMID -> bounded abstract text from one PubMed EFetch response.

    Abstracts may contain multiple labelled sections and inline XML markup.  We
    preserve section labels and all descendant text, normalize whitespace, and
    cap each passage so a pathological record cannot dominate the plan prompt.
    Invalid XML is a source failure, not an empty-evidence answer.
    """

    root = ElementTree.fromstring(xml_text)
    out: Dict[str, str] = {}
    for article in root.findall(".//PubmedArticle"):
        pmid_node = article.find(".//MedlineCitation/PMID")
        pmid = ""
        if pmid_node is not None:
            pmid = (pmid_node.text or pmid_node.get("Value") or "").strip()
        if not pmid:
            citation = article.find(".//MedlineCitation")
            pmid = (citation.get("PMID", "") if citation is not None else "").strip()
        if not pmid:
            continue
        sections: List[str] = []
        for node in article.findall(".//Article/Abstract/AbstractText"):
            body = " ".join("".join(node.itertext()).split())
            if not body:
                continue
            label = " ".join((node.get("Label") or "").split())
            sections.append(f"{label}: {body}" if label else body)
        passage = " ".join(sections).strip()
        if passage:
            out[pmid] = passage[:_ABSTRACT_MAX_CHARS]
    return out


def grade_evidence(articles: List[ArticleResult]) -> EvidenceGrade:
    """Grade evidence using publication type metadata (GRADE methodology).

    A = 2+ systematic reviews/meta-analyses
    B = 1 SR/MA or 3+ RCTs
    C = 1-2 RCTs or guidelines only
    U = No SR/RCT/MA found
    """
    sr_count = sum(1 for a in articles if a.is_systematic_review or a.is_meta_analysis)
    rct_count = sum(1 for a in articles if a.is_rct)
    ma_count = sum(1 for a in articles if a.is_meta_analysis)
    gl_count = sum(1 for a in articles if a.is_guideline)
    decayed = sum(1 for a in articles if a.is_decayed)

    if sr_count >= 2:
        level, confidence = "A", "Strong"
    elif sr_count >= 1 or rct_count >= 3:
        level, confidence = "B", "Moderate"
    elif rct_count >= 1 or gl_count >= 1:
        level, confidence = "C", "Limited"
    else:
        level, confidence = "U", "Insufficient"

    return EvidenceGrade(
        level=level,
        confidence=confidence,
        sr_count=sr_count,
        rct_count=rct_count,
        meta_analysis_count=ma_count,
        guideline_count=gl_count,
        decayed_count=decayed,
    )


def check_evidence_decay(article: ArticleResult, current_year: int = None) -> ArticleResult:
    """Apply evidence decay rules. Modifies article in place."""
    if current_year is None:
        current_year = datetime.now().year

    try:
        pub_year = int(article.year[:4]) if article.year else current_year
    except (ValueError, TypeError):
        pub_year = current_year

    age = current_year - pub_year

    if article.is_systematic_review or article.is_meta_analysis:
        if age >= 12:
            article.decay_status = "excluded"
            article.is_decayed = True
        elif age >= 7:
            article.decay_status = "downgraded"
            article.is_decayed = True
        elif age >= 5:
            article.decay_status = "warn"
    elif article.is_rct:
        if age >= 15:
            article.decay_status = "excluded"
            article.is_decayed = True
        elif age >= 10:
            article.decay_status = "downgraded"
            article.is_decayed = True
        elif age >= 7:
            article.decay_status = "warn"
    else:
        if age >= 8:
            article.decay_status = "excluded"
            article.is_decayed = True
        elif age >= 5:
            article.decay_status = "downgraded"
            article.is_decayed = True

    return article


def filter_retracted(db, articles: List[ArticleResult]) -> Tuple[List[ArticleResult], List[str]]:
    """Apply source metadata even when the optional database is unavailable."""
    from app.services.rehab.retraction_metadata import is_retraction

    retracted_pmids = [a.pmid for a in articles if is_retraction(a.publication_types)]
    metadata_retracted = set(retracted_pmids)
    articles = [a for a in articles if a.pmid not in metadata_retracted]
    if not db:
        return articles, retracted_pmids

    try:
        from app.models.evidence_retraction_log import EvidenceRetractionLog

        retracted_records = (
            db.query(EvidenceRetractionLog.pmid)
            .filter(EvidenceRetractionLog.status.in_(["SUSPENDED", "REVIEWED_REPLACED"]))
            .all()
        )
        retracted_set = {str(r.pmid) for r in retracted_records}

        if retracted_set:
            filtered = []
            for a in articles:
                if a.pmid in retracted_set:
                    retracted_pmids.append(a.pmid)
                    logger.warning(f"[PubMedService] RETRACTED PMID filtered: {a.pmid}")
                else:
                    filtered.append(a)
            return filtered, retracted_pmids
    except Exception as e:
        # P6-FIX: rollback on retraction check failure.
        # Without rollback, failed DB query poisons the session →
        # exercise pool FAILS → 8 tool rounds → 300s timeout.
        _log_failure("retraction_check", e)
        if db:
            try:
                db.rollback()
            except Exception:
                pass

    return articles, retracted_pmids


def suppress_lower_evidence(
    articles: List[ArticleResult], grade: EvidenceGrade
) -> Tuple[List[ArticleResult], List[str]]:
    """When Grade A/B available, suppress Grade C articles from prompt."""
    suppressed_pmids = []
    if grade.level not in ("A", "B"):
        return articles, suppressed_pmids

    kept = []
    for a in articles:
        if a.is_systematic_review or a.is_rct or a.is_meta_analysis or a.is_guideline:
            kept.append(a)
        else:
            a.suppressed = True
            suppressed_pmids.append(a.pmid)

    return kept, suppressed_pmids


def build_free_text_query(
    condition, intervention, *, restrict_to_rehab, current_year, date_window_years, widened=False
):
    """Shared exact query construction for live searches and cache audit replay."""
    min_year = current_year - (15 if widened else date_window_years)
    scope = (
        (
            "(rehabilitation OR physical therapy OR exercise) AND "
            if widened
            else "(rehabilitation OR physical therapy) AND "
        )
        if restrict_to_rehab
        else ""
    )
    intervention_clause = f"({intervention}) AND " if intervention else ""
    publication_filter = (
        ""
        if widened
        else (
            "(systematic review[pt] OR randomized controlled trial[pt] OR meta-analysis[pt] "
            "OR practice guideline[pt] OR guideline[pt]) AND "
        )
    )
    return (
        f"({condition}) AND {intervention_clause}{scope}{publication_filter}"
        f"humans[MeSH] AND {min_year}:{current_year}[dp]"
    )


class PubMedService:
    """Unified async PubMed service for all evidence retrieval."""

    def __init__(self, db=None):
        self.db = db

    async def search(
        self,
        condition: str,
        intervention: str = "rehabilitation",
        max_results: int = 10,
        date_window_years: int = 10,
        allow_widening: bool = True,
        apply_decay: bool = True,
        apply_retraction_filter: bool = True,
        apply_suppression: bool = True,
        icd10_code: str = None,
        restrict_to_rehab: bool = True,
    ) -> Tuple[List[ArticleResult], SearchAuditRecord]:
        """Search PubMed with full v3.1 pipeline.

        v3.1: When icd10_code provided, uses MeSH-qualified query.
        Falls back to free-text if no MeSH mapping exists.

        Returns (articles, audit_record) tuple.
        """
        import httpx

        start_time = time.time()
        condition = (condition or "").strip()
        # An empty intervention used to be rewritten to "rehabilitation" here,
        # three steps before the query was assembled. A caller that explicitly
        # passed intervention="" to get an unrestricted search still had
        # `AND (rehabilitation)` welded into its query, and the audit record
        # said so while every other signal looked fine. Default only when the
        # caller is actually asking for the rehabilitation scope.
        intervention = (intervention or ("rehabilitation" if restrict_to_rehab else "")).strip()

        if not condition:
            audit = SearchAuditRecord(
                condition="",
                intervention=intervention,
                full_query_string="",
                source="invalid_input",
            )
            return [], audit

        # Build query: MeSH-qualified when ICD-10 available, free-text fallback
        current_year = datetime.now().year
        min_year = current_year - date_window_years
        mesh_query_used = False
        mesh_term_matched = ""

        query = None
        if icd10_code and self.db:
            try:
                from app.services.rehab.mesh_ontology_mapper import MeshOntologyMapper

                def _mesh_lookup():
                    _mapper = MeshOntologyMapper(self.db)
                    _mesh_q = _mapper.build_enhanced_query(
                        icd10_code=icd10_code,
                        intervention=intervention,
                        include_pubtype_filter=True,
                        include_humans_filter=True,
                        date_min_year=min_year,
                        date_max_year=current_year,
                    )
                    return _mesh_q, _mesh_q and _mapper.get_mesh_terms(icd10_code)

                # The session's queries run in the threadpool, and the hop ends
                # its transaction before the NCBI requests below: scheduled jobs
                # await this on the application's event loop (P2-T18). The two
                # callers that pass a session (journal feed, EB ingestion) have
                # nothing pending in it here.
                _mesh_q, _terms = await db_in_thread_released(self.db, _mesh_lookup)
                if _mesh_q:
                    query = _mesh_q
                    mesh_query_used = True
                    mesh_term_matched = _terms[0]["mesh_term"] if _terms else ""
                    logger.info(
                        f"[PubMedService] MeSH query for {icd10_code} ({mesh_term_matched})"
                    )
            except Exception as _me:
                # P6b-FIX: rollback on MeSH lookup failure.
                _log_failure("async_mesh_lookup", _me)
                if self.db:
                    try:
                        await db_in_thread(self.db.rollback)
                    except Exception:
                        pass

        if not query:
            # `restrict_to_rehab` keeps the rehabilitation clause for the
            # rehabilitation product (patient plan generation, EB ingestion) —
            # its default preserves the previous behaviour exactly.
            #
            # A DOCTOR's evidence feed must switch it off. With it on, the
            # caller's condition is intersected with rehab a third time (the
            # worker already adds it to `condition` and `intervention`), so a
            # cardiologist's query resolved to cardiac REHABILITATION only and
            # general cardiology / cardiac surgery could never appear.
            query = build_free_text_query(
                condition,
                intervention,
                restrict_to_rehab=restrict_to_rehab,
                current_year=current_year,
                date_window_years=date_window_years,
            )

        audit = SearchAuditRecord(
            condition=condition,
            intervention=intervention,
            full_query_string=query,
            mesh_query_used=mesh_query_used,
            mesh_icd10_code=icd10_code or "",
            mesh_term_matched=mesh_term_matched,
        )

        articles = []

        try:
            timeout = httpx.Timeout(connect=10.0, read=15.0, write=10.0, pool=10.0)
            async with httpx.AsyncClient(timeout=timeout) as client:
                # Step 1: esearch
                search_resp = await _aget_with_retry(
                    client,
                    f"{PUBMED_API}/esearch.fcgi",
                    params=_ncbi_params(
                        term=query, retmax=max_results, sort="relevance", retmode="json"
                    ),
                )
                search_resp.raise_for_status()
                data = search_resp.json()
                pmids = data.get("esearchresult", {}).get("idlist", [])
                audit.pmids_returned = list(pmids)

                if not pmids and allow_widening:
                    # Widen: remove date filter, increase window.
                    #
                    # This path carried its OWN hardcoded rehabilitation clause,
                    # so widening silently re-imposed the very restriction the
                    # caller switched off — a doctor feed that found nothing in
                    # 5 years would come back rehab-only from 15. It also
                    # interpolated `({intervention})` unconditionally, which
                    # emits a malformed `AND ()` when there is no intervention.
                    # Both are now conditional, exactly as in the primary query.
                    wider_query = build_free_text_query(
                        condition,
                        intervention,
                        restrict_to_rehab=restrict_to_rehab,
                        current_year=current_year,
                        date_window_years=date_window_years,
                        widened=True,
                    )
                    search_resp = await _aget_with_retry(
                        client,
                        f"{PUBMED_API}/esearch.fcgi",
                        params=_ncbi_params(
                            term=wider_query, retmax=max_results, sort="relevance", retmode="json"
                        ),
                    )
                    search_resp.raise_for_status()
                    data = search_resp.json()
                    pmids = data.get("esearchresult", {}).get("idlist", [])
                    audit.pmids_returned = list(pmids)
                    audit.widening_applied = True
                    audit.widening_reason = (
                        f"No results in {date_window_years}yr window, widened to 15yr"
                    )
                    audit.full_query_string = wider_query

                if pmids:
                    # Step 2: esummary with pubtype metadata
                    summary_resp = await _aget_with_retry(
                        client,
                        f"{PUBMED_API}/esummary.fcgi",
                        params=_ncbi_params(id=",".join(pmids), retmode="json"),
                    )
                    summary_resp.raise_for_status()
                    summaries = summary_resp.json().get("result", {})

                    # ESummary is bibliographic metadata only.  Clinical claim
                    # verification needs the source passage itself, so fetch the
                    # abstracts for the same PMID batch before constructing any
                    # usable articles.  If EFetch fails, the outer source error
                    # path returns no articles rather than silently grading titles
                    # as evidence.
                    abstract_resp = await _aget_with_retry(
                        client,
                        f"{PUBMED_API}/efetch.fcgi",
                        params=_ncbi_params(id=",".join(pmids), retmode="xml"),
                    )
                    abstract_resp.raise_for_status()
                    abstracts = _abstracts_from_pubmed_xml(abstract_resp.text)

                    for pmid in pmids:
                        if pmid in summaries:
                            article = _classify_article(summaries[pmid], pmid)
                            article.abstract = abstracts.get(pmid, "")
                            articles.append(article)

                    audit.source = "pubmed_live"
                else:
                    audit.source = "pubmed_live_empty"

        except Exception as e:
            _log_failure("async_search", e)
            audit.source = "pubmed_error"

        # Apply retraction filter
        if apply_retraction_filter and articles:
            if self.db:
                checked = articles
                articles, retracted = await db_in_thread_released(
                    self.db, lambda: filter_retracted(self.db, checked)
                )
            else:
                articles, retracted = filter_retracted(None, articles)
            audit.pmids_retracted_filtered = retracted

        # Apply decay check
        if apply_decay and articles:
            for a in articles:
                check_evidence_decay(a)
            audit.pmids_decayed = [a.pmid for a in articles if a.is_decayed]
            # Remove excluded (>12yr) articles
            articles = [a for a in articles if a.decay_status != "excluded"]

        # Grade evidence BEFORE suppression
        grade = grade_evidence(articles)

        # Apply lower-evidence suppression
        if apply_suppression and articles:
            articles, suppressed = suppress_lower_evidence(articles, grade)
            audit.pmids_suppressed = suppressed
            grade.suppressed_count = len(suppressed)

        audit.evidence_grade = grade
        audit.pmids_final = [a.pmid for a in articles]
        audit.search_duration_ms = round((time.time() - start_time) * 1000, 1)

        logger.info(
            f"[PubMedService] {condition[:40]}: "
            f"{len(audit.pmids_returned)} found, "
            f"{len(audit.pmids_retracted_filtered)} retracted, "
            f"{len(audit.pmids_decayed)} decayed, "
            f"{len(audit.pmids_final)} final, "
            f"grade={grade.level}/{grade.confidence}, "
            f"{audit.search_duration_ms}ms"
        )

        return articles, audit


# Synchronous wrapper for tool handler compatibility
def search_pubmed_sync(
    db,
    condition: str,
    intervention: str = "rehabilitation",
    max_results: int = 10,
    icd10_code: str = None,
    patient_age: int = None,
) -> Tuple[List[Dict], str, str, str]:
    """
    Synchronous PubMed search for use in tool handler context.
    Returns (results_list, source, evidence_level, evidence_confidence).

    v3.1: When icd10_code provided, uses MeSH-qualified query.
    """
    import httpx

    condition = (condition or "").strip()
    intervention = (intervention or "rehabilitation").strip()

    if not condition:
        return [], "invalid_input", "U", "Insufficient"

    current_year = datetime.now().year
    min_year = current_year - 10

    # v3.1: Try MeSH-qualified query first
    query = None
    if icd10_code and db:
        try:
            from app.services.rehab.mesh_ontology_mapper import MeshOntologyMapper

            _mapper = MeshOntologyMapper(db)
            _mesh_q = _mapper.build_enhanced_query(
                icd10_code=icd10_code,
                intervention=intervention,
                include_pubtype_filter=True,
                include_humans_filter=True,
                date_min_year=min_year,
                date_max_year=current_year,
            )
            if _mesh_q:
                query = _mesh_q
                logger.info(f"[PubMedSync] MeSH query for {icd10_code}")
        except Exception as _me:
            _log_failure("sync_mesh_lookup", _me)

    if not query:
        # P1-03: Build population-specific MeSH filter
        _pop_mesh = ""
        if patient_age is not None:
            _pop_mesh = build_population_mesh_terms(patient_age)

        _pop_clause = f" AND {_pop_mesh}" if _pop_mesh else ""
        query = (
            f"({condition}) AND ({intervention}) AND "
            f"(rehabilitation OR physical therapy) AND "
            f"(systematic review[pt] OR randomized controlled trial[pt] OR meta-analysis[pt]) AND "
            f"humans[MeSH]{_pop_clause} AND {min_year}:{current_year}[dp]"
        )

    articles = []
    source = "none"

    try:
        timeout = httpx.Timeout(connect=10.0, read=15.0, write=10.0, pool=10.0)
        with httpx.Client(timeout=timeout) as client:
            search_resp = _get_with_retry(
                client,
                f"{PUBMED_API}/esearch.fcgi",
                params=_ncbi_params(
                    term=query, retmax=max_results, sort="relevance", retmode="json"
                ),
            )
            search_resp.raise_for_status()
            pmids = search_resp.json().get("esearchresult", {}).get("idlist", [])

            if pmids:
                summary_resp = _get_with_retry(
                    client,
                    f"{PUBMED_API}/esummary.fcgi",
                    params=_ncbi_params(id=",".join(pmids), retmode="json"),
                )
                summary_resp.raise_for_status()
                summaries = summary_resp.json().get("result", {})

                abstract_resp = _get_with_retry(
                    client,
                    f"{PUBMED_API}/efetch.fcgi",
                    params=_ncbi_params(id=",".join(pmids), retmode="xml"),
                )
                abstract_resp.raise_for_status()
                abstracts = _abstracts_from_pubmed_xml(abstract_resp.text)

                for pmid in pmids:
                    if pmid in summaries:
                        article = _classify_article(summaries[pmid], pmid)
                        article.abstract = abstracts.get(pmid, "")
                        check_evidence_decay(article)
                        if article.decay_status != "excluded":
                            articles.append(article)

                source = "pubmed_live"
            else:
                source = "pubmed_live_empty"

    except httpx.TimeoutException as e:
        source = "pubmed_timeout"
        _log_failure("sync_search", e)
    except Exception as e:
        source = "pubmed_error"
        _log_failure("sync_search", e)

    # Filter retracted
    if db and articles:
        articles, _ = filter_retracted(db, articles)

    # P1-03: Population filter
    if articles and patient_age is not None:
        articles, _pop_flagged = filter_by_population(articles, patient_age)
        articles = [
            a
            for a in articles
            if a.population_relevant or a.is_systematic_review or a.is_meta_analysis
        ]

    # Grade
    grade = grade_evidence(articles)

    # Convert to dict format for tool handler
    results = [a.to_dict() for a in articles]

    return results, source, grade.level, grade.confidence
