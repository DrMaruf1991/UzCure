"""guideline_chunks.embedding_vector: make the column deterministic (always present)

Root cause this fixes
---------------------
``v611_pgvector_embeddings`` adds ``guideline_chunks.embedding_vector`` ONLY when the
``vector`` (pgvector) extension is available; otherwise it adds just ``embedding_model``
and returns early, leaving the table with **no ``embedding_vector`` column at all**.

But the application queries that column *unconditionally*:
  - ``app/services/vector_evidence_search.py`` --
        ``SELECT ... gc.embedding_vector ... WHERE gc.embedding_vector IS NOT NULL``
        and ``UPDATE ... SET embedding_vector = :vec::REAL[]``
  - ``app/api/endpoints/admin_vector_search.py`` --
        ``SELECT COUNT(*) ... WHERE embedding_vector IS NOT NULL``

So on any Postgres where pgvector is not enabled (e.g. Azure Database for PostgreSQL
Flexible Server without ``vector`` allowlisted in ``azure.extensions``), every vector /
semantic guideline-search path 500s with ``UndefinedColumn``. ``create_missing_tables``
cannot fix it -- ``create_all(checkfirst=True)`` only creates *missing tables*, never
ALTERs an existing one to add a missing column.

The fix (kills the class, not the instance)
--------------------------------------------
The application never uses pgvector *operators* (``<->`` / ``<=>`` / ``<#>``): the read
path pulls ``embedding_vector`` into Python and computes similarity with numpy
(``vec = row.embedding_vector`` -> ``len(vec) == EMBEDDING_DIMENSIONS`` -> ``np.array``),
the writer casts ``::REAL[]``, and the ORM types the column ``ARRAY(Float)``. A plain
float array is therefore the shape the app actually needs.

This migration guarantees the column **always exists**, independent of pgvector:
  - If ``embedding_vector`` is missing (no-pgvector deploy), add it as ``REAL[]`` -- the
    exact shape the writer (``::REAL[]``) and the ORM (``ARRAY(Float)``) already use.
  - If it already exists (pgvector deploy created it as ``vector(1536)``), do nothing --
    the existing column and its data are left untouched.

After this migration runs, no app query can hit ``UndefinedColumn`` for
``embedding_vector`` on any Postgres, with or without pgvector. Idempotent and reversible
(downgrade drops the column only if this migration was the one that had to add it; on a
pgvector deploy the column predates this migration, so we never drop a populated
``vector(1536)`` column).

Revision ID: v1011_embedding_vector_deterministic
Revises: v1010_drop_drug_tables
"""

from alembic import op

revision = "v1011_embedding_vector_deterministic"
down_revision = "v1010_drop_drug_tables"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Add embedding_vector as a plain REAL[] ONLY if no embedding_vector column
    # exists yet. On a pgvector deploy the column already exists as vector(1536)
    # and this is a no-op (we must not disturb existing data or the vector type).
    op.execute(
        """
        DO $$
        BEGIN
            IF NOT EXISTS (
                SELECT 1
                FROM information_schema.columns
                WHERE table_name = 'guideline_chunks'
                  AND column_name = 'embedding_vector'
            ) THEN
                ALTER TABLE guideline_chunks ADD COLUMN embedding_vector REAL[];
            END IF;
        END
        $$;
        """
    )


def downgrade() -> None:
    # Only drop the column if it is the plain REAL[] this migration adds. If it is
    # a pgvector ``vector`` type, it predates this migration (v611 created it), so we
    # leave it -- dropping it would destroy embeddings this migration never created.
    op.execute(
        """
        DO $$
        DECLARE
            col_type text;
        BEGIN
            SELECT data_type INTO col_type
            FROM information_schema.columns
            WHERE table_name = 'guideline_chunks'
              AND column_name = 'embedding_vector';

            IF col_type = 'ARRAY' THEN
                ALTER TABLE guideline_chunks DROP COLUMN embedding_vector;
            END IF;
        END
        $$;
        """
    )
