"""guideline_chunks.embedding_vector: normalize to REAL[] on every deploy

Root cause this fixes
---------------------
``embedding_vector`` has TWO different column types depending on the deploy:

  * pgvector deploy  -> ``v611_pgvector_embeddings`` created it as ``vector(1536)``
    plus an IVFFlat ``vector_cosine_ops`` index.
  * no-pgvector deploy -> ``v1011_embedding_vector_deterministic`` created it as
    ``REAL[]``.

The application code only works for the ``REAL[]`` shape:

  * Reader (``app/services/vector_evidence_search.py``) runs a plain
    ``SELECT gc.embedding_vector`` and then ``len(vec) == EMBEDDING_DIMENSIONS``
    before keeping the row. It NEVER uses pgvector operators (``<->`` / ``<=>`` /
    ``<#>``); similarity is computed in numpy.
  * Writer casts ``:vec::REAL[]``.
  * ORM types the column ``ARRAY(Float)``.

Proven on real Postgres 16 + pgvector 0.6.0: on a ``vector(1536)`` column the
app-style write ``'{...}'::REAL[]`` SUCCEEDS (pgvector provides the
``real[] -> vector`` assignment cast), but the read comes back as a STRING (the
pgvector text form, e.g. length 8337), so ``len(vec) == 1536`` is False and the
reader SKIPS EVERY ROW. Result: on any pgvector-enabled deploy (e.g. Azure with
``vector`` allowlisted in ``azure.extensions``) semantic guideline search
silently returns nothing -- no error, just an empty result set.

The fix (kills the class, not the instance)
--------------------------------------------
Make ``embedding_vector`` deterministic = ``REAL[]`` on EVERY deploy, matching the
ORM, the writer, and the numpy reader. Converting a populated ``vector(1536)``
column to ``REAL[]`` is loss-free (``USING embedding_vector::real[]`` -- verified
to preserve values). The IVFFlat ``vector_cosine_ops`` index is dropped because
(a) the app never issues a pgvector operator query, so it was never used, and
(b) it cannot survive the type change anyway. After this runs, the read returns a
1536-float list on every deploy and search works identically everywhere.

Idempotent: if the column is already ``REAL[]`` this is a no-op; if it is somehow
absent it is added as ``REAL[]``. The conversion branch only executes when the
column is the pgvector ``vector`` type, where the ``vector -> real[]`` cast is
guaranteed to exist (a ``vector`` column cannot exist without the extension).

Revision ID: v1014_embedding_vector_normalize
Revises: v1011_embedding_vector_deterministic
"""

from alembic import op

revision = "v1014_embedding_vector_normalize"
down_revision = "v1011_embedding_vector_deterministic"
branch_labels = None
depends_on = None


def _normalize_embedding_vector_sql(table: str = "guideline_chunks") -> str:
    """Return the idempotent normalize-to-REAL[] SQL for ``table``.

    Single source of truth shared with the regression test (which runs it against
    an isolated probe table). ``table`` is an internal, literal identifier -- never
    user input -- so it is interpolated directly.
    """
    return f"""
        DO $$
        DECLARE
            v_udt text;
        BEGIN
            SELECT udt_name INTO v_udt
            FROM information_schema.columns
            WHERE table_name = '{table}'
              AND column_name = 'embedding_vector';

            IF v_udt IS NULL THEN
                -- Column absent (should not happen after v1011, but be safe).
                ALTER TABLE {table} ADD COLUMN embedding_vector REAL[];
            ELSIF v_udt = 'vector' THEN
                -- pgvector deploy: drop the vector-only index, then convert the
                -- column to REAL[] preserving data so the reader sees float lists.
                DROP INDEX IF EXISTS ix_{table}_embedding;
                ALTER TABLE {table}
                    ALTER COLUMN embedding_vector TYPE REAL[]
                    USING embedding_vector::real[];
            END IF;
            -- v_udt = '_float4' (already REAL[]) -> nothing to do.
        END
        $$;
    """


def upgrade() -> None:
    op.execute(_normalize_embedding_vector_sql("guideline_chunks"))


def downgrade() -> None:
    # Restore the state before this revision: vector(1536) with its ivfflat index
    # (v611's shape, measured at v1011 on PostgreSQL 16 with pgvector). The no-op
    # this replaces left REAL[] behind, which v1011's downgrade reads as its own
    # column and drops: v611's embeddings were destroyed one revision later (E5
    # per-revision downgrade audit). Every stored value is kept (REAL[] -> vector
    # is lossless for 1536 dimensions).
    op.execute(
        """
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM pg_extension WHERE extname = 'vector')
               AND EXISTS (SELECT 1 FROM information_schema.columns
                           WHERE table_name = 'guideline_chunks'
                             AND column_name = 'embedding_vector'
                             AND udt_name = '_float4') THEN
                ALTER TABLE guideline_chunks
                    ALTER COLUMN embedding_vector TYPE vector(1536)
                    USING embedding_vector::vector(1536);
                CREATE INDEX IF NOT EXISTS ix_guideline_chunks_embedding ON guideline_chunks
                    USING ivfflat (embedding_vector vector_cosine_ops) WITH (lists='10');
            END IF;
        END
        $$;
        """
    )
