# AUDIT-FIX-V4
"""
Evidence-Based Ingestion Service v1.0
=====================================
Fetches new evidence from PubMed via existing PubMedService,
validates (RCT/meta/systematic only, recency, sample size),
tags by specialty, stores in eb_evidence_store.

Architecture: repo = logic, DB = evidence content, LLM = summarization.
This service populates the EXTERNAL EVIDENCE LAYER.

NEVER runs during plan generation. Only from scheduler jobs.

Created: 2026-03-22
"""

import logging
from datetime import datetime, date, timedelta, timezone
from functools import partial
from typing import List, Dict, Any, Optional

from sqlalchemy.orm import Session

from app.core.db_thread import db_in_thread, db_in_thread_released

logger = logging.getLogger(__name__)

# ─── Specialty → PubMed query mapping ─────────────────────────────────
# Each specialty gets targeted MeSH terms for high-relevance results.
SPECIALTY_QUERIES: Dict[str, List[Dict[str, str]]] = {
    "cardiology": [
        {"condition": "cardiac rehabilitation", "intervention": "exercise"},
        {"condition": "heart failure rehabilitation", "intervention": "physical therapy"},
        {"condition": "coronary artery disease", "intervention": "cardiac rehab"},
    ],
    "neurology": [
        {"condition": "stroke rehabilitation", "intervention": "physical therapy"},
        {"condition": "traumatic brain injury rehabilitation", "intervention": "exercise"},
        {"condition": "multiple sclerosis rehabilitation", "intervention": "exercise"},
        {"condition": "Parkinson disease rehabilitation", "intervention": "physical therapy"},
    ],
    "orthopedics": [
        {"condition": "total knee replacement rehabilitation", "intervention": "exercise"},
        {"condition": "lumbar disc herniation", "intervention": "rehabilitation"},
        {"condition": "rotator cuff rehabilitation", "intervention": "exercise"},
        {"condition": "ACL reconstruction rehabilitation", "intervention": "exercise"},
    ],
    "rheumatology": [
        {"condition": "rheumatoid arthritis exercise", "intervention": "rehabilitation"},
        {"condition": "osteoarthritis knee", "intervention": "exercise therapy"},
        {"condition": "fibromyalgia exercise", "intervention": "rehabilitation"},
    ],
    "pulmonology": [
        {"condition": "COPD pulmonary rehabilitation", "intervention": "exercise"},
        {"condition": "post COVID rehabilitation", "intervention": "exercise"},
    ],
    "geriatrics": [
        {"condition": "frailty rehabilitation", "intervention": "exercise"},
        {"condition": "fall prevention elderly", "intervention": "exercise"},
    ],
    "pain_medicine": [
        {"condition": "chronic pain", "intervention": "exercise therapy"},
        {"condition": "chronic low back pain", "intervention": "rehabilitation"},
    ],
    "rehabilitation": [
        {"condition": "spinal cord injury rehabilitation", "intervention": "exercise"},
        {"condition": "amputation rehabilitation", "intervention": "physical therapy"},
    ],
}

# Map from PubMed pubtype to our study_type taxonomy
STUDY_TYPE_MAP = {
    "Meta-Analysis": "meta_analysis",
    "Systematic Review": "systematic_review",
    "Randomized Controlled Trial": "rct",
    "Practice Guideline": "guideline",
    "Clinical Trial": "rct",
    "Guideline": "guideline",
    "Review": "review",
}

# Only these study types qualify for doctor EB feed
QUALIFYING_STUDY_TYPES = {"meta_analysis", "systematic_review", "rct", "guideline"}


# AUDIT-FIX-V4: Specialty normalization — maps short forms to canonical names
SPECIALTY_ALIASES = {
    "cardiac": "cardiology",
    "cardio": "cardiology",
    "neuro": "neurology",
    "neurological": "neurology",
    "ortho": "orthopedics",
    "orthopedic": "orthopedics",
    "msk": "orthopedics",
    "rheum": "rheumatology",
    "rheumatic": "rheumatology",
    "pulm": "pulmonology",
    "respiratory": "pulmonology",
    "lung": "pulmonology",
    "geri": "geriatrics",
    "elderly": "geriatrics",
    "pain": "pain_medicine",
    "chronic_pain": "pain_medicine",
    "rehab": "rehabilitation",
    "pm&r": "rehabilitation",
    "physiatry": "rehabilitation",
}


def normalize_specialty(raw: str) -> str:
    """Normalize specialty name to canonical form for EB matching."""
    clean = (raw or "").strip().lower().replace(" ", "_")
    return SPECIALTY_ALIASES.get(clean, clean)


class EBIngestionService:
    """
    Fetches, validates, and stores evidence from PubMed
    into eb_evidence_store for the doctor EB feed.
    """

    def __init__(self, db: Session):
        self.db = db

    async def ingest_for_specialty(
        self,
        specialty: str,
        max_per_query: int = 5,
        date_window_years: int = 3,
    ) -> Dict[str, Any]:
        """
        Ingest new evidence for a specific specialty.
        Returns summary of what was ingested.
        """
        from app.services.rehab.pubmed_service import PubMedService
        from app.models.eb_notification import EBEvidenceStore

        queries = SPECIALTY_QUERIES.get(specialty, [])
        if not queries:
            return {"specialty": specialty, "status": "no_queries_defined"}

        from app.features.plan_generation.infrastructure.retrieval_permissions import require_background_source_authority
        from app.features.plan_generation.infrastructure.source_permission_repo import PermissionAuthorityError
        try:
            require_background_source_authority()
        except PermissionAuthorityError:
            return {"specialty": specialty, "status": "blocked_permission",
                    "code": "SOURCE_PERMISSION_REQUIRED", "queries_run": 0,
                    "ingested": 0, "skipped_duplicate": 0, "errors": 1}
        pubmed = PubMedService(db=self.db)
        total_ingested = 0
        total_skipped = 0
        errors = 0
        # The whole specialty still commits once, all or nothing. The rows wait
        # here rather than in the session, and each query's dedupe read runs
        # in the threadpool and ends its transaction there, so none spans the
        # next PubMed search: the scheduler runs this on the event loop (P2-T18).
        entries: list = []

        def new_entries(articles, query_spec) -> tuple[list, int, int]:
            """`(rows to store, skipped, errors)` for one query's articles."""
            rows, skipped, failed = [], 0, 0
            for article in articles:
                try:
                    # Extract PMID
                    pmid = str(getattr(article, "pmid", "") or "").strip()
                    if not pmid:
                        continue

                    # Skip if already in store
                    existing = (
                        self.db.query(EBEvidenceStore).filter(EBEvidenceStore.pmid == pmid).first()
                    )
                    if existing:
                        skipped += 1
                        continue

                    # Classify study type from article metadata
                    study_type = self._classify_study_type(article)
                    if study_type not in QUALIFYING_STUDY_TYPES:
                        skipped += 1
                        continue

                    # Extract evidence level
                    evidence_level = self._extract_evidence_level(article, study_type)

                    # Extract sample size if available
                    sample_size = self._extract_sample_size(article)

                    # Determine if urgent (safety alert or major guideline change)
                    is_urgent = self._check_urgency(article)

                    # Create evidence store entry
                    rows.append(
                        EBEvidenceStore(
                            pmid=pmid,
                            doi=getattr(article, "doi", None),
                            title=getattr(article, "title", "Untitled"),
                            abstract_text=getattr(article, "abstract", None)
                            or getattr(article, "summary", None),
                            study_type=study_type,
                            evidence_level=evidence_level,
                            sample_size=sample_size,
                            specialty_tags=[specialty],
                            condition_tags=[query_spec["condition"]],
                            source_society=self._extract_society(article),
                            published_date=self._extract_pub_date(article),
                            is_urgent=is_urgent,
                            is_active=True,
                            raw_metadata=self._safe_metadata(article),
                        )
                    )

                except Exception as e:
                    logger.warning(f"[EBIngest] Article processing error: {e}")
                    failed += 1
            return rows, skipped, failed

        for query_spec in queries:
            try:
                articles, audit = await pubmed.search(
                    condition=query_spec["condition"],
                    intervention=query_spec.get("intervention", "rehabilitation"),
                    max_results=max_per_query,
                    date_window_years=date_window_years,
                    apply_decay=True,
                    apply_retraction_filter=True,
                    apply_suppression=True,
                )
                # Committing the dedupe read commits nothing of this run: the
                # rows wait in `entries`, not the session.
                rows, skipped, failed = await db_in_thread_released(
                    self.db, partial(new_entries, articles, query_spec)
                )
                entries.extend(rows)
                total_ingested += len(rows)
                total_skipped += skipped
                errors += failed

            except Exception as e:
                logger.error(
                    f"[EBIngest] Query failed for {specialty}/{query_spec['condition']}: {e}"
                )
                errors += 1

        try:
            await db_in_thread(lambda: (self.db.add_all(entries), self.db.commit()))
        except Exception as e:
            await db_in_thread(self.db.rollback)
            logger.error(f"[EBIngest] Commit failed: {e}")
            return {"specialty": specialty, "status": "commit_failed", "error": str(e)}

        result = {
            "specialty": specialty,
            "queries_run": len(queries),
            "ingested": total_ingested,
            "skipped_duplicate": total_skipped,
            "errors": errors,
        }
        logger.info(
            f"[EBIngest] {specialty}: {total_ingested} new, {total_skipped} skipped, {errors} errors"
        )
        return result

    async def ingest_all_specialties(self) -> Dict[str, Any]:
        """Ingest for all defined specialties."""
        results = {}
        for specialty in SPECIALTY_QUERIES:
            results[specialty] = await self.ingest_for_specialty(specialty)
        return results

    def get_updates_for_doctor(
        self,
        doctor_id: int,
        specialty: str,
        subspecialties: Optional[List[str]] = None,
        min_evidence_level: str = "B",
        study_types: Optional[List[str]] = None,
        min_sample_size: int = 50,
        since_days: int = 7,
    ) -> List[Any]:
        """
        Retrieve undelivered evidence updates matching doctor preferences.
        Returns EBEvidenceStore rows that haven't been sent to this doctor.
        """
        from app.models.eb_notification import EBEvidenceStore, EBDoctorUpdate

        since = datetime.now(timezone.utc) - timedelta(days=since_days)

        # Get already-delivered evidence IDs for this doctor
        delivered_ids = {
            row.evidence_id
            for row in self.db.query(EBDoctorUpdate.evidence_id)
            .filter(EBDoctorUpdate.doctor_id == doctor_id)
            .all()
        }

        # Build query
        query = self.db.query(EBEvidenceStore).filter(
            EBEvidenceStore.is_active == True,
            EBEvidenceStore.is_retracted == False,
            EBEvidenceStore.ingested_at >= since,
        )

        # Specialty filter
        specialty = normalize_specialty(specialty)
        if specialty:
            query = query.filter(EBEvidenceStore.specialty_tags.contains([specialty]))

        # Study type filter
        allowed_types = study_types or list(QUALIFYING_STUDY_TYPES)
        query = query.filter(EBEvidenceStore.study_type.in_(allowed_types))

        # Evidence level filter (A > B > C)
        level_order = {"A": 1, "B": 2, "C": 3}
        min_level_num = level_order.get(min_evidence_level, 2)
        qualifying_levels = [k for k, v in level_order.items() if v <= min_level_num]
        if qualifying_levels:
            query = query.filter(EBEvidenceStore.evidence_level.in_(qualifying_levels))

        # Sample size filter (only for RCTs/metas, not guidelines)
        # Applied in Python to avoid complex SQL
        results = query.order_by(EBEvidenceStore.published_date.desc()).limit(50).all()

        # Post-filter: sample size (skip for guidelines), already-delivered
        filtered = []
        for r in results:
            if r.id in delivered_ids:
                continue
            if (
                r.study_type in ("rct", "meta_analysis")
                and r.sample_size
                and r.sample_size < min_sample_size
            ):
                continue
            filtered.append(r)

        return filtered[:10]  # Max 10 per digest

    # ─── Private helpers ──────────────────────────────────────────────

    def _classify_study_type(self, article) -> str:
        """Classify study type from PubMed metadata."""
        pubtypes = getattr(article, "pubtypes", []) or []
        if isinstance(pubtypes, str):
            pubtypes = [pubtypes]

        for pt in pubtypes:
            mapped = STUDY_TYPE_MAP.get(pt)
            if mapped:
                return mapped

        # Fallback: check title/abstract for keywords
        title = (getattr(article, "title", "") or "").lower()
        if "meta-analysis" in title or "meta analysis" in title:
            return "meta_analysis"
        if "systematic review" in title:
            return "systematic_review"
        if "randomized" in title or "randomised" in title:
            return "rct"
        if "guideline" in title:
            return "guideline"

        grade = getattr(article, "evidence_grade", "") or ""
        if grade.upper() in ("A", "B"):
            return "rct"

        return "other"

    def _extract_evidence_level(self, article, study_type: str) -> str:
        """Determine evidence level from study type and metadata."""
        grade = getattr(article, "evidence_grade", "") or ""
        if grade.upper() in ("A", "B", "C"):
            return grade.upper()

        # Default by study type
        type_levels = {
            "meta_analysis": "A",
            "systematic_review": "A",
            "rct": "B",
            "guideline": "A",
        }
        return type_levels.get(study_type, "C")

    def _extract_sample_size(self, article) -> Optional[int]:
        """Extract sample size from metadata if available."""
        # Try direct attribute
        n = getattr(article, "sample_size", None)
        if n and isinstance(n, (int, float)):
            return int(n)
        return None

    def _check_urgency(self, article) -> bool:
        """Check if evidence requires urgent notification (safety/guideline change)."""
        title = (getattr(article, "title", "") or "").lower()
        urgent_keywords = [
            "safety alert",
            "contraindication",
            "adverse event",
            "new guideline",
            "updated recommendation",
            "practice changing",
            "warning",
            "recall",
        ]
        return any(kw in title for kw in urgent_keywords)

    def _extract_society(self, article) -> Optional[str]:
        """Extract source society from article metadata."""
        source = getattr(article, "journal", "") or getattr(article, "source", "") or ""
        societies = {
            "ESC": "European Society of Cardiology",
            "AHA": "American Heart Association",
            "AAN": "American Academy of Neurology",
            "WHO": "World Health Organization",
            "NICE": "National Institute for Health and Care Excellence",
            "JOSPT": "Journal of Orthopaedic & Sports Physical Therapy",
            "Cochrane": "Cochrane Collaboration",
        }
        for abbr, full in societies.items():
            if abbr.lower() in source.lower() or full.lower() in source.lower():
                return abbr
        return None

    def _extract_pub_date(self, article) -> Optional[date]:
        """Extract publication date."""
        pub_date = getattr(article, "pub_date", None) or getattr(article, "published_date", None)
        if isinstance(pub_date, (datetime, date)):
            return pub_date if isinstance(pub_date, date) else pub_date.date()
        if isinstance(pub_date, str):
            try:
                return datetime.strptime(pub_date[:10], "%Y-%m-%d").date()
            except (ValueError, TypeError):
                try:
                    year = int(pub_date[:4])
                    return date(year, 1, 1)
                except (ValueError, TypeError):
                    pass
        return None

    def _safe_metadata(self, article) -> Optional[dict]:
        """Extract safe JSON-serializable metadata."""
        try:
            return {
                "pmid": str(getattr(article, "pmid", "")),
                "title": str(getattr(article, "title", "")),
                "journal": str(getattr(article, "journal", "") or getattr(article, "source", "")),
                "pubtypes": list(getattr(article, "pubtypes", []) or []),
                "evidence_grade": str(getattr(article, "evidence_grade", "")),
            }
        except Exception:
            return None
