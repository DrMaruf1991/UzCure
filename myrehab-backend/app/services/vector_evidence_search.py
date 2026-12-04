"""
Vector Evidence Search v1.1 — Pure-Python Hybrid RAG (no pgvector needed)
=========================================================================
Semantic search over guideline_chunks using OpenAI embeddings + numpy.
Sits alongside deterministic guideline_retrieval.py (does NOT replace it).

Architecture:
    guideline_retrieval.py  -> deterministic rules (safety floor)
    vector_evidence_search.py -> semantic paragraphs (intelligence ceiling)
    Both feed into plan generation via app.features.plan_generation.

How it works:
    1. Embed query text via OpenAI text-embedding-3-small
    2. Fetch all embedded chunks from DB (native REAL[] column)
    3. Compute cosine similarity in numpy (fast for <50k chunks)
    4. Return top-K above threshold

Dependencies:
    - OpenAI API for embeddings (text-embedding-3-small, 1536 dims)
    - numpy for similarity computation
    - Standard PostgreSQL (no extensions!)

Performance:
    - Embedding vectors cached per query (1h TTL, in-memory)
    - Chunk vectors cached on first query (refreshed every 30min)
    - 10k chunks x 1536 dims = ~60MB RAM, <50ms similarity computation
    - Graceful degradation: returns empty on any failure (non-fatal)
"""

import logging
import hashlib
import time
import numpy as np
from typing import List, Dict, Any, Optional

from cachetools import TTLCache

from app.core.db_thread import db_in_thread

logger = logging.getLogger(__name__)

# ============================================================================
# CONFIG
# ============================================================================
EMBEDDING_MODEL = "text-embedding-3-small"
EMBEDDING_DIMENSIONS = 1536
DEFAULT_TOP_K = 5
SIMILARITY_THRESHOLD = 0.65  # Minimum cosine similarity to include
MAX_CHUNK_CHARS = 2000  # Max chars per chunk in prompt


# ── Cost governance ────────────────────────────────────────────────────────
#
# This module calls OpenAI directly through AsyncOpenAI, outside the plan
# generation pipeline and therefore outside llm_factory. It wrote nothing to
# llm_usage_logs, so three mounted admin routes
# (/api/admin/vector-search/{embed,search,stats}) could spend real money that no
# ledger recorded and no cost summary could attribute. `get_cost_summary` reads
# llm_usage_logs; a provider call absent from that table is invisible to every
# spend query the product has.
#
# Recording is best-effort and must never break a search: an embedding that
# succeeded and failed to log is a bookkeeping problem, while a search that 500s
# because bookkeeping failed is a clinical one.
_EMBEDDING_USD_PER_1M_TOKENS = 0.02  # text-embedding-3-small list price


def _embedding_cost(tokens: int) -> float:
    return (tokens or 0) / 1_000_000 * _EMBEDDING_USD_PER_1M_TOKENS


_LEDGER_ENDPOINT = "vector-evidence-search"


def _openai_client():
    """The embeddings client. D4: no SDK-hidden retries (the SDK default is 2)."""
    from openai import AsyncOpenAI
    from app.core.config import settings

    return AsyncOpenAI(api_key=settings.OPENAI_API_KEY, max_retries=0)


async def _ledgered_embedding(send):
    """ONE physical embedding request through the write-ahead usage ledger (D4).

    The row exists, pending, before the request is sent and is finalised with
    its outcome; a failed request keeps its row. If the row cannot be written
    the request is not sent (UnledgeredDispatchError): callers here treat that
    like any embedding failure, so a search degrades instead of failing.
    """
    from app.services.llm_usage_ledger import ledger_call

    return await ledger_call(
        "openai",
        EMBEDDING_MODEL,
        send,
        usage=lambda response: (getattr(getattr(response, "usage", None), "prompt_tokens", None), 0),
        price=lambda tokens_in, _tokens_out: _embedding_cost(tokens_in),
        endpoint=_LEDGER_ENDPOINT,
    )


# ============================================================================
# CACHES
# ============================================================================

# Cache: query embedding vectors (avoid re-embedding same queries)
_embedding_cache: TTLCache = TTLCache(maxsize=200, ttl=3600)  # 1h

# Cache: all chunk vectors from DB (avoid repeated DB reads)
# Refreshed every 30 minutes or on demand
_chunk_cache: Optional[Dict] = None  # {"vectors": np.array, "metadata": [...], "loaded_at": float}
_CHUNK_CACHE_TTL = 1800  # 30 minutes

_stats = {
    "embed_hits": 0,
    "embed_misses": 0,
    "chunk_cache_loads": 0,
    "searches": 0,
    # Embedding calls go DIRECTLY to the provider SDK below — they never pass
    # through the LLM router, so no circuit breaker ever observes them and
    # /health's llm_providers block cannot reflect their state. During a 100%
    # embedding outage (provider out of quota) health kept reporting
    # openai state=closed failures=0, because that breaker only ever saw chat
    # completions. These counters are what /health reads instead.
    "embed_calls": 0,
    "embed_failures": 0,
    "embed_last_error": None,
}


# ============================================================================
# EMBEDDING
# ============================================================================


async def _get_embedding(text: str) -> Optional[np.ndarray]:
    """Get embedding vector for a text string via OpenAI API."""
    cache_key = hashlib.sha256(text.encode()).hexdigest()[:16]
    if cache_key in _embedding_cache:
        _stats["embed_hits"] += 1
        return _embedding_cache[cache_key]

    _stats["embed_misses"] += 1

    try:
        from app.core.config import settings

        if not settings.OPENAI_API_KEY:
            logger.warning("[VectorSearch] OPENAI_API_KEY not set")
            _stats["embed_failures"] += 1
            _stats["embed_last_error"] = "api_key_missing"
            return None

        _stats["embed_calls"] += 1
        client = _openai_client()
        response = await _ledgered_embedding(lambda: client.embeddings.create(
            model=EMBEDDING_MODEL,
            input=text.strip()[:8000],
            dimensions=EMBEDDING_DIMENSIONS,
        ))
        vector = np.array(response.data[0].embedding, dtype=np.float32)
        _embedding_cache[cache_key] = vector
        return vector

    except Exception as e:
        # Still non-fatal to the caller, but no longer invisible. The failure is
        # recorded so /health can report the embedding tier as degraded — a
        # quota rejection returns a clean HTTP error rather than raising through
        # the router, so the openai circuit breaker never trips on it and health
        # reported a fully-working provider through a total outage.
        _stats["embed_failures"] += 1
        # Error TYPE only, never the message: provider errors can echo request
        # content, and the query text is derived from the case history (PHI).
        _stats["embed_last_error"] = _classify_embed_error(e)
        logger.warning(f"[VectorSearch] Embedding failed (non-fatal): {e}")
        return None


def _classify_embed_error(exc: Exception) -> str:
    """Coarse, PHI-free error class for the health surface.

    `insufficient_quota` is called out separately because it is the failure that
    actually happened in production and it is silent by nature: the provider
    answers cleanly, the SDK raises a normal error, nothing retries, and the
    circuit breaker never sees it. An operator reading `quota` knows to check
    billing rather than reachability.
    """
    name = type(exc).__name__
    text = f"{name} {exc}".lower()
    if "insufficient_quota" in text or "exceeded your current quota" in text:
        return "insufficient_quota"
    if "rate limit" in text or "429" in text:
        return "rate_limited"
    if "authentication" in text or "invalid_api_key" in text or "401" in text:
        return "auth_failed"
    if "timeout" in text or "timed out" in text:
        return "timeout"
    if "connection" in text or "unreachable" in text:
        return "unreachable"
    return name


# ============================================================================
# CHUNK CACHE (load all embedded chunks into memory)
# ============================================================================


def _load_chunk_cache(db) -> bool:
    """Load all embedded chunks from DB into numpy arrays for fast similarity."""
    global _chunk_cache

    try:
        from sqlalchemy import text

        result = db.execute(
            text("""
            SELECT 
                gc.chunk_id,
                gc.content_text,
                gc.pack_id,
                gc.evidence_tier,
                gc.topics,
                gc.page_number,
                gc.embedding_vector,
                gp.source_org,
                gp.title,
                gp.version_date,
                gp.evidence_grade,
                gp.specialty
            FROM guideline_chunks gc
            JOIN guideline_packs gp ON gc.pack_id = gp.pack_id
            WHERE gc.embedding_vector IS NOT NULL
              AND gp.is_active = true
        """)
        )
        rows = result.fetchall()

        if not rows:
            logger.debug("[VectorSearch] No embedded chunks found in DB")
            _chunk_cache = {"vectors": np.array([]), "metadata": [], "loaded_at": time.time()}
            return False

        vectors = []
        metadata = []
        for row in rows:
            vec = row.embedding_vector
            if vec and len(vec) == EMBEDDING_DIMENSIONS:
                vectors.append(vec)
                metadata.append(
                    {
                        "chunk_id": row.chunk_id,
                        "content_text": row.content_text,
                        "pack_id": row.pack_id,
                        "evidence_tier": row.evidence_tier,
                        "topics": row.topics or [],
                        "page_number": row.page_number,
                        "source_org": row.source_org,
                        "pack_title": row.title,
                        "version_date": str(row.version_date) if row.version_date else None,
                        "evidence_grade": row.evidence_grade,
                        "specialty": row.specialty,
                    }
                )

        if vectors:
            _chunk_cache = {
                "vectors": np.array(vectors, dtype=np.float32),
                "metadata": metadata,
                "loaded_at": time.time(),
            }
            _stats["chunk_cache_loads"] += 1
            logger.info(f"[VectorSearch] Loaded {len(vectors)} chunk vectors into cache")
            return True
        else:
            _chunk_cache = {"vectors": np.array([]), "metadata": [], "loaded_at": time.time()}
            return False

    except Exception as e:
        logger.warning(f"[VectorSearch] Failed to load chunk cache: {e}")
        return False


def _get_chunk_cache(db) -> Optional[Dict]:
    """Get chunk cache, refreshing if stale."""
    global _chunk_cache

    if _chunk_cache is None or (time.time() - _chunk_cache.get("loaded_at", 0)) > _CHUNK_CACHE_TTL:
        _load_chunk_cache(db)

    return _chunk_cache


# ============================================================================
# COSINE SIMILARITY (numpy — fast batch computation)
# ============================================================================


def _cosine_similarity_batch(query_vec: np.ndarray, chunk_vectors: np.ndarray) -> np.ndarray:
    """Compute cosine similarity between query and all chunks.

    Args:
        query_vec: (1536,) query embedding
        chunk_vectors: (N, 1536) all chunk embeddings

    Returns:
        (N,) similarity scores in [-1, 1]

    Performance: ~5ms for 10,000 chunks (numpy vectorized)
    """
    # Normalize query
    query_norm = query_vec / (np.linalg.norm(query_vec) + 1e-10)

    # Normalize chunks (row-wise)
    chunk_norms = np.linalg.norm(chunk_vectors, axis=1, keepdims=True) + 1e-10
    chunks_normalized = chunk_vectors / chunk_norms

    # Dot product = cosine similarity (both normalized)
    similarities = chunks_normalized @ query_norm

    return similarities


# ============================================================================
# MAIN SEARCH
# ============================================================================


async def search_guideline_chunks(
    db,
    query_text: str,
    specialty: Optional[str] = None,
    top_k: int = DEFAULT_TOP_K,
    similarity_threshold: float = SIMILARITY_THRESHOLD,
) -> List[Dict[str, Any]]:
    """Semantic search over guideline_chunks.

    Args:
        db: SQLAlchemy session
        query_text: Clinical query
        specialty: Optional filter
        top_k: Max results
        similarity_threshold: Minimum cosine similarity (0-1)

    Returns:
        List of matching chunks with similarity scores.
        Empty list on any failure (non-fatal).
    """
    _stats["searches"] += 1

    try:
        # 1. The cached corpus first. An empty corpus needs no query embedding;
        # production has no embedded chunks, and every search still bought an
        # embedding of the clinical query before finding that out.
        cache = await db_in_thread(lambda: _get_chunk_cache(db))
        if cache is None or len(cache["vectors"]) == 0:
            return []

        # 2. Query embedding.
        query_vec = await _get_embedding(query_text)
        if query_vec is None:
            return []

        vectors = cache["vectors"]
        metadata = cache["metadata"]

        # 3. Filter by specialty if specified
        if specialty:
            indices = [i for i, m in enumerate(metadata) if m.get("specialty") == specialty]
            if not indices:
                # Try without filter if no specialty match
                indices = list(range(len(metadata)))
            vectors_filtered = vectors[indices]
            metadata_filtered = [metadata[i] for i in indices]
        else:
            vectors_filtered = vectors
            metadata_filtered = metadata

        if len(vectors_filtered) == 0:
            return []

        # 4. Compute similarities (numpy batch — fast)
        similarities = _cosine_similarity_batch(query_vec, vectors_filtered)

        # 5. Filter by threshold and sort
        results = []
        for i, sim in enumerate(similarities):
            if sim >= similarity_threshold:
                chunk = metadata_filtered[i].copy()
                chunk["similarity"] = round(float(sim), 4)
                chunk["content_text"] = chunk["content_text"][:MAX_CHUNK_CHARS]
                results.append(chunk)

        # Sort by similarity descending, take top_k
        results.sort(key=lambda x: x["similarity"], reverse=True)
        results = results[:top_k]

        # Counts only. The query is clinical text, and the retriever's own
        # contract forbids it in logs (evidence_retriever.py, query_audit; A-ISO-4).
        logger.info(
            "[VectorSearch] specialty=%s results=%d/%d",
            specialty,
            len(results),
            len(vectors_filtered),
        )
        return results

    except Exception as e:
        logger.warning(f"[VectorSearch] Search failed (non-fatal): {e}")
        return []


# ============================================================================
# PROMPT FORMATTING
# ============================================================================


def format_vector_evidence_for_prompt(chunks: List[Dict[str, Any]]) -> str:
    """Format vector search results into prompt-ready text.

    P0-02: content_text from vector store is now sanitized before prompt inclusion.
    Defense-in-depth against poisoned guideline chunks in the DB.
    """
    if not chunks:
        return ""

    # P0-02: Import sanitizer for external content
    try:
        from app.services.rehab.prompt_sanitizer import sanitize_for_prompt as _sfp
    except ImportError:

        def _sfp(t, **kw):
            return t

    lines = ["## Semantic Evidence (from clinical practice guidelines)\n"]

    for i, chunk in enumerate(chunks, 1):
        source = chunk.get("source_org", "Unknown")
        title = chunk.get("pack_title", "")
        version = chunk.get("version_date", "")
        grade = chunk.get("evidence_grade", "")
        sim = chunk.get("similarity", 0)
        # P0-02: Sanitize content_text from vector store before prompt inclusion
        text = _sfp(chunk.get("content_text", ""), max_length=5000)

        citation = f"{source}"
        if title:
            citation += f" -- {_sfp(title, max_length=200)}"
        if version:
            citation += f" ({version})"
        if grade:
            citation += f" [Grade: {grade}]"

        lines.append(f"### Evidence {i} (similarity: {sim:.2f})")
        lines.append(f"**Source:** {citation}")
        lines.append(f"{text}\n")

    return "\n".join(lines)


# ============================================================================
# EMBEDDING ADMIN — Batch embed guideline chunks
# ============================================================================


async def embed_guideline_chunks(
    db,
    batch_size: int = 50,
    force_re_embed: bool = False,
) -> Dict[str, Any]:
    """Batch embed all guideline chunks without embeddings.

    Uses OpenAI batch embedding. Stores as native REAL[] in Postgres.
    """
    from app.models.guideline_chunk import GuidelineChunk
    from app.core.config import settings
    from sqlalchemy import text

    if not settings.OPENAI_API_KEY:
        return {"error": "OPENAI_API_KEY not configured"}

    client = _openai_client()

    # Get chunks to embed. Database work runs in the threadpool: the admin
    # route awaits this on the event loop.
    def _chunks():
        query = db.query(GuidelineChunk)
        if not force_re_embed:
            query = query.filter(text("embedding_vector IS NULL"))
        return query.all()

    chunks = await db_in_thread(_chunks)

    if not chunks:
        return {"total": 0, "embedded": 0, "skipped": 0, "message": "No chunks to embed"}

    stats = {"total": len(chunks), "embedded": 0, "skipped": 0, "errors": 0}

    # Process in batches
    for i in range(0, len(chunks), batch_size):
        batch = chunks[i : i + batch_size]
        texts = [c.content_text[:8000] for c in batch]

        try:
            # The batch path is the expensive one -- it embeds the whole guideline
            # corpus -- and each of its requests is ledgered before it is sent.
            response = await _ledgered_embedding(lambda t=texts: client.embeddings.create(
                model=EMBEDDING_MODEL,
                input=t,
                dimensions=EMBEDDING_DIMENSIONS,
            ))

            def _store_batch():
                for j, embedding_data in enumerate(response.data):
                    chunk = batch[j]
                    vector = embedding_data.embedding  # list of floats

                    # Store as native Postgres REAL[] array
                    array_literal = "{" + ",".join(str(v) for v in vector) + "}"
                    db.execute(
                        text("""
                            UPDATE guideline_chunks
                            SET embedding_vector = :vec::REAL[],
                                embedding_model = :model
                            WHERE chunk_id = :cid
                        """),
                        {
                            "vec": array_literal,
                            "model": EMBEDDING_MODEL,
                            "cid": chunk.chunk_id,
                        },
                    )
                    stats["embedded"] += 1

                db.commit()

            await db_in_thread(_store_batch)
            logger.info(f"[VectorSearch] Embedded batch {i // batch_size + 1}: {len(batch)} chunks")

        except Exception as e:
            logger.error(f"[VectorSearch] Batch embed failed: {e}")
            await db_in_thread(db.rollback)
            stats["errors"] += len(batch)

    # Invalidate chunk cache so next search picks up new vectors
    global _chunk_cache
    _chunk_cache = None

    return stats


# ============================================================================
# CACHE MANAGEMENT
# ============================================================================


def invalidate_chunk_cache():
    """Force reload chunk vectors on next search."""
    global _chunk_cache
    _chunk_cache = None
    logger.info("[VectorSearch] Chunk cache invalidated")


# ============================================================================
# OBSERVABILITY
# ============================================================================


def get_vector_search_stats() -> Dict[str, Any]:
    """Stats for monitoring dashboard."""
    chunk_count = 0
    if _chunk_cache and "vectors" in _chunk_cache:
        chunk_count = len(_chunk_cache["vectors"])

    return {
        "embedding_cache_size": len(_embedding_cache),
        "embed_hits": _stats["embed_hits"],
        "embed_misses": _stats["embed_misses"],
        "embed_calls": _stats["embed_calls"],
        "embed_failures": _stats["embed_failures"],
        "embed_last_error": _stats["embed_last_error"],
        "chunk_cache_loaded": chunk_count,
        "chunk_cache_loads": _stats["chunk_cache_loads"],
        "total_searches": _stats["searches"],
        "model": EMBEDDING_MODEL,
        "dimensions": EMBEDDING_DIMENSIONS,
        "similarity_threshold": SIMILARITY_THRESHOLD,
        "requires_pgvector": False,
    }
