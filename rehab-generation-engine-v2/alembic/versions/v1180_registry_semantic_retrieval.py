"""v1180: registry semantic retrieval — the embedding store and its request ledger.

Additive and reversible. Two new tables, nothing existing is altered:

* `exercise_registry_embedding` — one vector per (exercise_id, embedding_model,
  preprocessing_version), with the registry content hash it was built from.
  On PostgreSQL the `vector` column is pgvector's `vector` (no fixed
  dimension: the model is a setting) when the extension is available to this
  server, else `real[]`; the application writes a float array, which pgvector
  assigns to `vector` by its assignment cast, and reads either form. Exact
  search, so no ANN index. Downgrade drops the table; it never drops the
  extension (other database objects may use it).
* `retrieval_embedding_calls` — the write-ahead ledger of every physical
  embedding request (purpose, tokens, cost, latency, provider request id). It
  is separate from `plan_generation_calls` so an embedding request can never
  take one of a job's generation request slots.

Revision ID: v1180_registry_semantic_retrieval
Revises: v1173_plan_job_schema_hygiene
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy import inspect, text

revision = "v1180_registry_semantic_retrieval"
down_revision = "v1173_plan_job_schema_hygiene"
branch_labels = None
depends_on = None

EMBEDDING_TABLE = "exercise_registry_embedding"
LEDGER_TABLE = "retrieval_embedding_calls"


def _tables(bind) -> set[str]:
    return set(inspect(bind).get_table_names())


def _pgvector_ready(bind) -> bool:
    """Create pgvector when this server offers it; report whether `vector` exists."""
    available = bind.execute(
        text("SELECT 1 FROM pg_available_extensions WHERE name = 'vector'")
    ).first()
    if available is None:
        return False
    bind.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
    return bind.execute(text("SELECT 1 FROM pg_type WHERE typname = 'vector'")).first() is not None


def upgrade() -> None:
    bind = op.get_bind()
    postgres = bind.dialect.name == "postgresql"
    existing = _tables(bind)

    if EMBEDDING_TABLE not in existing:
        if postgres:
            from sqlalchemy.dialects.postgresql import ARRAY, REAL

            vector_type = ARRAY(REAL)
        else:
            vector_type = sa.JSON()
        op.create_table(
            EMBEDDING_TABLE,
            sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column("exercise_id", sa.String(100), nullable=False),
            sa.Column("registry_content_sha256", sa.String(64), nullable=False),
            sa.Column("embedding_model", sa.String(80), nullable=False),
            sa.Column("preprocessing_version", sa.String(32), nullable=False),
            sa.Column("dims", sa.Integer(), nullable=False),
            sa.Column("vector", vector_type, nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.UniqueConstraint(
                "exercise_id", "embedding_model", "preprocessing_version",
                name="uq_exercise_registry_embedding_space",
            ),
        )
        op.create_index(
            "ix_exercise_registry_embedding_exercise_id", EMBEDDING_TABLE, ["exercise_id"]
        )
        if postgres and _pgvector_ready(bind):
            bind.execute(text(
                f"ALTER TABLE {EMBEDDING_TABLE} ALTER COLUMN vector TYPE vector USING vector::vector"
            ))

    if LEDGER_TABLE not in existing:
        op.create_table(
            LEDGER_TABLE,
            sa.Column("id", sa.BigInteger().with_variant(sa.Integer(), "sqlite"), primary_key=True, autoincrement=True),
            sa.Column("reservation_token", sa.String(32), nullable=False),
            sa.Column("ledger_key", sa.String(40), nullable=False),
            sa.Column("job_id", sa.String(36), nullable=True),
            sa.Column("purpose", sa.String(24), nullable=False),
            sa.Column("request_index", sa.Integer(), nullable=False, server_default=sa.text("0")),
            sa.Column("provider", sa.String(20), nullable=True),
            sa.Column("model", sa.String(80), nullable=False),
            sa.Column("input_count", sa.Integer(), nullable=False),
            sa.Column("input_chars", sa.Integer(), nullable=False),
            sa.Column("inputs_sha256", sa.String(64), nullable=False),
            sa.Column("outcome", sa.String(16), nullable=False, server_default=sa.text("'pending'")),
            sa.Column("input_tokens", sa.Integer(), nullable=True),
            sa.Column("estimated_cost_usd", sa.Numeric(10, 6), nullable=True),
            sa.Column("latency_ms", sa.Integer(), nullable=True),
            sa.Column("dims", sa.Integer(), nullable=True),
            sa.Column("error_class", sa.String(80), nullable=True),
            sa.Column("provider_request_id", sa.String(120), nullable=True),
            sa.Column("started_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.Column("ended_at", sa.DateTime(timezone=True), nullable=True),
        )
        op.create_index("ix_retrieval_embedding_calls_ledger_key", LEDGER_TABLE, ["ledger_key"])
        op.create_index("ix_retrieval_embedding_calls_job_id", LEDGER_TABLE, ["job_id"])
        op.create_index(
            "uq_retrieval_embedding_calls_reservation", LEDGER_TABLE, ["reservation_token"], unique=True
        )


def downgrade() -> None:
    bind = op.get_bind()
    existing = _tables(bind)
    if LEDGER_TABLE in existing:
        op.drop_table(LEDGER_TABLE)
    if EMBEDDING_TABLE in existing:
        op.drop_table(EMBEDDING_TABLE)
