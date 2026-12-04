"""v1022: tamper-evident hash chain columns on audit_logs.

Extends the v999 tamper-evidence design from the clinical AI ledger
(ai_audit_logs) to the security audit table (audit_logs), which now also
carries auth events (login/logout/failures) and PHI-read access events.
See app/services/audit_chain.py (SECURITY_CHAIN spec).

* record_hash : SHA-256 over this row's canonical content + prev_hash. Nullable
                (NULL = pre-chain-era row or a fail-open gap).
* prev_hash   : the record_hash of the previous chained row. UNIQUE, so two
                concurrent inserts cannot fork the chain off one parent.
                Indexed for the tip read.

Additive + nullable + idempotent: safe on a populated table, no backfill, no
lock on existing rows. Existing rows keep NULL hashes until the single-writer
worker backfills them into the chain.

Revision ID: v1022_audit_logs_hash_chain
Revises: v1021_index_unindexed_foreign_keys
Create Date: 2026-07-02
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy import inspect


revision = "v1022_audit_logs_hash_chain"
down_revision = "v1021_index_unindexed_foreign_keys"
branch_labels = None
depends_on = None

_TABLE = "audit_logs"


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

    # UNIQUE on prev_hash makes a chain fork physically impossible (NULLs are
    # exempt from UNIQUE, so pre-chain / fail-open rows don't collide).
    if "uq_audit_logs_prev_hash" not in _uniques(bind):
        op.create_unique_constraint("uq_audit_logs_prev_hash", _TABLE, ["prev_hash"])

    if "ix_audit_logs_prev_hash" not in _indexes(bind):
        op.create_index("ix_audit_logs_prev_hash", _TABLE, ["prev_hash"])


def downgrade() -> None:
    bind = op.get_bind()

    if "ix_audit_logs_prev_hash" in _indexes(bind):
        op.drop_index("ix_audit_logs_prev_hash", table_name=_TABLE)
    if "uq_audit_logs_prev_hash" in _uniques(bind):
        op.drop_constraint("uq_audit_logs_prev_hash", _TABLE, type_="unique")

    cols = _columns(bind)
    if "prev_hash" in cols:
        op.drop_column(_TABLE, "prev_hash")
    if "record_hash" in cols:
        op.drop_column(_TABLE, "record_hash")
