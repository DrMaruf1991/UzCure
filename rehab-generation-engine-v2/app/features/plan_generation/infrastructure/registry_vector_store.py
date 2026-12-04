"""Stored registry embeddings and the incremental refresh that writes them.

The refresh is an OFFLINE/ADMIN job (scripts/embed_registry.py), never per
patient. It embeds only rows whose search document changed since their stored
vector (`content_sha256` differs, or no vector exists for this model and
preprocessing version), in bounded batches, each one a ledgered physical
request with purpose `registry_embedding`.
"""

from __future__ import annotations

import logging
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

logger = logging.getLogger(__name__)

#: Search documents per embedding request. A request-size bound (the vendor
#: accepts up to 2,048 inputs); 2,461 rows take 20 requests at this size.
REFRESH_BATCH_SIZE = 128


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
        """
        from sqlalchemy import text

        if not query_vectors:
            return [], {"current": 0, "stale": 0, "missing": 0}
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

    def as_dict(self) -> dict[str, Any]:
        out = dict(self.__dict__)
        out["embedded_ids"] = len(self.embedded_ids)
        return out


async def refresh_registry_embeddings(
    rows: list[RegistrySearchRow],
    *,
    store: RegistryVectorStore,
    provider: EmbeddingProvider,
    batch_size: int = REFRESH_BATCH_SIZE,
) -> RefreshReport:
    """Embed the rows whose search document changed; store their vectors."""
    started = time.monotonic()
    model = provider.model
    report = RefreshReport(model=model, preprocessing_version=PREPROCESSING_VERSION, rows=len(rows))
    stored = store.stored_hashes(model=model)
    pending = [(row, content_sha256(row)) for row in rows]
    changed = [(row, digest) for row, digest in pending if stored.get(row.exercise_id) != digest]
    report.unchanged = len(pending) - len(changed)
    report.stored_without_row = sorted(set(stored) - {row.exercise_id for row in rows})
    for start in range(0, len(changed), max(1, batch_size)):
        chunk = changed[start : start + batch_size]
        vectors = await provider.embed(
            [search_document(row) for row, _ in chunk], purpose=REGISTRY_EMBEDDING_PURPOSE
        )
        report.requests += 1
        if len(vectors) != len(chunk):
            raise RuntimeError(f"embedding returned {len(vectors)} vectors for {len(chunk)} documents")
        dims = {len(v) for v in vectors}
        if len(dims) != 1 or (report.dims is not None and dims != {report.dims}):
            raise RuntimeError(f"embedding dimensions are inconsistent: {sorted(dims)}")
        report.dims = dims.pop()
        store.upsert(
            [(row.exercise_id, digest, vector) for (row, digest), vector in zip(chunk, vectors)],
            model=model,
        )
        report.embedded += len(chunk)
        report.embedded_ids.extend(row.exercise_id for row, _ in chunk)
    report.elapsed_ms = int((time.monotonic() - started) * 1000)
    logger.info("registry_embedding_refresh %s", report.as_dict())
    return report
