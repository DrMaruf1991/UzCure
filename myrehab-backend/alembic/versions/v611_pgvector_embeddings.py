"""v611_pgvector_embeddings — Add pgvector support for semantic guideline search

Revision ID: v611_pgvector
Revises: v610c_rehab_plan_missing_columns
Create Date: 2026-02-18

Adds:
    - pgvector extension (CREATE EXTENSION IF NOT EXISTS vector)
    - embedding_vector column (vector(1536)) to guideline_chunks
    - IVFFlat index for fast cosine similarity search
"""
from alembic import op
import sqlalchemy as sa


revision = "v611_pgvector"
down_revision = "v610c_rehab_plan_missing_columns"
branch_labels = None
depends_on = None


def upgrade():
    bind = op.get_bind()
    vector_available = bind.execute(
        sa.text("SELECT 1 FROM pg_available_extensions WHERE name = 'vector' LIMIT 1")
    ).scalar()

    if not vector_available:
        op.execute("ALTER TABLE guideline_chunks ADD COLUMN IF NOT EXISTS embedding_model VARCHAR(50)")
        return

    op.execute("CREATE EXTENSION IF NOT EXISTS vector")

    op.execute("""
        DO $$ BEGIN
            ALTER TABLE guideline_chunks 
            ADD COLUMN IF NOT EXISTS embedding_vector vector(1536);
        EXCEPTION WHEN duplicate_column THEN NULL;
        END $$;
    """)

    op.execute("""
        DO $$ BEGIN
            ALTER TABLE guideline_chunks 
            ADD COLUMN IF NOT EXISTS embedding_model VARCHAR(50);
        EXCEPTION WHEN duplicate_column THEN NULL;
        END $$;
    """)

    op.execute("""
        CREATE INDEX IF NOT EXISTS ix_guideline_chunks_embedding 
        ON guideline_chunks 
        USING ivfflat (embedding_vector vector_cosine_ops) 
        WITH (lists = 10)
    """)


def downgrade():
    op.execute("DROP INDEX IF EXISTS ix_guideline_chunks_embedding")
    op.execute("ALTER TABLE guideline_chunks DROP COLUMN IF EXISTS embedding_vector")
    op.execute("ALTER TABLE guideline_chunks DROP COLUMN IF EXISTS embedding_model")
