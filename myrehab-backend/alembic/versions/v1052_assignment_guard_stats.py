"""v1052: assignment_guard_stats — cluster-wide assignment-guard counters.

`app/core/assignment_guard.py` counts, per request, whether a query that scopes
itself to a LIVE doctor-patient assignment also excludes ended episodes. It
counted in per-process memory, and this app runs FOUR instances behind a load
balancer, so a `/health` read landed on whichever instance the balancer chose
and reported only that instance's traffic. Measured 2026-07-27 across six
consecutive reads: observed = 0, 2, 4, 2, 2, 2 for the same traffic.

That is the failure mode the detector exists to prevent, reproduced in the
detector itself: it can report `ok: true` while another instance is serving an
unguarded query. A self-report that only sees a quarter of the fleet is not a
self-report.

This table is the shared store. Instances buffer in memory and flush on their
own `/health` (which Azure polls per instance), so no write happens inside the
SQLAlchemy cursor event — writing to the database from the listener that
observes database writes would be re-entrant.

Deliberately NOT tenant-scoped: there is no `clinic_id`. This is infrastructure
telemetry about query shape, not clinical data, and adding `clinic_id` would
pull it into the RLS coverage gate where it does not belong. Mirrors the
decision recorded in v1051_rate_limit_counters.

PHI: none. `samples` holds SQL WHERE-clause SHAPES with every string and numeric
literal already scrubbed to `?` by `_fingerprint`, precisely so bound patient and
clinic identifiers cannot reach this table or `/health`.

Revision ID: v1052_assignment_guard_stats
Revises: v1051_rate_limit_counters
"""

import sqlalchemy as sa
from alembic import op

revision = "v1052_assignment_guard_stats"
down_revision = "v1051_rate_limit_counters"
branch_labels = None
depends_on = None

TABLE = "assignment_guard_stats"


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    # Idempotent: this repo's deploys re-run migrations against environments
    # that may already carry the table from a prior partial run.
    if TABLE in inspector.get_table_names():
        return

    op.create_table(
        TABLE,
        # Single logical row. `id` is a constant so the UPSERT has a conflict
        # target and concurrent instances contend on one row rather than
        # accumulating one row per process.
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("observed", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("guarded", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("unguarded", sa.BigInteger(), nullable=False, server_default="0"),
        # Capped, de-duplicated WHERE-clause shapes for the unguarded queries, so
        # a non-zero count can be located instead of merely alarming.
        sa.Column("samples", sa.dialects.postgresql.JSONB(), nullable=False, server_default="[]"),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
    )
    op.execute(f"INSERT INTO {TABLE} (id) VALUES (1) ON CONFLICT (id) DO NOTHING")


def downgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if TABLE in inspector.get_table_names():
        op.drop_table(TABLE)
