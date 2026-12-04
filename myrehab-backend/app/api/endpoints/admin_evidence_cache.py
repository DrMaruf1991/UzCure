"""
Admin Evidence Cache API — Populate and manage offline evidence store
=====================================================================
Endpoints:
    POST /api/admin/evidence-cache/ingest         — Ingest single condition
    POST /api/admin/evidence-cache/bulk-ingest     — Ingest 30 common conditions
    GET  /api/admin/evidence-cache/stats           — Cache stats
    DELETE /api/admin/evidence-cache/clear          — Clear all cached evidence

These endpoints call PubMed API (slow) to populate evidence_cache table.
Plan generation reads FROM the cache (fast). Never call these during plan gen.
"""

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.db.database import get_db
from app.services.admin_audit import record_admin_action
from app.api.deps import require_admin
from app.models.user import User

from app.schemas.responses import CacheIngestResponse, CacheStatsResponse, CacheClearResponse

router = APIRouter()


def _require_source_ingestion_authority():
    from app.features.plan_generation.infrastructure.retrieval_permissions import require_background_source_authority
    from app.features.plan_generation.infrastructure.source_permission_repo import PermissionAuthorityError

    try:
        require_background_source_authority()
    except PermissionAuthorityError as exc:
        raise HTTPException(status_code=403, detail={
            "code": "SOURCE_PERMISSION_REQUIRED",
            "message": "Source ingestion requires reviewed service authority.",
        }) from exc


class IngestRequest(BaseModel):
    condition: str = Field(..., min_length=2, max_length=255)
    intervention: str = Field(default="rehabilitation", max_length=255)


@router.post("/ingest", response_model=CacheIngestResponse)
async def ingest_single(
    request: IngestRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_admin()),
):
    """Ingest PubMed evidence for a single condition. Admin only.

    Calls PubMed API (5-15s), stores result in evidence_cache.

    This is the only API that can seed a row for the four non-exercise evidence
    domains (`drug interaction`, `dietary supplement`, `diet therapy`,
    `clinical practice guideline`), and the plan-generation retriever searches
    those WITHOUT the `(rehabilitation OR physical therapy)` clause. The scope is
    therefore taken from the intervention by `ingest_from_pubmed` rather than
    passed from here: this call site had it wrong for every one of those domains,
    and a wrong-scope row is not visibly wrong — it is a real answer to a
    different question, sitting on the key of the right one.
    """
    from app.services.cached_evidence_store import ingest_from_pubmed

    _require_source_ingestion_authority()
    result = await ingest_from_pubmed(db, request.condition, request.intervention)
    if result is None:
        raise HTTPException(status_code=502, detail="PubMed ingestion failed")
    return result


@router.post("/bulk-ingest", response_model=CacheIngestResponse)
async def bulk_ingest(
    db: Session = Depends(get_db),
    current_user: User = Depends(require_admin()),
):
    """Ingest evidence for 30 common rehabilitation conditions. Admin only.

    Takes 2-5 minutes (PubMed rate limits). Run once, then weekly via scheduler.
    """
    from app.services.cached_evidence_store import bulk_ingest_common_conditions

    _require_source_ingestion_authority()
    result = await bulk_ingest_common_conditions(db)
    return result


@router.get("/stats", response_model=CacheStatsResponse)
def get_stats(
    db: Session = Depends(get_db),
    current_user: User = Depends(require_admin()),
):
    """Get evidence cache stats."""
    from app.services.cached_evidence_store import get_evidence_cache_stats

    return get_evidence_cache_stats(db)


@router.delete("/clear", response_model=CacheClearResponse)
def clear_cache(
    db: Session = Depends(get_db),
    current_user: User = Depends(require_admin()),
):
    """Clear all cached evidence. Admin only."""
    from app.models.evidence_cache import EvidenceCache

    deleted = db.query(EvidenceCache).delete()
    db.commit()
    record_admin_action(
        db,
        actor=current_user,
        action="clear",
        resource_type="evidence_cache",
    )
    return {"deleted": deleted}
