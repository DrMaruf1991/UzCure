"""v1051: rate_limit_counters — shared, cross-instance rate-limit counters.

Both rate limiters counted in per-process memory, so with N app instances the
effective limit was N x the configured one ("5 login attempts per minute"
becomes 5N). The app runs at one instance today, which is the only reason that
was correct; this table is what makes the limits hold when it is not.

Deliberately NOT tenant-scoped: there is no `clinic_id`. A rate-limit key is an
IP or `user:<id>`, and the control has to work for unauthenticated traffic
(login, OTP) before any clinic is known. Adding `clinic_id` would also pull the
table into the RLS coverage gate, where it does not belong — it is
infrastructure, not clinical data.

PHI: none. Keys are `LIMITER/<ip-or-user-id>/<amount>/<multiple>/<granularity>`.
Rows are short-lived and purged once their window passes.

Revision ID: v1051_rate_limit_counters
Revises: v1050_plan_job_error_detail
"""

from alembic import op
import sqlalchemy as sa

revision = "v1051_rate_limit_counters"
down_revision = "v1050_plan_job_error_detail"
branch_labels = None
depends_on = None

TABLE = "rate_limit_counters"


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    # Idempotent: this repo's deploys re-run migrations against environments
    # that may already carry the table from a prior partial run.
    if TABLE in inspector.get_table_names():
        return

    op.create_table(
        TABLE,
        # The full `limits` key. TEXT, not VARCHAR(n): a truncating column is
        # how two different limits silently share one counter — the same class
        # of bug as the VARCHAR(5) that turned "uz-cyrl" into "uz-cy".
        sa.Column("key", sa.Text(), primary_key=True, nullable=False),
        sa.Column("count", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
    )
    # Supports the expiry purge; without it the cleanup DELETE degrades to a
    # sequential scan on a hot table.
    op.create_index(f"ix_{TABLE}_expires_at", TABLE, ["expires_at"])


def downgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if TABLE not in inspector.get_table_names():
        return
    op.drop_index(f"ix_{TABLE}_expires_at", table_name=TABLE)
    op.drop_table(TABLE)
