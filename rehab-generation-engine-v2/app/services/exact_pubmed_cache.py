"""Persistent reuse of identical PubMed service requests, before question screening.

Uses the existing evidence-cache freshness rule, without L1. An answered EMPTY
search is remembered for one day only (OM-58N, A3 D7): NCBI's "nothing found" for
this exact request is a real answer, re-asking it on every job spent the shared
NCBI rate budget for nothing, and one day bounds how long newly published
evidence can stay unseen. A failed search is never stored.
Only the no-DB service path is eligible: DB retraction context is not keyed.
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
    "restrict_to_rehab": True,
    "publication_scope": "systematic_recent",
}
# Parameters added after rows were first stored: their default is left out of
# the identity, so every earlier row keeps its key; a non-default value (a
# lifted publication scope, B2B SPEC-SOURCES) is a different request.
_IDENTITY_OMITS_DEFAULT = ("publication_scope",)
# The service's ICD-10 -> MeSH parameter is deleted (E2-3). Its only value is
# kept in every identity, so rows stored before the deletion keep their keys.
_RETIRED_IDENTITY = {"icd10_code": None}
SOURCE = "pubmed_exact"
# How long NCBI's empty answer to one exact request stands in for asking again.
NEGATIVE_MAX_AGE_DAYS = 1


def request_identity(condition, intervention, kwargs, *, year=None):
    """Resolve defaults without normalizing ordered query text or unknown options."""
    if set(kwargs) - DEFAULTS.keys():
        return None
    params = {**DEFAULTS, **_RETIRED_IDENTITY, **kwargs}
    for name in _IDENTITY_OMITS_DEFAULT:
        if params.get(name) == DEFAULTS[name]:
            params.pop(name)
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


def read_exact(db, identity, *, authorize_stored=None):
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
    if row is None:
        return None
    metadata = row.filters_applied or {}
    if metadata.get("namespace") != "exact_pubmed_v1":
        return None
    empty_answer = not row.results_json
    if empty_answer and metadata.get("answer") != "empty":
        return None
    max_age = NEGATIVE_MAX_AGE_DAYS if empty_answer else settings.EVIDENCE_CACHE_MAX_AGE_DAYS
    if not _cache_row_is_fresh(row.refreshed_at, max_age):
        return None
    if authorize_stored is not None:
        authorize_stored(row.results_json, metadata.get("audit") or {})
    try:
        return _rebuild(row, metadata, request)
    except (KeyError, TypeError, ValueError):
        # A row written by a service of another shape cannot be rebuilt into
        # today's records. It is a miss — the live answer overwrites it — not
        # an error that stops the generation (C5-3).
        return None


def _rebuild(row, metadata, request):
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
            publication_scope=params.get("publication_scope", DEFAULTS["publication_scope"]),
        ),
    )
    audit.source = "pubmed_exact_cache"
    audit.search_duration_ms = 0.0
    return [ArticleResult(**deepcopy(item)) for item in row.results_json], audit


def write_exact(db, identity, articles, audit):
    """Answers NCBI gave, never failures; no question narrative stored in metadata.

    A non-empty live answer is kept for the evidence-cache freshness window; an
    answered empty search (`pubmed_live_empty`) for NEGATIVE_MAX_AGE_DAYS.
    """
    answered_empty = not articles and audit.source == "pubmed_live_empty"
    if not answered_empty and (not articles or audit.source != "pubmed_live"):
        return
    key, _ = identity
    raw_audit = asdict(audit)
    # NCBI's query translation and warnings quote the searched words, which are
    # the question's clinical concept; like the query string they stay in the
    # job's own governed audit and are not copied into the shared cache.
    for field in (
        "condition", "intervention", "full_query_string", "ncbi_query_translation", "ncbi_warnings",
    ):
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
    row.filters_applied = {
        "namespace": "exact_pubmed_v1",
        "audit": raw_audit,
        "answer": "empty" if answered_empty else "articles",
    }
    row.source = SOURCE
    row.refreshed_at = datetime.now(timezone.utc)
    row.is_active = True
    row.service_version = SERVICE_VERSION
    db.commit()
