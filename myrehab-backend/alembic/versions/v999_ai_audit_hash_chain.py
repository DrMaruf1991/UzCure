"""v999: tamper-evident hash chain columns on ai_audit_logs.

Adds record_hash + prev_hash to the clinical AI audit ledger so the trail
becomes append-only and verifiable (any modification, deletion, or reorder of
a historical row is detectable). See app/services/audit_chain.py.

* record_hash : SHA-256 over this row's canonical content + prev_hash. Nullable
                (NULL = pre-chain-era row or a fail-open gap).
* prev_hash   : the record_hash of the previous chained row. UNIQUE, so two
                concurrent inserts cannot fork the chain off one parent — a
                collision surfaces as an IntegrityError the writer retries.
                Indexed for the per-insert tip read.

Additive + nullable + idempotent: safe on a populated table, no backfill, no
lock on existing rows. Existing rows keep NULL hashes and are treated as the
documented pre-chain era by the verifier.

Revision ID: v999_ai_audit_hash_chain
Revises: v998_quarantined_uploads
Create Date: 2026-06-13
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy import inspect


revision = "v999_ai_audit_hash_chain"
down_revision = "v998_quarantined_uploads"
branch_labels = None
depends_on = None

_TABLE = "ai_audit_logs"


def _columns(bind) -> set:
    return {c["name"] for c in inspect(bind).get_columns(_TABLE)}


def _indexes(bind) -> set:
    return {i["name"] for i in inspect(bind).get_indexes(_TABLE)}


def _uniques(bind) -> set:
    return {u["name"] for u in inspect(bind).get_unique_constraints(_TABLE)}


def upgrade() -> None:
    bind = op.get_bind()
    cols = _columns(bind)

    if "record_hash" not in cols:
        op.add_column(_TABLE, sa.Column("record_hash", sa.String(length=64), nullable=True))
    if "prev_hash" not in cols:
        op.add_column(_TABLE, sa.Column("prev_hash", sa.String(length=64), nullable=True))

    # UNIQUE on prev_hash makes a chain fork physically impossible. Named so it
    # is idempotent and reversible. (NULLs are exempt from UNIQUE in both
    # PostgreSQL and SQLite, so pre-chain / fail-open rows don't collide.)
    if "uq_ai_audit_logs_prev_hash" not in _uniques(bind):
        op.create_unique_constraint("uq_ai_audit_logs_prev_hash", _TABLE, ["prev_hash"])

    # Index for the per-insert tip read (record_hash IS NOT NULL ORDER BY id DESC
    # is served by the PK; this index speeds prev_hash linkage lookups/verify).
    if "ix_ai_audit_logs_prev_hash" not in _indexes(bind):
        op.create_index("ix_ai_audit_logs_prev_hash", _TABLE, ["prev_hash"])


def downgrade() -> None:
    bind = op.get_bind()

    if "ix_ai_audit_logs_prev_hash" in _indexes(bind):
        op.drop_index("ix_ai_audit_logs_prev_hash", table_name=_TABLE)
    if "uq_ai_audit_logs_prev_hash" in _uniques(bind):
        op.drop_constraint("uq_ai_audit_logs_prev_hash", _TABLE, type_="unique")

    cols = _columns(bind)
    if "prev_hash" in cols:
        op.drop_column(_TABLE, "prev_hash")
    if "record_hash" in cols:
        op.drop_column(_TABLE, "record_hash")
