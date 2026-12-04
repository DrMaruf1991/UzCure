"""
Admin Vector Search API — Manage embeddings & test semantic search
=================================================================
Endpoints:
    POST /api/admin/vector-search/embed    — Batch embed guideline chunks
    POST /api/admin/vector-search/search   — Test semantic search
    GET  /api/admin/vector-search/stats    — Embedding & cache stats
"""

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session
from typing import Optional

from app.db.database import get_db
from app.api.deps import require_admin
from app.models.user import User

from app.schemas.responses import VectorSearchResponse, VectorEmbedResponse, VectorStatsResponse

router = APIRouter()


# =============================================================================
# SCHEMAS
# =============================================================================


class EmbedRequest(BaseModel):
    batch_size: int = Field(default=50, ge=1, le=200)
    force_re_embed: bool = False


class SearchRequest(BaseModel):
    query: str = Field(..., min_length=3, max_length=1000)
    specialty: Optional[str] = None
    top_k: int = Field(default=5, ge=1, le=20)
    similarity_threshold: float = Field(default=0.65, ge=0.0, le=1.0)


# =============================================================================
# ENDPOINTS
# =============================================================================


@router.post("/embed", response_model=VectorEmbedResponse)
async def embed_guideline_chunks(
    request: EmbedRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_admin()),
):
    """Batch embed guideline chunks that don't have vectors yet.

    Requires OPENAI_API_KEY in environment. Uses text-embedding-3-small.
    Admin only.
    """
    from app.services.vector_evidence_search import embed_guideline_chunks as do_embed

    result = await do_embed(
        db=db,
        batch_size=request.batch_size,
        force_re_embed=request.force_re_embed,
    )

    if "error" in result:
        raise HTTPException(status_code=400, detail=result["error"])

    return result


@router.post("/search", response_model=VectorSearchResponse)
async def test_vector_search(
    request: SearchRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_admin()),
):
    """Test semantic search against embedded guideline chunks.

    Returns matching chunks with similarity scores. Admin only.
    """
    from app.services.vector_evidence_search import (
        search_guideline_chunks,
        format_vector_evidence_for_prompt,
    )

    chunks = await search_guideline_chunks(
        db=db,
        query_text=request.query,
        specialty=request.specialty,
        top_k=request.top_k,
        similarity_threshold=request.similarity_threshold,
    )

    return {
        "query": request.query,
        "specialty": request.specialty,
        "results_count": len(chunks),
        "chunks": chunks,
        "prompt_preview": format_vector_evidence_for_prompt(chunks)[:500],
    }


@router.get("/stats", response_model=VectorStatsResponse)
def get_vector_search_stats(
    db: Session = Depends(get_db),
    current_user: User = Depends(require_admin()),
):
    """Get vector search system stats: cache, embeddings, config."""
    from app.services.vector_evidence_search import get_vector_search_stats as get_stats
    from sqlalchemy import text

    stats = get_stats()

    # Add DB stats
    try:
        total_chunks = db.execute(text("SELECT COUNT(*) FROM guideline_chunks")).scalar() or 0
        embedded_chunks = (
            db.execute(
                text("SELECT COUNT(*) FROM guideline_chunks WHERE embedding_vector IS NOT NULL")
            ).scalar()
            or 0
        )
        pgvector_installed = (
            db.execute(text("SELECT COUNT(*) FROM pg_extension WHERE extname = 'vector'")).scalar()
            or 0
        )

        stats["db"] = {
            "total_chunks": total_chunks,
            "embedded_chunks": embedded_chunks,
            "unembedded_chunks": total_chunks - embedded_chunks,
            "coverage_pct": round(embedded_chunks / max(total_chunks, 1) * 100, 1),
            "pgvector_installed": pgvector_installed > 0,
        }
    except Exception as e:
        stats["db"] = {"error": str(e)}

    return stats
