"""Persistent reuse of identical PubMed service requests, before question screening.

Uses the existing evidence-cache freshness rule, without L1 or negative caching.
Only the no-DB service path is eligible: DB MeSH/retraction context is not keyed.
Service results retain existing decay/suppression decisions; this is not a fresh
retraction check (the eligible live service has no retraction DB either).
"""

import hashlib
import json
from copy import deepcopy
from dataclasses import asdict
from datetime import datetime, timezone

from app.core.config import settings
from app.models.evidence_cache import EvidenceCache
from app.services.cached_evidence_store import _cache_row_is_fresh
from app.services.rehab.pubmed_service import (
    SERVICE_VERSION,
    ArticleResult,
    EvidenceGrade,
    SearchAuditRecord,
    build_free_text_query,
)

DEFAULTS = {
    "max_results": 10,
    "date_window_years": 10,
    "allow_widening": True,
    "apply_decay": True,
    "apply_retraction_filter": True,
    "apply_suppression": True,
    "icd10_code": None,
    "restrict_to_rehab": True,
}
SOURCE = "pubmed_exact"


def request_identity(condition, intervention, kwargs, *, year=None):
    """Resolve defaults without normalizing ordered query text or unknown options."""
    if set(kwargs) - DEFAULTS.keys():
        return None
    params = {**DEFAULTS, **kwargs}
    request = {
        "namespace": "exact_pubmed_v1",
        "service_version": SERVICE_VERSION,
        "year": datetime.now().year if year is None else year,
        "condition": condition,
        "intervention": intervention,
        "parameters": params,
    }
    encoded = json.dumps(request, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(encoded.encode()).hexdigest(), request


def read_exact(db, identity):
    key, request = identity
    row = (
        db.query(EvidenceCache)
        .filter(
            EvidenceCache.lookup_key == key,
            EvidenceCache.source == SOURCE,
            EvidenceCache.is_active.is_(True),
        )
        .first()
    )
    if row is None or not _cache_row_is_fresh(
        row.refreshed_at, settings.EVIDENCE_CACHE_MAX_AGE_DAYS
    ):
        return None
    metadata = row.filters_applied or {}
    if metadata.get("namespace") != "exact_pubmed_v1" or not row.results_json:
        return None
    raw_audit = deepcopy(metadata["audit"])
    grade = raw_audit.get("evidence_grade")
    if grade is not None:
        raw_audit["evidence_grade"] = EvidenceGrade(**grade)
    params = request["parameters"]
    condition = (request["condition"] or "").strip()
    intervention = (
        request["intervention"] or ("rehabilitation" if params["restrict_to_rehab"] else "")
    ).strip()
    audit = SearchAuditRecord(
        **raw_audit,
        condition=condition,
        intervention=intervention,
        full_query_string=build_free_text_query(
            condition,
            intervention,
            restrict_to_rehab=params["restrict_to_rehab"],
            current_year=request["year"],
            date_window_years=params["date_window_years"],
            widened=raw_audit.get("widening_applied", False),
        ),
    )
    audit.source = "pubmed_exact_cache"
    audit.search_duration_ms = 0.0
    return [ArticleResult(**deepcopy(item)) for item in row.results_json], audit


def write_exact(db, identity, articles, audit):
    """Successful nonempty answers only; no question narrative stored in metadata."""
    if not articles or audit.source != "pubmed_live" or audit.mesh_query_used:
        return
    key, _ = identity
    raw_audit = asdict(audit)
    for field in ("condition", "intervention", "full_query_string"):
        raw_audit.pop(field, None)
    row = db.query(EvidenceCache).filter(EvidenceCache.lookup_key == key).first()
    if row is None:
        row = EvidenceCache(lookup_key=key, condition="exact_pubmed_v1", intervention="")
        db.add(row)
    row.results_json = [asdict(article) for article in articles]
    row.result_count = len(articles)
    grade = audit.evidence_grade
    if grade is not None:
        row.evidence_level = grade.level
        row.evidence_confidence = grade.confidence
        row.sr_count = grade.sr_count
        row.rct_count = grade.rct_count
    row.filters_applied = {"namespace": "exact_pubmed_v1", "audit": raw_audit}
    row.source = SOURCE
    row.refreshed_at = datetime.now(timezone.utc)
    row.is_active = True
    row.service_version = SERVICE_VERSION
    db.commit()
