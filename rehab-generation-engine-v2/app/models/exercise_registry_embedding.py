"""One stored embedding of one registry row's search document.

The vector space is identified by (`embedding_model`, `preprocessing_version`):
a vector is compared only with vectors and queries of the same model, built
from documents of the same preprocessing version. `registry_content_sha256`
is the hash of the search document's source fields at embedding time, so an
incremental refresh re-embeds exactly the rows whose content changed.

Storage: on PostgreSQL the `vector` column is pgvector's `vector` type when the
extension is available (v1180 creates it), otherwise `real[]`; on SQLite (the
test schema) it is JSON. Reads go through `EmbeddingVector`, which returns a
list of floats in every case. Exact search runs over the eligible rows; there
is no ANN index (none was measured to be needed at 2,461 rows).
"""

from __future__ import annotations

import json

from sqlalchemy import Column, DateTime, ForeignKey, Integer, String, UniqueConstraint
from sqlalchemy.sql import func
from sqlalchemy.types import JSON, TypeDecorator

from app.db.database import Base


class EmbeddingVector(TypeDecorator):
    """A float vector: JSON on SQLite, a Postgres array bound value elsewhere.

    pgvector assigns `real[]`/`numeric[]` to `vector` by an assignment cast, so
    one bound form writes both physical column types. A `vector` column reads
    back as its text form '[0.1,0.2]', parsed here.
    """

    impl = JSON
    cache_ok = True

    def load_dialect_impl(self, dialect):
        if dialect.name == "postgresql":
            from sqlalchemy.dialects.postgresql import ARRAY, REAL

            return dialect.type_descriptor(ARRAY(REAL))
        return dialect.type_descriptor(JSON())

    def process_bind_param(self, value, dialect):
        if value is None:
            return None
        return [float(x) for x in value]

    def result_processor(self, dialect, coltype):
        # Read past the impl's processor. psycopg2 hands a pgvector `vector` back
        # as its text form under pgvector's own type OID, and ARRAY(REAL)'s item
        # processor refused that OID ("Unknown PG numeric type"), so every read of
        # the migrated `vector` column raised on PostgreSQL (measured 2026-10-05,
        # tests/features/plan_generation/infrastructure/test_registry_semantic_retrieval.py
        # ::test_pg_vector_column_round_trips_through_the_store). A real[] column
        # arrives as a list, a vector as text; process_result_value reads both.
        def process(value):
            return self.process_result_value(value, dialect)

        return process

    def process_result_value(self, value, dialect):
        if value is None:
            return None
        if isinstance(value, str):
            value = json.loads(value)
        return [float(x) for x in value]


class ExerciseRegistryEmbedding(Base):
    __tablename__ = "exercise_registry_embedding"
    __table_args__ = (
        UniqueConstraint(
            "exercise_id",
            "embedding_model",
            "preprocessing_version",
            name="uq_exercise_registry_embedding_space",
        ),
    )

    id = Column(Integer, primary_key=True, autoincrement=True)
    # A derived row of one registry row; deleting that row is refused (v1212):
    # registry rows are retired, never deleted while referenced.
    exercise_id = Column(
        String(100),
        ForeignKey("exercise_library.exercise_id", name="fk_registry_embedding_exercise", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    registry_content_sha256 = Column(String(64), nullable=False)
    embedding_model = Column(String(80), nullable=False)
    preprocessing_version = Column(String(32), nullable=False)
    dims = Column(Integer, nullable=False)
    vector = Column(EmbeddingVector(), nullable=False)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
    updated_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
