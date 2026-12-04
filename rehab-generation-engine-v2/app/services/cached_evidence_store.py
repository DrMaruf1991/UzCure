"""
Cached Evidence Store — Offline-First Evidence Retrieval
=========================================================
Replaces live PubMed API calls during plan generation with DB lookups.

Architecture:
    BEFORE: Engine -> PubMed API (5-15s, fragile) -> prompt
    AFTER:  Engine -> evidence_cache table (0ms, reliable) -> prompt
            Background job -> PubMed API -> evidence_cache (weekly refresh)

The engine reads pre-computed prompt_text from the evidence_cache table
when available; rows are written for the questions the engine actually asked.
Live PubMed fallback occurs when cache misses. There is no hardcoded list of
conditions to pre-seed: the `bulk_ingest_common_conditions` table of 30
(disease, intervention) pairs is deleted (SPEC-X9, owner spec 2026-10-04).

Same interface as EvidenceSearchService for drop-in replacement. Cached rows
retain their own source metadata; this module does not claim generic evidence.
"""

from copy import deepcopy
import hashlib
import logging
import threading
from datetime import datetime, timedelta, timezone
from typing import Dict, Any, Optional

from sqlalchemy.orm import Session
from sqlalchemy.sql import func
from cachetools import TTLCache

from app.core.db_thread import db_in_thread
from app.features.plan_generation.infrastructure.source_permission_repo import PermissionAuthorityError

logger = logging.getLogger(__name__)


def _cache_row_is_fresh(refreshed_at: Any, max_age_days: int) -> bool:
    """Staleness gate for a cached evidence row.

    The weekly ingest job refreshes rows; if it stalls, a row keeps being served
    as CURRENT indefinitely (decay/retraction facts frozen at ingest time). Reject
    rows older than max_age_days so a stalled ingest surfaces as a cache miss (the
    live sources then refresh it) rather than as silently stale grounding.

    Missing or invalid freshness metadata fails closed because the row cannot
    be proven current. A non-positive configured maximum age also fails closed.
    """
    if refreshed_at is None or max_age_days <= 0:
        return False
    dt = refreshed_at
    if isinstance(dt, str):
        try:
            dt = datetime.fromisoformat(dt)
        except ValueError:
            return False
    if not isinstance(dt, datetime):
        return False
    if getattr(dt, "tzinfo", None) is None:
        dt = dt.replace(tzinfo=timezone.utc)
    age = datetime.now(timezone.utc) - dt
    return timedelta(0) <= age <= timedelta(days=max_age_days)


# L1 in-memory cache: avoids DB hit for repeated queries within same worker
_l1_cache: TTLCache = TTLCache(maxsize=300, ttl=1800)  # 30min
# TTLCache is not thread-safe, and generation reads it from up to three
# `db_in_thread` workers at once. Every access holds this lock, and a read is
# one `get`: a membership test followed by `[key]` raised a raw KeyError when
# the entry expired in between, and that error stopped the job (C5-3).
_l1_lock = threading.Lock()
_stats = {"l1_hits": 0, "l1_misses": 0, "db_hits": 0, "db_misses": 0}


# ============================================================================
# KEY GENERATION
# ============================================================================


def _make_lookup_key(condition: str, intervention: str) -> str:
    """Stable key: sha256 of case- and whitespace-normalized condition + intervention.

    Word ORDER is kept. Sorting the words made "left knee ... right hip" and
    "right knee ... left hip" one key, so one question was answered with the
    other's evidence (C5-5).
    """
    c = " ".join(condition.lower().split())
    i = " ".join(intervention.lower().split())
    return hashlib.sha256(f"{c}|{i}".encode()).hexdigest()[:32]


# ============================================================================
# FAST RETRIEVAL (used during plan generation — 0ms)
# ============================================================================


def get_cached_evidence(
    db: Session,
    condition: str,
    intervention: str = "rehabilitation",
    *,
    permission_use=None,
) -> Optional[Dict[str, Any]]:
    """Get pre-cached evidence for a condition+intervention pair.

    Returns None only for a measured miss or stale row. Read failures raise.
    This is the HOT PATH replacement for live PubMed calls.
    """
    global _stats
    from app.features.plan_generation.infrastructure.retrieval_permissions import require_source_use

    authority = require_source_use(permission_use)

    key = _make_lookup_key(condition, intervention)

    # L1: in-memory
    with _l1_lock:
        try:
            l1 = _l1_cache.get(key)
        except KeyError:  # an entry that expired during the lookup is a miss
            l1 = None
    if l1 is not None:
        # The same age gate as the database row (N7): an entry cached just inside
        # the maximum age must not be served from memory after it has passed.
        from app.core.config import settings as _settings

        if _cache_row_is_fresh(l1.get("refreshed_at"), getattr(_settings, "EVIDENCE_CACHE_MAX_AGE_DAYS", 30)):
            # A process-local TTL is not revocation authority. Another worker
            # may deactivate or refresh this row; validate only its identity
            # metadata before reusing the larger cached source body.
            from app.models.evidence_cache import EvidenceCache
            try:
                current = db.query(EvidenceCache.refreshed_at, EvidenceCache.service_version).filter(
                    EvidenceCache.lookup_key == key, EvidenceCache.is_active.is_(True),
                ).first()
            except Exception as exc:
                raise RuntimeError("Evidence cache database read unavailable") from exc
            if current is None:
                with _l1_lock:
                    _l1_cache.pop(key, None)
                _stats["db_misses"] += 1
                return None
            if (str(current.refreshed_at) == l1.get("refreshed_at")
                    and current.service_version == l1.get("service_version")
                    and _cache_row_is_fresh(current.refreshed_at, getattr(_settings, "EVIDENCE_CACHE_MAX_AGE_DAYS", 30))):
                admitted = authority.check_evidence(l1.get("results") or [])
                _stats["l1_hits"] += 1
                return {**deepcopy(l1), "results": deepcopy(admitted)}
        with _l1_lock:
            _l1_cache.pop(key, None)

    _stats["l1_misses"] += 1

    # L2: DB
    try:
        from app.models.evidence_cache import EvidenceCache
        # A failed read is not a cache miss. Schema drift and database outages
        # propagate to the caller's technical gate without a second SQL path.
        row = (
            db.query(EvidenceCache)
            .populate_existing()
            .filter(
                EvidenceCache.lookup_key == key,
                EvidenceCache.is_active.is_(True),
            )
            .first()
        )

        if row:
            # Staleness gate: a stalled weekly ingest must not serve rows as
            # current forever. An over-age row is treated as a miss so the live
            # sources refresh it.
            from app.core.config import settings as _settings

            _max_age = getattr(_settings, "EVIDENCE_CACHE_MAX_AGE_DAYS", 30)
            if not _cache_row_is_fresh(getattr(row, "refreshed_at", None), _max_age):
                logger.warning(
                    "[EvidenceCache] STALE row for key=%s (refreshed_at=%s, max_age=%dd) "
                    "— treating as miss so live sources refresh it.",
                    key,
                    getattr(row, "refreshed_at", None),
                    _max_age,
                )
                _stats["db_misses"] += 1
                return None
            result = {
                "condition": row.condition,
                "intervention": row.intervention,
                "evidence_level": row.evidence_level,
                "evidence_confidence": row.evidence_confidence,
                "result_count": row.result_count,
                "prompt_text": row.prompt_text or "",
                "results": row.results_json or [],
                "source": row.source,
                "service_version": row.service_version,
                "refreshed_at": str(row.refreshed_at) if row.refreshed_at else None,
            }
            # The L1 copy keeps the row as stored; every read admits afresh.
            admitted = authority.check_evidence(result["results"])
            with _l1_lock:
                _l1_cache[key] = deepcopy(result)
            _stats["db_hits"] += 1
            return {**deepcopy(result), "results": deepcopy(admitted)}

        _stats["db_misses"] += 1
        return None

    except PermissionAuthorityError:
        raise
    except Exception as e:
        logger.warning("[EvidenceCache] DB lookup failed key=%s reason=%s", key, type(e).__name__)
        raise RuntimeError("Evidence cache database read unavailable") from e


def get_cached_prompt_text(
    db: Session,
    condition: str,
    phase: str = "",
) -> str:
    """Get pre-formatted prompt text for engine injection.

    Direct replacement for _get_pubmed_context() in claude_rehab_engine.py.
    Returns empty string if not cached (engine continues without — safe).
    """
    intervention = f"{phase} rehabilitation" if phase else "rehabilitation"
    cached = get_cached_evidence(db, condition, intervention)

    if cached and cached.get("prompt_text"):
        return cached["prompt_text"]

    # Try broader search without phase
    if phase:
        cached = get_cached_evidence(db, condition, "rehabilitation")
        if cached and cached.get("prompt_text"):
            return cached["prompt_text"]

    return ""


# ============================================================================
# INGESTION (background job — runs weekly, NOT during plan generation)
# ============================================================================

# `SearchAuditRecord.source` values that mean "the question was never asked",
# as opposed to "asked, and the answer was nothing". PubMedService.search never
# raises: an outage, a timeout and a 429 that outlives its retries all come back
# as ([], audit) with one of these markers. Anything that stores a result must
# branch on them, or it records a network fault as a clinical fact.
PUBMED_FAILURE_SOURCES = frozenset({"pubmed_error", "pubmed_timeout", "invalid_input", "egress_refused"})

# THE SCOPE IS NOT PART OF THE KEY. `_make_lookup_key` hashes condition +
# intervention only, while `PubMedService.search` welds
# `(rehabilitation OR physical therapy) AND` onto the query whenever
# `restrict_to_rehab` is true; a writer that uses another scope than the reader
# stores the answer to a different question on the reader's key. The
# plan-generation reader searches EVERY question unscoped
# (`evidence_retriever._search_pubmed`: `restrict_to_rehab=False`), so the writer
# below defaults to unscoped too. There is no per-intervention scope list: the
# four-term `_UNSCOPED_INTERVENTIONS` table that used to choose the scope is a
# clinical-domain table the owner spec forbids, and it had become wrong once the
# reader stopped scoping (SPEC-X10). Migration v1101, which retired rows written
# under the old scope, states its own frozen terms.


def store_evidence_rows(
    db: Session,
    condition: str,
    intervention: str,
    results: list,
    *,
    source: str = "pubmed",
    store_text: bool = True,
) -> Dict[str, Any]:
    """Upsert one already-retrieved evidence set under the canonical lookup key.

    Split out of `ingest_from_pubmed` so the offline seeder can store what the
    RETRIEVER's own live path returned, rather than re-deriving the query and
    getting a different one. `results` are PubMed ``article.to_dict()`` shapes;
    `_cache_results_to_articles` in the retriever reads them back and requires
    pmid, url and abstract, so anything missing those is dead weight in the row.

    Callers must have proven the search succeeded. This function cannot tell an
    empty answer from a failed one, which is exactly the confusion that filled
    the local cache with 0-result rows written from HTTP 429s.
    """
    from app.models.evidence_cache import EvidenceCache

    key = _make_lookup_key(condition, intervention)
    # A LIVE WRITE-THROUGH STORES THE KEY, NOT THE QUESTION. The condition a
    # generation asks is still a case fingerprint (evidence_retriever: "why none
    # of them prints the condition"). The weekly ingest stores its curated text,
    # and a live write to the same key replaces that text with the key until the
    # next ingest restores it. Every lookup is by `lookup_key`, so a hit is
    # unaffected either way.
    stored_condition, stored_intervention = (condition, intervention) if store_text else (key, "")

    sr_count = sum(1 for r in results if "systematic review" in (r.get("title", "") or "").lower())
    rct_count = len(results) - sr_count
    if sr_count >= 2:
        level, confidence = "A", "Strong"
    elif sr_count >= 1 or rct_count >= 3:
        level, confidence = "B", "Moderate"
    else:
        level, confidence = "C", "Limited"

    prompt_text = ""
    if results:
        lines = [
            f"- {r.get('title')} ({r.get('journal')}, {r.get('year')}) PMID:{r.get('pmid')}"
            for r in results[:5]
        ]
        prompt_text = "\n### RECENT PUBMED EVIDENCE\n" + "\n".join(lines) + "\n"

    existing = db.query(EvidenceCache).filter(EvidenceCache.lookup_key == key).first()
    if existing:
        existing.condition = stored_condition
        existing.intervention = stored_intervention
        existing.results_json = results
        existing.result_count = len(results)
        existing.evidence_level = level
        existing.evidence_confidence = confidence
        existing.sr_count = sr_count
        existing.rct_count = rct_count
        existing.prompt_text = prompt_text
        existing.source = source
        existing.refreshed_at = func.now()
        existing.is_active = True
    else:
        db.add(
            EvidenceCache(
                condition=stored_condition,
                intervention=stored_intervention,
                lookup_key=key,
                results_json=results,
                result_count=len(results),
                evidence_level=level,
                evidence_confidence=confidence,
                sr_count=sr_count,
                rct_count=rct_count,
                prompt_text=prompt_text,
                source=source,
            )
        )
    db.commit()
    with _l1_lock:
        _l1_cache.pop(key, None)

    return {
        "condition": stored_condition,
        "intervention": stored_intervention,
        "lookup_key": key,
        "results": len(results),
        "level": level,
        "confidence": confidence,
    }


async def ingest_from_pubmed(
    db: Session,
    condition: str,
    intervention: str = "rehabilitation",
    *,
    restrict_to_rehab: bool = False,
) -> Optional[Dict]:
    """Fetch from PubMed and store in evidence_cache.

    Called by background scheduler or admin endpoint. NEVER during plan gen.

    `restrict_to_rehab` MUST match the scope the reader will search under, because
    the lookup key does not encode it. PubMedService welds
    ``(rehabilitation OR physical therapy) AND`` onto the query when it is true,
    and the plan-generation retriever never does (`_search_pubmed`:
    ``restrict_to_rehab=False`` for every question), so a row seeded scoped
    answers a question the reader never asks while occupying the key of the one
    it does. Measured against live NCBI, 2026-09-04, condition 'poststroke
    dysphagia aspiration' with intervention 'clinical practice guideline':

        restrict_to_rehab=True  -> 0 results   (what was seeded)
        restrict_to_rehab=False -> 1 result    (what the retriever asks for)

    The default is the reader's scope, unscoped, for every intervention. It was
    chosen per intervention from a four-term list (`rehab_scope_for`), which
    wrote every other intervention rehabilitation-scoped once the reader had
    stopped scoping anything; the list is deleted (SPEC-X10). An explicit bool
    still wins, for a caller writing rows the plan retriever does not read (a
    doctor-facing feed, say).
    """
    # NEW-07 FIX: Migrated from deprecated evidence_search to pubmed_service
    from app.services.rehab.pubmed_service import PubMedService

    try:
        from app.features.plan_generation.infrastructure.retrieval_permissions import require_background_source_authority
        require_background_source_authority()
        svc = PubMedService()
        # Fetch from PubMed (this is the slow part -- done offline)
        articles, _audit = await svc.search(
            condition, intervention, restrict_to_rehab=restrict_to_rehab
        )
        # A FAILED SEARCH IS NOT AN EMPTY ANSWER.
        #
        # PubMedService.search returns ([], audit) on a 429, a timeout or a
        # transport error. Storing that produced a row saying "PubMed was asked
        # and found no literature" when PubMed was never successfully asked —
        # and the row then sat on the key, is_active, for its whole freshness
        # window. Write nothing and report the failure the way every other
        # failure in this function is reported, so the admin endpoint answers
        # 502 and the next run re-asks instead of reading a fabricated zero.
        audit_source = getattr(_audit, "source", None)
        if audit_source in PUBMED_FAILURE_SOURCES:
            logger.error(
                "[EvidenceCache] PubMed did not answer (audit.source=%r) for "
                "condition=%r intervention=%r — nothing stored",
                audit_source,
                condition[:60],
                intervention[:40],
            )
            return None
        results = [a.to_dict() for a in articles]

        stored = await db_in_thread(
            lambda: store_evidence_rows(db, condition, intervention, results)
        )

        logger.info(
            f"[EvidenceCache] Ingested: {condition[:40]} | {intervention[:20]} "
            f"-> {len(results)} results, level={stored['level']}"
        )
        return stored

    except PermissionAuthorityError:
        logger.error("[EvidenceCache] SOURCE_PERMISSION_REQUIRED: background ingestion blocked")
        return None
    except Exception as e:
        logger.error(f"[EvidenceCache] Ingestion failed: {e}")
        await db_in_thread(db.rollback)
        return None


# ============================================================================
# OBSERVABILITY
# ============================================================================


async def bulk_ingest_common_conditions(db: Session) -> Dict[str, Any]:
    """Pre-ingest evidence for the most common rehabilitation conditions.

    Call from admin endpoint or background scheduler. Takes 2-5 minutes
    (rate-limited by PubMed API), but only runs once/week.
    """
    from app.features.plan_generation.infrastructure.retrieval_permissions import require_background_source_authority
    try:
        require_background_source_authority()
    except PermissionAuthorityError:
        return {"status": "blocked_permission", "code": "SOURCE_PERMISSION_REQUIRED",
                "conditions_processed": 0, "articles_cached": 0, "errors": 1,
                "success": 0, "failed": 0, "skipped": 0}
    # Top rehabilitation conditions across all 14 specialties
    CONDITIONS = [
        # MSK
        ("total knee arthroplasty", "post-surgical rehabilitation"),
        ("total hip arthroplasty", "post-surgical rehabilitation"),
        ("ACL reconstruction", "post-surgical rehabilitation"),
        ("rotator cuff repair", "post-surgical rehabilitation"),
        ("lumbar disc herniation", "rehabilitation"),
        ("cervical radiculopathy", "rehabilitation"),
        ("osteoarthritis knee", "exercise therapy"),
        ("frozen shoulder", "physical therapy"),
        ("ankle sprain", "rehabilitation"),
        ("plantar fasciitis", "rehabilitation"),
        # Neuro
        ("stroke", "rehabilitation"),
        ("stroke", "upper extremity rehabilitation"),
        ("traumatic brain injury", "rehabilitation"),
        ("spinal cord injury", "rehabilitation"),
        ("Parkinson disease", "exercise therapy"),
        ("multiple sclerosis", "rehabilitation"),
        ("peripheral neuropathy", "rehabilitation"),
        # Cardiac
        ("myocardial infarction", "cardiac rehabilitation"),
        ("CABG", "cardiac rehabilitation"),
        ("heart failure", "exercise training"),
        ("coronary artery disease", "cardiac rehabilitation"),
        # Pulmonary
        ("COPD", "pulmonary rehabilitation"),
        ("COVID-19", "pulmonary rehabilitation"),
        # Other
        ("diabetes type 2", "exercise rehabilitation"),
        ("chronic low back pain", "exercise therapy"),
        ("fibromyalgia", "exercise therapy"),
        ("osteoporosis", "exercise rehabilitation"),
        ("fall prevention elderly", "exercise program"),
        ("cancer", "rehabilitation exercise"),
        ("amputation", "rehabilitation"),
    ]

    # `articles_cached` and `errors` are what the scheduler reads. A condition
    # whose search succeeded but stored ZERO articles used to count as a
    # success, so a run that cached nothing at all reported every condition
    # succeeded and the scheduler ledger said "executed" (staging audit,
    # 2026-09-29). An empty answer is stored (it is the answer PubMed gave),
    # but it is counted as `empty`, and a run with no article anywhere is a
    # failed run: the cache it was meant to fill is exactly as empty as before.
    stats = {
        "total": len(CONDITIONS),
        "conditions_processed": len(CONDITIONS),
        "success": 0,
        "failed": 0,
        "skipped": 0,
        "empty": 0,
        "articles_cached": 0,
        "errors": 0,
        "status": "ok",
    }

    for condition, intervention in CONDITIONS:
        try:
            # No scope argument on purpose: `ingest_from_pubmed` derives it from
            # the intervention. Every pair above names a rehabilitation
            # intervention, so this list keeps the scope it always had — and the
            # day one of the four unscoped domain terms is added here, it gets
            # the reader's scope without anyone having to remember.
            result = await ingest_from_pubmed(db, condition, intervention)
            if not result:
                stats["failed"] += 1
                continue
            cached = int(result.get("results") or 0)
            stats["articles_cached"] += cached
            if cached == 0:
                stats["empty"] += 1
                logger.warning(
                    "[EvidenceCache] Bulk ingest cached 0 articles for %r | %r",
                    condition[:60],
                    intervention[:40],
                )
            else:
                stats["success"] += 1
        except Exception as e:
            logger.warning(f"[EvidenceCache] Bulk ingest failed for {condition}: {e}")
            stats["failed"] += 1

    stats["errors"] = stats["failed"] + stats["empty"]
    if stats["articles_cached"] == 0:
        stats["status"] = "failed"
        logger.error(
            "[EvidenceCache] Bulk ingest cached NO articles across %d conditions "
            "(%d failed, %d empty): the evidence cache was not populated",
            stats["total"],
            stats["failed"],
            stats["empty"],
        )
    elif stats["errors"]:
        stats["status"] = "partial"
        logger.warning(f"[EvidenceCache] Bulk ingest partial: {stats}")
    logger.info(f"[EvidenceCache] Bulk ingest complete: {stats}")
    return stats


# ============================================================================
# OBSERVABILITY
# ============================================================================


def get_evidence_cache_stats(db: Session) -> Dict[str, Any]:
    """Stats for monitoring."""
    try:
        from app.models.evidence_cache import EvidenceCache

        total = db.query(EvidenceCache).count()
        active = db.query(EvidenceCache).filter(EvidenceCache.is_active == True).count()
        level_a = db.query(EvidenceCache).filter(EvidenceCache.evidence_level == "A").count()
        level_b = db.query(EvidenceCache).filter(EvidenceCache.evidence_level == "B").count()
        level_c = db.query(EvidenceCache).filter(EvidenceCache.evidence_level == "C").count()

        return {
            "total_entries": total,
            "active_entries": active,
            "level_a": level_a,
            "level_b": level_b,
            "level_c": level_c,
            "l1_cache_size": len(_l1_cache),
            "l1_hits": _stats["l1_hits"],
            "l1_misses": _stats["l1_misses"],
            "db_hits": _stats["db_hits"],
            "db_misses": _stats["db_misses"],
        }
    except Exception as e:
        return {"error": str(e)}
