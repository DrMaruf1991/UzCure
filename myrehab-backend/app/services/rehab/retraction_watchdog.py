"""
Retraction Watchdog — Layer 3b: Automated Evidence Integrity

Scans all evidence_source fields across the system for PMIDs, then
cross-references against PubMed retraction status. Retracted studies
trigger automatic suspension of affected items until human review.

Pipeline:
  1. EXTRACT: Collect all PMIDs from registries, seeds, guideline chunks
  2. CHECK:   Query PubMed eutils for retraction status
  3. MAP:     Identify which exercises/drugs/chunks cite retracted PMIDs
  4. SUSPEND: Flag affected items + create retraction log entries
  5. NOTIFY:  Add doctor_review_reasons to impacted plans

Usage:
  watchdog = RetractionWatchdog(db)
  result = await watchdog.run_full_scan()
"""

import re
import logging
from datetime import datetime, timezone
from typing import Dict, List, Set

import httpx
from sqlalchemy.orm import Session

from app.core.db_thread import db_in_thread, db_in_thread_released
from app.features.plan_generation.infrastructure.retrieval_permissions import (
    require_background_source_authority,
)
from app.models.evidence_retraction_log import EvidenceRetractionLog

logger = logging.getLogger(__name__)

# PMID extraction patterns
PMID_PATTERNS = [
    re.compile(r"PMID[\s:]*(\d{7,8})", re.IGNORECASE),
    re.compile(r"pubmed\.ncbi\.nlm\.nih\.gov/(\d{7,8})", re.IGNORECASE),
    re.compile(r"(?:^|\s)(\d{7,8})(?:\s|$|,|;)"),  # Standalone 7-8 digit numbers in evidence fields
]

# FIX-D: Deduplicated — same constant exists in evidence_search.py
from app.services.rehab.pubmed_service import PUBMED_API  # dedup: single source

BATCH_SIZE = 50  # PubMed allows up to 200 IDs per request
RATE_LIMIT_DELAY = 0.4  # 3 requests/second without API key


class RetractionWatchdog:
    """Automated retraction scanning for evidence integrity."""

    def __init__(self, db: Session):
        self.db = db
        self.batch_id = f"scan_{datetime.now(timezone.utc).strftime('%Y%m%d_%H%M%S')}"
        self._stats = {
            "pmids_extracted": 0,
            "pmids_checked": 0,
            "retractions_found": 0,
            "items_suspended": 0,
            "errors": [],
        }

    async def run_full_scan(self) -> dict:
        """Execute complete retraction scan pipeline."""
        # A scheduler/admin identity is not source authority. Refusal must not
        # become a successful zero-result scan or alter historical suspensions.
        require_background_source_authority()
        logger.info(f"[RetractionWatchdog] Starting scan batch: {self.batch_id}")

        # Step 1: Extract all PMIDs from the system. Database work runs in the
        # threadpool: the route and the scheduled job both await this on the loop.
        # Each read ends its transaction in its hop, so no connection is held
        # across the NCBI batches below.
        pmid_sources = await db_in_thread_released(self.db, self._extract_all_pmids)
        all_pmids = set(pmid_sources.keys())
        self._stats["pmids_extracted"] = len(all_pmids)
        logger.info(f"[RetractionWatchdog] Extracted {len(all_pmids)} unique PMIDs")

        if not all_pmids:
            logger.info("[RetractionWatchdog] No PMIDs found — scan complete")
            return self._stats

        # Step 2: Filter out already-known retractions
        known = await db_in_thread_released(
            self.db,
            lambda: (
                self.db.query(EvidenceRetractionLog.pmid)
                .filter(EvidenceRetractionLog.pmid.in_(list(all_pmids)))
                .all()
            ),
        )
        known_pmids = {k.pmid for k in known}
        new_pmids = all_pmids - known_pmids

        if not new_pmids:
            logger.info(f"[RetractionWatchdog] All {len(all_pmids)} PMIDs already scanned")
            return self._stats

        # Step 3: Check PubMed for retraction status
        retracted = await self._check_pubmed_retractions(list(new_pmids))
        self._stats["retractions_found"] = len(retracted)

        # Step 4: Create retraction log entries + suspend items
        for pmid, details in retracted.items():
            sources = pmid_sources.get(pmid, [])
            self._create_retraction_entry(pmid, details, sources)

        await db_in_thread(self.db.commit)
        logger.info(
            f"[RetractionWatchdog] Scan complete: "
            f"{self._stats['pmids_extracted']} PMIDs, "
            f"{self._stats['retractions_found']} retractions, "
            f"{self._stats['items_suspended']} items suspended"
        )
        return self._stats

    def _extract_all_pmids(self) -> Dict[str, List[Dict]]:
        """Extract PMIDs from all evidence sources, mapping PMID -> source locations."""
        pmid_map: Dict[str, List[Dict]] = {}

        # Source 1: Guideline chunks
        try:
            from app.models.guideline_chunk import GuidelineChunk

            chunks = self.db.query(GuidelineChunk).all()
            for chunk in chunks:
                text = (chunk.content_text or "") + " " + " ".join(chunk.topics or [])
                for pmid in self._extract_pmids(text):
                    pmid_map.setdefault(pmid, []).append(
                        {
                            "type": "guideline_chunk",
                            "id": chunk.chunk_id,
                            "context": f"pack={chunk.pack_id}",
                        }
                    )
        except Exception as e:
            logger.warning(f"[RetractionWatchdog] Guideline chunk scan failed: {e}")

        # Source 2: Exercise registries (in-memory, scan evidence_source fields)
        try:
            from app.services.registry_index import get_all_exercises

            # A dict keyed by exercise id: iterating it gave the ids, so no
            # exercise's evidence was ever scanned.
            for ex in get_all_exercises().values():
                ev = ex.get("evidence_source", "")
                for pmid in self._extract_pmids(ev):
                    pmid_map.setdefault(pmid, []).append(
                        {
                            "type": "exercise",
                            "id": ex.get("exercise_id", "unknown"),
                            "context": f"evidence={ev[:60]}",
                        }
                    )
        except Exception as e:
            logger.warning(f"[RetractionWatchdog] Exercise registry scan failed: {e}")

        return pmid_map

    def _extract_pmids(self, text: str) -> Set[str]:
        """Extract PMID numbers from text using multiple patterns."""
        pmids = set()
        if not text:
            return pmids
        for pattern in PMID_PATTERNS:
            for match in pattern.finditer(text):
                pmid = match.group(1)
                if 1000000 <= int(pmid) <= 99999999:  # Valid PMID range
                    pmids.add(pmid)
        return pmids

    async def _check_pubmed_retractions(self, pmids: List[str]) -> Dict[str, Dict]:
        """Check PubMed for retraction status of given PMIDs."""
        # Also protect direct callers, outside the broad provider-error handler.
        require_background_source_authority()
        retracted = {}

        # Process in batches
        for i in range(0, len(pmids), BATCH_SIZE):
            batch = pmids[i : i + BATCH_SIZE]
            self._stats["pmids_checked"] += len(batch)

            try:
                async with httpx.AsyncClient(timeout=30.0) as client:
                    # Use efetch to get full records including publication types
                    id_string = ",".join(batch)
                    from app.core.config import get_settings as _get_rw_settings

                    _rw_s = _get_rw_settings()
                    _rw_creds = {}
                    if _rw_s.NCBI_API_KEY:
                        _rw_creds["api_key"] = _rw_s.NCBI_API_KEY
                    if _rw_s.NCBI_TOOL:
                        _rw_creds["tool"] = _rw_s.NCBI_TOOL
                    if _rw_s.NCBI_EMAIL:
                        _rw_creds["email"] = _rw_s.NCBI_EMAIL

                    from app.services.rehab.ncbi_rate_limiter import (
                        get_ncbi_rate_limiter,
                    )

                    # Shared NCBI rate budget with the generation path.
                    await get_ncbi_rate_limiter().acquire_async()
                    resp = await client.get(
                        f"{PUBMED_API}/esummary.fcgi",
                        params={
                            "db": "pubmed",
                            "id": id_string,
                            "retmode": "json",
                            **_rw_creds,
                        },
                    )

                    if resp.status_code != 200:
                        logger.warning(f"[RetractionWatchdog] PubMed returned {resp.status_code}")
                        continue

                    data = resp.json()
                    result = data.get("result", {})

                    for pmid in batch:
                        article = result.get(pmid, {})
                        pub_types = article.get("pubtype", [])
                        title = article.get("title", "")

                        # Check for retraction markers
                        is_retracted = any(
                            pt.lower()
                            in (
                                "retracted publication",
                                "retraction of publication",
                                "retraction notice",
                                "retracted",
                            )
                            for pt in pub_types
                        )

                        # Also check title for retraction notices
                        if not is_retracted and title:
                            is_retracted = any(
                                marker in title.lower()
                                for marker in [
                                    "retracted:",
                                    "retraction:",
                                    "[retracted]",
                                    "withdrawal:",
                                    "withdrawn:",
                                ]
                            )

                        if is_retracted:
                            retracted[pmid] = {
                                "title": title,
                                "authors": article.get("sortfirstauthor", ""),
                                "journal": article.get("fulljournalname", ""),
                                "pub_date": article.get("pubdate", ""),
                                "pub_types": pub_types,
                            }
                            logger.warning(
                                f"[RetractionWatchdog] RETRACTED: PMID {pmid} — {title[:80]}"
                            )

            except httpx.TimeoutException:
                logger.warning(
                    f"[RetractionWatchdog] PubMed timeout for batch {i // BATCH_SIZE + 1}"
                )
                self._stats["errors"].append(f"Timeout batch {i // BATCH_SIZE + 1}")
            except Exception as e:
                logger.error(f"[RetractionWatchdog] PubMed check failed: {e}")
                self._stats["errors"].append(str(e))

            # Rate limiting
            if i + BATCH_SIZE < len(pmids):
                await _async_sleep(RATE_LIMIT_DELAY)

        return retracted

    def _create_retraction_entry(self, pmid: str, details: Dict, sources: List[Dict]):
        """Create retraction log entry and suspend affected items."""
        # Categorize impacted items
        exercise_ids = [s["id"] for s in sources if s["type"] == "exercise"]
        chunk_ids = [s["id"] for s in sources if s["type"] == "guideline_chunk"]
        modifier_codes = [s["id"] for s in sources if s["type"] == "safety_modifier"]

        total = len(exercise_ids) + len(chunk_ids) + len(modifier_codes)

        entry = EvidenceRetractionLog(
            pmid=pmid,
            title=details.get("title", ""),
            authors=details.get("authors", ""),
            journal=details.get("journal", ""),
            retraction_date=datetime.now(timezone.utc),
            retraction_reason=f"PubMed pub_types: {details.get('pub_types', [])}",
            retraction_source="pubmed",
            impacted_exercise_ids=exercise_ids or None,
            impacted_drug_interaction_ids=None,  # drug_exercise_interactions table removed
            impacted_guideline_chunk_ids=chunk_ids or None,
            impacted_safety_modifier_codes=modifier_codes or None,
            total_impacted_items=total,
            status="SUSPENDED",
            scan_batch_id=self.batch_id,
        )

        self.db.add(entry)
        self._stats["items_suspended"] += total

        logger.warning(
            f"[RetractionWatchdog] SUSPENDED: PMID {pmid} impacts "
            f"{len(exercise_ids)} exercises, "
            f"{len(chunk_ids)} chunks, {len(modifier_codes)} safety modifiers"
        )

    # --- Query helpers for Fortress integration ---

    @staticmethod
    def get_retracted_pmids(db: Session) -> Set[str]:
        """Get all currently-suspended retracted PMIDs (for Fortress V7 check)."""
        results = (
            db.query(EvidenceRetractionLog.pmid)
            .filter(EvidenceRetractionLog.status == "SUSPENDED")
            .all()
        )
        return {r.pmid for r in results}

    @staticmethod
    def get_suspended_exercise_ids(db: Session) -> Set[str]:
        """Get exercise IDs affected by unreviewed retractions."""
        results = (
            db.query(EvidenceRetractionLog.impacted_exercise_ids)
            .filter(
                EvidenceRetractionLog.status == "SUSPENDED",
                EvidenceRetractionLog.impacted_exercise_ids.isnot(None),
            )
            .all()
        )
        ids = set()
        for r in results:
            if r.impacted_exercise_ids:
                ids.update(r.impacted_exercise_ids)
        return ids

    @staticmethod
    def review_retraction(
        db: Session, pmid: str, reviewer: str, status: str, notes: str = "", replacement: str = ""
    ):
        """Clinical reviewer resolves a retraction entry."""
        entry = db.query(EvidenceRetractionLog).filter(EvidenceRetractionLog.pmid == pmid).first()
        if not entry:
            return None
        entry.status = status  # REVIEWED_SAFE, REVIEWED_REPLACED, DISMISSED
        entry.reviewed_by = reviewer
        entry.reviewed_at = datetime.now(timezone.utc)
        entry.review_notes = notes
        entry.replacement_evidence = replacement
        db.commit()
        return entry


async def _async_sleep(seconds: float):
    """Async sleep wrapper."""
    import asyncio

    await asyncio.sleep(seconds)
