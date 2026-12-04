"""
Cached Evidence Store — Offline-First Evidence Retrieval
=========================================================
Replaces live PubMed API calls during plan generation with DB lookups.

Architecture:
    BEFORE: Engine -> PubMed API (5-15s, fragile) -> prompt
    AFTER:  Engine -> evidence_cache table (0ms, reliable) -> prompt
            Background job -> PubMed API -> evidence_cache (weekly refresh)

The engine reads pre-computed prompt_text from the evidence_cache table
when available. Sprint2 added weekly_evidence_ingest_job to background_scheduler
to pre-cache top 30 conditions. Manual POST /api/admin/evidence-cache/bulk-ingest
is also available. Live PubMed fallback occurs when cache misses.

Same interface as EvidenceSearchService for drop-in replacement. Cached rows
retain their own source metadata; this module does not claim generic evidence.
"""

import hashlib
import logging
from datetime import datetime, timedelta, timezone
from typing import Dict, Any, Optional

from sqlalchemy.orm import Session
from sqlalchemy.sql import func
from cachetools import TTLCache

from app.core.db_thread import db_in_thread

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
    return (datetime.now(timezone.utc) - dt) <= timedelta(days=max_age_days)


# L1 in-memory cache: avoids DB hit for repeated queries within same worker
_l1_cache: TTLCache = TTLCache(maxsize=300, ttl=1800)  # 30min
_stats = {"l1_hits": 0, "l1_misses": 0, "db_hits": 0, "db_misses": 0}


# ============================================================================
# KEY GENERATION
# ============================================================================


def _make_lookup_key(condition: str, intervention: str) -> str:
    """Stable key: sha256 of normalized condition + intervention."""
    c = " ".join(sorted(condition.lower().strip().split()))
    i = " ".join(sorted(intervention.lower().strip().split()))
    return hashlib.sha256(f"{c}|{i}".encode()).hexdigest()[:32]


# ============================================================================
# FAST RETRIEVAL (used during plan generation — 0ms)
# ============================================================================


def get_cached_evidence(
    db: Session,
    condition: str,
    intervention: str = "rehabilitation",
) -> Optional[Dict[str, Any]]:
    """Get pre-cached evidence for a condition+intervention pair.

    Returns None only for a measured miss or stale row. Read failures raise.
    This is the HOT PATH replacement for live PubMed calls.
    """
    global _stats

    key = _make_lookup_key(condition, intervention)

    # L1: in-memory
    if key in _l1_cache:
        _stats["l1_hits"] += 1
        return _l1_cache[key]

    _stats["l1_misses"] += 1

    # L2: DB
    try:
        from app.models.evidence_cache import EvidenceCache
        # A failed read is not a cache miss. Schema drift and database outages
        # propagate to the caller's technical gate without a second SQL path.
        row = (
            db.query(EvidenceCache)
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
                "refreshed_at": str(row.refreshed_at) if row.refreshed_at else None,
            }
            _l1_cache[key] = result
            _stats["db_hits"] += 1
            return result

        _stats["db_misses"] += 1
        return None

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
PUBMED_FAILURE_SOURCES = frozenset({"pubmed_error", "pubmed_timeout", "invalid_input"})

# THE SCOPE IS NOT PART OF THE KEY, so a writer that guesses it collides with the
# reader on one row. `_make_lookup_key` hashes condition + intervention only,
# while `PubMedService.search` welds `(rehabilitation OR physical therapy) AND`
# onto the query whenever `restrict_to_rehab` is true. These are the four
# intervention terms the plan-generation retriever reads back with that clause
# OFF (`_search_pubmed`: `restrict_to_rehab=(query.domain == "exercise")`), so a
# row written for them under the rehabilitation scope answers a question the
# retriever never asks while occupying the key of the one it does.
#
# Kept here rather than imported from the retriever because `app/services` does
# not depend on `app/features`, and the retriever already imports this module.
# `test_local_generation_evidence_seeding.py` pins the two lists to each other,
# so a new domain cannot be added on one side alone.
_UNSCOPED_INTERVENTIONS = frozenset(
    {
        "drug interaction",
        "dietary supplement",
        "diet therapy",
        "clinical practice guideline",
    }
)


def rehab_scope_for(intervention: str) -> bool:
    """The `restrict_to_rehab` the plan-generation retriever will read this key under.

    A drug-interaction clause carries the patient's medications welded on
    (`_intervention_for`), so the comparison is on the leading term rather than
    on the whole string.
    """
    term = (intervention or "").strip().lower()
    head = term.split(" and ")[0].strip()
    return head not in _UNSCOPED_INTERVENTIONS


def retire_wrong_scope_rows(
    db: Session,
    *,
    written_before: datetime,
    apply: bool = False,
) -> Dict[str, Any]:
    """Deactivate rows that answer the reader's question under the writer's scope.

    FIXING THE WRITER DID NOT FIX THE ROWS. `ingest_from_pubmed` sent
    ``restrict_to_rehab=True`` for every intervention until 2026-09-04, so every
    row it wrote for one of the four interventions the plan retriever searches
    UNSCOPED holds the answer to
    ``(rehabilitation OR physical therapy) AND <query>`` sitting on the key of
    the unrestricted question. Nothing retires such a row on its own:
    `store_evidence_rows` only ever upserts and only ever sets ``is_active=True``,
    and `bulk_ingest_common_conditions` refreshes only its own
    rehabilitation-intervention list, so a non-exercise row is never rewritten.
    The freshness gate in `_cache_row_is_fresh` is the only thing that ever
    stops one, and it takes EVIDENCE_CACHE_MAX_AGE_DAYS (30) to do it.

    NON-EMPTY ROWS ONLY, and that is not a hedge. An empty row is already a miss
    at retrieval time — `_cache_results_to_articles` returns nothing from it and
    the retriever falls through to the live sources — so retiring one changes no
    read and costs a write. A NON-empty wrong-scope row is the harm: a
    drug-interaction or guideline claim grounded in rehabilitation-filtered
    literature carries real PMIDs, passes the hard PMID gate, and reaches the
    doctor as verified evidence for a question it never answered.

    DEACTIVATE, DO NOT DELETE. `is_active=False` makes the next lookup a miss, so
    the retriever asks the live sources — the correct answer — while the row and
    its `condition` survive for `--from-cache` to re-seed and for
    `store_evidence_rows` to revive on the next correct ingest.

    `written_before` is the caller's cutoff, because this function cannot tell a
    wrong-scope row from a right one by inspection — the scope is not stored, and
    it is not in the key. The only usable discriminator is time: a row refreshed
    before the fix shipped was written by the old writer. Rows with a NULL
    `refreshed_at` are left alone; `_cache_row_is_fresh` already fails closed on
    them, so they are miss-equivalent already.

    Returns the counts; writes only when `apply` is true, so an operator can read
    the damage before changing anything.
    """
    from app.models.evidence_cache import EvidenceCache

    scoped = db.query(EvidenceCache).filter(
        EvidenceCache.is_active.is_(True),
        EvidenceCache.result_count > 0,
        EvidenceCache.refreshed_at.isnot(None),
        EvidenceCache.refreshed_at < written_before,
    )
    # The rule lives in `rehab_scope_for` and is applied here rather than
    # restated as SQL, because a second copy of the four terms is exactly how the
    # writer and the reader disagreed in the first place.
    unscoped = sorted(
        {
            intervention
            for (intervention,) in scoped.with_entities(EvidenceCache.intervention).distinct()
            if intervention and not rehab_scope_for(intervention)
        }
    )
    if not unscoped:
        return {"interventions": [], "retired": 0, "applied": False}

    doomed = scoped.filter(EvidenceCache.intervention.in_(unscoped))
    retired = doomed.count()
    if apply and retired:
        doomed.update({EvidenceCache.is_active: False}, synchronize_session=False)
        db.commit()
        # This process's L1 only. Every other worker keeps serving what it has
        # already read for up to the TTLCache's 30 minutes, so an operator who
        # needs the retirement to be immediate everywhere restarts the workers.
        _l1_cache.clear()
    return {"interventions": unscoped, "retired": retired, "applied": bool(apply and retired)}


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
    restrict_to_rehab: Optional[bool] = None,
) -> Optional[Dict]:
    """Fetch from PubMed and store in evidence_cache.

    Called by background scheduler or admin endpoint. NEVER during plan gen.

    `restrict_to_rehab` MUST match the scope the reader will search under, because
    the lookup key does not encode it. PubMedService welds
    ``(rehabilitation OR physical therapy) AND`` onto the query when it is true,
    and the plan-generation retriever switches it OFF for every domain except
    `exercise` — so a row seeded with the wrong one answers a question the reader
    never asks, while occupying the key of the question it does. Measured against
    live NCBI, 2026-09-04, condition 'poststroke dysphagia aspiration' with
    intervention 'clinical practice guideline':

        restrict_to_rehab=True  -> 0 results   (what was seeded)
        restrict_to_rehab=False -> 1 result    (what the retriever asks for)

    Under the old `True` default, 68 of the 79 seeded `clinical practice
    guideline` rows and 72 of 85 `drug interaction` rows were empty, every one of
    them a miss that sent the generation to live NCBI.

    DEFAULTING TO None, NOT True, is the fix. Adding the argument was not: both
    production writers — `POST /api/admin/evidence-cache/ingest` and
    `bulk_ingest_common_conditions` — call this positionally and passed neither,
    so the wrong-scope row kept being written for every non-exercise domain while
    the parameter was exercised only by a test. The scope now comes from the
    intervention, which is the half of the key that decides which question the
    reader will ask, so a caller cannot get it wrong by saying nothing. An
    explicit bool still wins, for a caller writing rows the plan retriever does
    not read (a doctor-facing feed, say).
    """
    if restrict_to_rehab is None:
        restrict_to_rehab = rehab_scope_for(intervention)
    # NEW-07 FIX: Migrated from deprecated evidence_search to pubmed_service
    from app.services.rehab.pubmed_service import PubMedService

    svc = PubMedService()

    try:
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

    except Exception as e:
        logger.error(f"[EvidenceCache] Ingestion failed: {e}")
        await db_in_thread(db.rollback)
        return None


async def bulk_ingest_common_conditions(db: Session) -> Dict[str, Any]:
    """Pre-ingest evidence for the most common rehabilitation conditions.

    Call from admin endpoint or background scheduler. Takes 2-5 minutes
    (rate-limited by PubMed API), but only runs once/week.
    """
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
