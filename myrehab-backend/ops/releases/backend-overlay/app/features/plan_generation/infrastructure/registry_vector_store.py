"""Stored registry embeddings and the incremental refresh that writes them.

The refresh is an OFFLINE/ADMIN job (scripts/embed_registry.py), never per
patient. It embeds only rows whose search document changed since their stored
vector (`content_sha256` differs, or no vector exists for this model and
preprocessing version), in bounded batches, each one a ledgered physical
request with purpose `registry_embedding`.
"""

from __future__ import annotations

import logging
import math
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Callable

from app.features.plan_generation.application.ports import (
    REGISTRY_EMBEDDING_PURPOSE,
    EmbeddingProvider,
)
from app.features.plan_generation.infrastructure.registry_search_document import (
    PREPROCESSING_VERSION,
    RegistrySearchRow,
    content_sha256,
    search_document,
)
from app.features.plan_generation.policy.operational_policy import held

logger = logging.getLogger(__name__)

#: Search documents per embedding request. A request-size bound (the vendor
#: accepts up to 2,048 inputs); 2,461 rows take 20 requests at this size.
REFRESH_BATCH_SIZE = held("retrieval.refresh_batch")


class RegistryVectorStore:
    """`exercise_registry_embedding`, read and written through a session factory."""

    def __init__(self, session_factory: Callable[[], Any] | None = None):
        if session_factory is None:
            from app.db.database import SessionLocal

            session_factory = SessionLocal
        self._session_factory = session_factory

    def snapshot(
        self, *, model: str, version: str = PREPROCESSING_VERSION
    ) -> tuple[dict[str, list[float]], dict[str, str]]:
        """Each stored vector WITH the content hash it was embedded from, read in
        one statement: the stale-vector check compares that hash with the
        registry row's current one. Read separately (vectors(), then
        stored_hashes()), a refresh committing in between paired an old vector
        with its new hash and the check passed it (independent audit IA-05)."""
        from app.models.exercise_registry_embedding import ExerciseRegistryEmbedding as E

        with self._session_factory() as db:
            rows = (
                db.query(E.exercise_id, E.vector, E.registry_content_sha256)
                .filter(E.embedding_model == model, E.preprocessing_version == version)
                .all()
            )
        return (
            {exercise_id: vector for exercise_id, vector, _ in rows},
            {exercise_id: digest for exercise_id, _, digest in rows},
        )

    def stored_hashes(self, *, model: str, version: str = PREPROCESSING_VERSION) -> dict[str, str]:
        from app.models.exercise_registry_embedding import ExerciseRegistryEmbedding as E

        with self._session_factory() as db:
            rows = (
                db.query(E.exercise_id, E.registry_content_sha256)
                .filter(E.embedding_model == model, E.preprocessing_version == version)
                .all()
            )
        return {exercise_id: digest for exercise_id, digest in rows}

    def vectors(self, *, model: str, version: str = PREPROCESSING_VERSION) -> dict[str, list[float]]:
        from app.models.exercise_registry_embedding import ExerciseRegistryEmbedding as E

        with self._session_factory() as db:
            rows = (
                db.query(E.exercise_id, E.vector)
                .filter(E.embedding_model == model, E.preprocessing_version == version)
                .all()
            )
        return {exercise_id: vector for exercise_id, vector in rows}

    # The rows of one retrieval: exactly the eligible rows whose stored vector was embedded from the
    # document this retrieval read (exercise_id AND registry_content_sha256), in this model's space.
    _VERSIONED_ROWS = (
        "SELECT e.exercise_id, e.dims, e.vector FROM exercise_registry_embedding e "
        "JOIN unnest(CAST(:ids AS text[]), CAST(:hashes AS text[])) AS x(exercise_id, sha) "
        "  ON x.exercise_id = e.exercise_id AND x.sha = e.registry_content_sha256 "
        "WHERE e.embedding_model = :model AND e.preprocessing_version = :version"
    )

    def _pgvector(self, db: Any) -> bool:
        from sqlalchemy import text

        if db.get_bind().dialect.name != "postgresql":
            return False
        column_type = db.execute(
            text(
                "SELECT format_type(a.atttypid, a.atttypmod) FROM pg_attribute a "
                "WHERE a.attrelid = to_regclass('exercise_registry_embedding') "
                "AND a.attname = 'vector' AND NOT a.attisdropped"
            )
        ).scalar()
        return column_type is not None and str(column_type).startswith("vector")

    @staticmethod
    def _versions(expected: dict[str, str]) -> dict[str, list[str]]:
        ids = sorted(expected)
        return {"ids": ids, "hashes": [str(expected[i]) for i in ids]}

    def coverage(self, *, model: str, version: str = PREPROCESSING_VERSION,
                 expected: dict[str, str]) -> dict[str, int] | None:
        """How many of these rows have a vector of exactly this document version, compared in PostgreSQL.

        `expected` maps each eligible exercise_id to the content hash of the document this retrieval
        read. Answers counts only (no hash or vector leaves the database); None where the store cannot
        compare here (not PostgreSQL with a pgvector column)."""
        from sqlalchemy import text

        with self._session_factory() as db:
            try:
                if not self._pgvector(db):
                    return None
                if not expected:
                    return {"current": 0, "stale": 0, "missing": 0}
                current, present = db.execute(
                    text(
                        "SELECT count(*) FILTER (WHERE e.registry_content_sha256 = x.sha), count(e.exercise_id) "
                        "FROM unnest(CAST(:ids AS text[]), CAST(:hashes AS text[])) AS x(exercise_id, sha) "
                        "LEFT JOIN exercise_registry_embedding e ON e.exercise_id = x.exercise_id "
                        "  AND e.embedding_model = :model AND e.preprocessing_version = :version"
                    ),
                    {"model": model, "version": version, **self._versions(expected)},
                ).one()
            finally:
                db.rollback()
        return {"current": int(current), "stale": int(present) - int(current),
                "missing": len(expected) - int(present)}

    def rank(
        self,
        *,
        model: str,
        version: str = PREPROCESSING_VERSION,
        expected: dict[str, str],
        query_vectors: list[list[float]],
        depth: int,
    ) -> tuple[list[list[tuple[str, float]]], dict[str, int]] | None:
        """Exact cosine top-`depth` per query vector over one consistent, versioned set of rows.

        R14 (staging e6fb709, 2026-10-09): each retrieval read every stored hash and, separately, every
        stored vector (2,461 rows, 45 MB of pgvector text, 479 ms; 183-228 MB traced Python peak) and
        ranked in the process. Here PostgreSQL ranks: the rows are exactly those whose stored vector was
        embedded from the document version in `expected` (a vector refreshed meanwhile is not ranked
        against the older row), the dimension check, the ranked-row count and the ranking come from one
        REPEATABLE READ snapshot, and only the ranking leaves the database. `<=>` is cosine distance (the
        process normalises both sides: cosine, not inner product); ties by exercise_id in code-point
        order (COLLATE "C"), as the process orders them. Exact search, no approximate index.

        Returns (rankings, partition): the partition {current, stale, missing} of the `expected` rows is read
        in the SAME snapshot as the ranking (A2, 2026-10-13: counted in an earlier read, a vector filled in
        between was ranked yet still counted missing, and the audit reported stale=-1). `current` is the
        rows ranked. Or None where the store cannot rank here (not PostgreSQL, a
        real[] column, or a zero query vector, whose cosine the process defines and pgvector does not).
        A query whose dimension differs from the stored vectors raises ValueError, as the process does.
        Empty query requests raise ValueError before opening a session: use coverage()
        for coverage-only observations, never a fabricated ranking partition.
        """
        from sqlalchemy import text

        if not query_vectors:
            raise ValueError("ranking requires at least one query vector")
        if any(not any(float(x) for x in vector) for vector in query_vectors):
            return None
        params = {"model": model, "version": version, **self._versions(expected)}
        with self._session_factory() as db:
            try:
                if db.get_bind().dialect.name != "postgresql":
                    return None
                db.rollback()
                db.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY"))
                if not self._pgvector(db):
                    return None
                if not expected:
                    return [[] for _ in query_vectors], {"current": 0, "stale": 0, "missing": 0}
                ranked_rows, low, high = db.execute(
                    text(f"SELECT count(*), min(r.dims), max(r.dims) FROM ({self._VERSIONED_ROWS}) r"), params
                ).one()
                # Rows with any vector for this model and version, in this same snapshot: those not ranked
                # are stale (embedded from another document version); the rest have none.
                present = db.execute(
                    text(
                        "SELECT count(e.exercise_id) FROM unnest(CAST(:ids AS text[])) AS x(exercise_id) "
                        "JOIN exercise_registry_embedding e ON e.exercise_id = x.exercise_id "
                        "  AND e.embedding_model = :model AND e.preprocessing_version = :version"
                    ),
                    params,
                ).scalar_one()
                for vector in query_vectors:
                    if low is not None and (low != high or len(vector) != low):
                        raise ValueError(f"query vector has {len(vector)} dims; stored vectors have {low}")
                literals = ["[" + ",".join(repr(float(x)) for x in vector) + "]" for vector in query_vectors]
                # Each query vector is parsed once (a cast inside ORDER BY re-parses the text for every
                # row: 2.4-4.1 s for 8 queries on staging, against 122-131 ms in this form), and the
                # versioned rows are read once for all queries.
                found = db.execute(
                    text(
                        "WITH query AS MATERIALIZED ("
                        "  SELECT ord, CAST(literal AS vector) AS v "
                        "  FROM unnest(CAST(:queries AS text[])) WITH ORDINALITY AS q(literal, ord)"
                        f"), eligible AS MATERIALIZED ({self._VERSIONED_ROWS}) "
                        "SELECT query.ord, r.exercise_id, r.distance FROM query CROSS JOIN LATERAL ("
                        "  SELECT eligible.exercise_id, eligible.vector <=> query.v AS distance FROM eligible "
                        "  ORDER BY eligible.vector <=> query.v, eligible.exercise_id COLLATE \"C\" LIMIT :depth"
                        ") r "
                        "ORDER BY query.ord, r.distance, r.exercise_id COLLATE \"C\""
                    ),
                    {**params, "queries": literals, "depth": int(depth)},
                ).all()
            finally:
                db.rollback()
        out: list[list[tuple[str, float]]] = [[] for _ in query_vectors]
        for ordinal, exercise_id, distance in found:
            out[int(ordinal) - 1].append((exercise_id, 1.0 - float(distance)))
        return out, {"current": int(ranked_rows), "stale": int(present) - int(ranked_rows),
                     "missing": len(expected) - int(present)}

    def upsert(
        self,
        items: list[tuple[str, str, list[float]]],
        *,
        model: str,
        version: str = PREPROCESSING_VERSION,
    ) -> None:
        """Insert or replace (exercise_id, content hash, vector) in one transaction."""
        from app.models.exercise_registry_embedding import ExerciseRegistryEmbedding as E

        if not items:
            return
        now = datetime.now(timezone.utc)
        with self._session_factory() as db:
            existing = {
                row.exercise_id: row
                for row in db.query(E)
                .filter(
                    E.embedding_model == model,
                    E.preprocessing_version == version,
                    E.exercise_id.in_([i for i, _, _ in items]),
                )
                .all()
            }
            for exercise_id, digest, vector in items:
                row = existing.get(exercise_id)
                if row is None:
                    db.add(E(
                        exercise_id=exercise_id,
                        registry_content_sha256=digest,
                        embedding_model=model,
                        preprocessing_version=version,
                        dims=len(vector),
                        vector=vector,
                        created_at=now,
                        updated_at=now,
                    ))
                else:
                    row.registry_content_sha256 = digest
                    row.dims = len(vector)
                    row.vector = vector
                    row.updated_at = now
            db.commit()


@dataclass
class RefreshReport:
    model: str
    preprocessing_version: str
    rows: int = 0
    unchanged: int = 0
    embedded: int = 0
    requests: int = 0
    dims: int | None = None
    embedded_ids: list[str] = field(default_factory=list)
    stored_without_row: list[str] = field(default_factory=list)
    elapsed_ms: int = 0
    # Rows left for the next pass because the next batch would have run past the deadline.
    deferred_by_deadline: int = 0
    # Changed rows left for the next pass by the per-call request cap.
    deferred_by_request_cap: int = 0
    # Rows whose search document exceeded the serving model's input token limit and were
    # embedded across multiple sentence/word-aligned windows (source-preserving, zero truncation).
    windowed_rows: int = 0
    # Total window inputs dispatched across all embedded rows in this pass.
    windows_embedded: int = 0

    def as_dict(self) -> dict[str, Any]:
        out = dict(self.__dict__)
        out["embedded_ids"] = len(self.embedded_ids)
        return out


def _validate_vector(vector: list[float]) -> float:
    """Validate that a vector is non-empty, finite, and has a positive finite L2 norm.
    Returns its L2 norm without mutating or renormalizing the vector."""
    if not vector or not all(isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x) for x in vector):
        raise RuntimeError("embedding vector is empty or non-finite")
    norm = math.sqrt(sum(float(x) * float(x) for x in vector))
    if not math.isfinite(norm) or norm == 0.0:
        raise RuntimeError("embedding vector has zero or non-finite L2 norm")
    return norm


def _l2_normalize(vector: list[float]) -> list[float]:
    norm = _validate_vector(vector)
    return [float(x) / norm for x in vector]


def _aggregate_window_vectors(vectors: list[list[float]], weights: list[int]) -> list[float]:
    """Combine a single document's window vectors into one row vector.

    Every vector and weight is validated (non-empty, finite, positive finite norm, consistent
    dimensions, positive integer weights, exact cardinality) for BOTH single- and multi-window
    inputs. Valid single-window documents are returned verbatim without renormalization (exact
    numerical preservation). Multi-window documents use token-weighted mean pooling of
    L2-normalized window vectors, followed by L2 normalization onto the unit hypersphere.
    """
    if not vectors or len(vectors) != len(weights):
        raise RuntimeError("window vector/weight count mismatch")
    if any(not isinstance(w, int) or isinstance(w, bool) or w <= 0 for w in weights):
        raise RuntimeError("window token weights must be positive integers")
    dims = len(vectors[0])
    if dims == 0 or any(len(v) != dims for v in vectors):
        raise RuntimeError("window vector dimensions are inconsistent")
    for vec in vectors:
        _validate_vector(vec)
    if len(vectors) == 1:
        return vectors[0]
    total_w = float(sum(weights))
    accum = [0.0] * dims
    for vec, w in zip(vectors, weights):
        unit = _l2_normalize(vec)
        wf = float(w)
        for j in range(dims):
            accum[j] += unit[j] * wf
    mean_vec = [x / total_w for x in accum]
    return _l2_normalize(mean_vec)


async def _window_documents(
    docs: list[str],
    contract: Any,
) -> tuple[list[list[str]], list[list[int]]]:
    """Measure documents against the serving side's prefix-aware input contract and window
    ONLY over-limit documents without dropping a word.

    Documents within `contract.max_input_tokens` are returned whole and byte-identical `[doc]`.
    Over-limit multiline `search_document(row)` texts are whitespace-normalized strictly for
    `fit_windows`, which verifies `" ".join(windows) == " ".join(doc.split())` and exact
    per-window prefix-aware token counts `<= contract.max_input_tokens`.
    """
    from app.features.plan_generation.infrastructure.embedding_windows import (
        WindowUnfit,
        _counts,
        fit_windows,
    )

    limit = int(contract.max_input_tokens)
    batch = contract.max_batch_inputs
    whole_counts = await _counts(contract.count, docs, batch)
    windows: list[list[str] | None] = [[d] if n <= limit else None for d, n in zip(docs, whole_counts)]
    tokens: list[list[int] | None] = [[n] if n <= limit else None for n in whole_counts]
    over = [i for i, w in enumerate(windows) if w is None]
    if over:
        over_norm = [" ".join(docs[i].split()) for i in over]
        over_windows, over_tokens = await fit_windows(
            over_norm, limit=limit, count=contract.count, batch=batch
        )
        for idx, ws, ts in zip(over, over_windows, over_tokens):
            if any(t > limit for t in ts):
                raise WindowUnfit("window exceeded serving input token limit")
            windows[idx] = ws
            tokens[idx] = ts
    return windows, tokens  # type: ignore[return-value]


async def refresh_registry_embeddings(
    rows: list[RegistrySearchRow],
    *,
    store: RegistryVectorStore,
    provider: EmbeddingProvider,
    batch_size: int = REFRESH_BATCH_SIZE,
    deadline: float | None = None,
    max_requests: int | None = None,
) -> RefreshReport:
    """Embed the rows whose search document changed; store their vectors.

    `deadline` (time.monotonic()) bounds the pass by its own work: a batch is not started when the
    slowest batch so far would end past it, and the rows not taken are named in the report for the
    next pass. Every stored batch stays stored (preview 2026-10-22: a 600 s worker timeout cancelled
    a progressing rebuild through a CPU embedding server at 1,792 of 2,461 rows, mid-batch).

    When the provider exposes `input_contract(purpose=...)`, every document is measured with the
    serving side's prefix-aware tokenizer before dispatch: documents within `max_input_tokens` are
    sent unchanged; over-limit documents are split into source-preserving windows via
    `embedding_windows.fit_windows`, dispatched within `(max_batch_inputs, max_batch_tokens)`,
    aggregated via token-weighted L2-normalized mean pooling, and stored under the row's single
    complete-document `content_sha256`.

    `rows` is the whole registry: `unchanged` and `stored_without_row` describe it. `max_requests`
    bounds the requests of this call; the changed rows beyond it are named for the next pass.
    """
    started = time.monotonic()
    model = provider.model
    report = RefreshReport(model=model, preprocessing_version=PREPROCESSING_VERSION, rows=len(rows))
    stored = store.stored_hashes(model=model)
    pending = [(row, content_sha256(row)) for row in rows]
    changed = [(row, digest) for row, digest in pending if stored.get(row.exercise_id) != digest]
    report.unchanged = len(pending) - len(changed)
    report.stored_without_row = sorted(set(stored) - {row.exercise_id for row in rows})
    if not changed:
        report.elapsed_ms = int((time.monotonic() - started) * 1000)
        logger.info("registry_embedding_refresh %s", report.as_dict())
        return report

    slowest = 0.0
    completed = 0

    def _budget_stop() -> bool:
        if deadline is not None and time.monotonic() + slowest > deadline:
            report.deferred_by_deadline = len(changed) - completed
            return True
        if max_requests is not None and report.requests >= max_requests:
            report.deferred_by_request_cap = len(changed) - completed
            return True
        return False

    if _budget_stop():
        report.elapsed_ms = int((time.monotonic() - started) * 1000)
        logger.info("registry_embedding_refresh %s", report.as_dict())
        return report

    stated = getattr(provider, "input_contract", None)
    contract = await stated(purpose=REGISTRY_EMBEDDING_PURPOSE) if stated is not None else None
    step = max(1, int(batch_size))
    req_max_inputs = (
        min(step, int(contract.max_batch_inputs))
        if (contract is not None and contract.max_batch_inputs)
        else step
    )
    req_max_tokens = (
        int(contract.max_batch_tokens)
        if (contract is not None and contract.max_batch_tokens)
        else None
    )

    async def _embed_checked(inputs: list[str]) -> list[list[float]]:
        nonlocal slowest
        batch_started = time.monotonic()
        vectors = await provider.embed(inputs, purpose=REGISTRY_EMBEDDING_PURPOSE)
        report.requests += 1
        if len(vectors) != len(inputs):
            raise RuntimeError(f"embedding returned {len(vectors)} vectors for {len(inputs)} documents")
        dims = {len(v) for v in vectors}
        if len(dims) != 1 or 0 in dims or (report.dims is not None and dims != {report.dims}):
            raise RuntimeError(f"embedding dimensions are inconsistent: {sorted(dims)}")
        for vec in vectors:
            _validate_vector(vec)
        report.dims = dims.pop()
        slowest = max(slowest, time.monotonic() - batch_started)
        return vectors

    def _commit_rows(items: list[tuple[RegistrySearchRow, str, list[float], int]]) -> None:
        nonlocal completed
        store.upsert(
            [(row.exercise_id, digest, vec) for row, digest, vec, _ in items],
            model=model,
        )
        for row, _, _, win_count in items:
            report.embedded += 1
            report.embedded_ids.append(row.exercise_id)
            report.windows_embedded += win_count
            if win_count > 1:
                report.windowed_rows += 1
        completed += len(items)

    for start in range(0, len(changed), step):
        if _budget_stop():
            break
        chunk = changed[start : start + step]
        docs = [search_document(row) for row, _ in chunk]
        if contract is None:
            vectors = await _embed_checked(docs)
            _commit_rows([(row, digest, vec, 1) for (row, digest), vec in zip(chunk, vectors)])
            continue

        row_windows, row_tokens = await _window_documents(docs, contract)

        # Pack whole rows into physical requests bounded by (req_max_inputs, req_max_tokens).
        group: list[tuple[RegistrySearchRow, str, list[str], list[int]]] = []
        group_inputs = 0
        group_tokens = 0
        stopped = False

        async def _flush_group() -> bool:
            nonlocal group, group_inputs, group_tokens
            if not group:
                return False
            if _budget_stop():
                return True
            flat_inputs = [w for _, _, ws, _ in group for w in ws]
            vecs = await _embed_checked(flat_inputs)
            committed: list[tuple[RegistrySearchRow, str, list[float], int]] = []
            cursor = 0
            for r_obj, dig, ws, ts in group:
                k = len(ws)
                agg = _aggregate_window_vectors(vecs[cursor : cursor + k], ts)
                cursor += k
                committed.append((r_obj, dig, agg, k))
            _commit_rows(committed)
            group = []
            group_inputs = 0
            group_tokens = 0
            return False

        for (r_obj, dig), ws, ts in zip(chunk, row_windows, row_tokens):
            row_in = len(ws)
            row_tok = sum(ts)
            if req_max_tokens is not None and any(t > req_max_tokens for t in ts):
                raise RuntimeError(
                    f"single window ({max(ts)} tokens) exceeds serving max_batch_tokens ({req_max_tokens})"
                )
            # Single row whose windows exceed one request's input/token cap: flush group, then
            # embed this row's windows across consecutive requests and commit only when complete.
            if row_in > req_max_inputs or (req_max_tokens is not None and row_tok > req_max_tokens):
                if await _flush_group():
                    stopped = True
                    break
                row_vecs: list[list[float]] = []
                idx = 0
                while idx < row_in:
                    if _budget_stop():
                        stopped = True
                        break
                    sub_w: list[str] = []
                    sub_tok = 0
                    while idx < row_in and len(sub_w) < req_max_inputs:
                        if req_max_tokens is not None and sub_w and sub_tok + ts[idx] > req_max_tokens:
                            break
                        sub_w.append(ws[idx])
                        sub_tok += ts[idx]
                        idx += 1
                    row_vecs.extend(await _embed_checked(sub_w))
                if stopped:
                    break
                agg = _aggregate_window_vectors(row_vecs, ts)
                _commit_rows([(r_obj, dig, agg, row_in)])
                continue

            if group and (
                group_inputs + row_in > req_max_inputs
                or (req_max_tokens is not None and group_tokens + row_tok > req_max_tokens)
            ):
                if await _flush_group():
                    stopped = True
                    break
            group.append((r_obj, dig, ws, ts))
            group_inputs += row_in
            group_tokens += row_tok

        if stopped:
            break
        if await _flush_group():
            break

    report.elapsed_ms = int((time.monotonic() - started) * 1000)
    logger.info("registry_embedding_refresh %s", report.as_dict())
    return report
